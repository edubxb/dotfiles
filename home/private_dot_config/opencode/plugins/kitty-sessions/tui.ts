// Pairs each OpenCode session with a Kitty tab, in both directions:
// - OpenCode -> Kitty: switching sessions activates the paired Kitty tab, without
//   moving the focus. A session without a tab gets one, in its own directory.
// - Kitty -> OpenCode: kitty_sessions.py, loaded as a Kitty watcher, sends the session
//   of the newly active Kitty tab to this plugin's socket, and OpenCode switches to it.
//   When the last window of a paired Kitty tab closes, OpenCode closes the session's tab.
// - Every window of a paired Kitty tab shows its Kitty window id as a faint watermark,
//   top right, while OpenCode is open (images made with ImageMagick `magick`).
// - Auto-saves the Kitty session "opencode" (tabs, splits, folders, editors; not OpenCode
//   itself), which ~/.config/kitty/opencode.py loads with goto_session: every 5 minutes,
//   and at most once a minute after a change.
// - Closing a session tab in OpenCode closes its Kitty tab (with Kitty's confirmation
//   when something other than an idle shell runs in it).
// - Reports a running reply to Kitty (user variable oc_busy), so the layout switch of
//   ~/.config/kitty/opencode.py never restarts OpenCode in the middle of a reply.
// - <leader>o pastes the last shell block, without pressing Enter, into an idle shell
//   of the paired tab (else a new split), and focuses it.
// Two layouts: OpenCode in an os-window-dock (tabs in the same OS window), or OpenCode
// alone in one OS window and the tabs in exactly one other OS window of the same Kitty.
// Runs only in an OpenCode started with OC_KITTY_SYNC=1 (ctrl+alt+o, ~/.config/kitty/opencode.py).
// Kitty needs (~/.config/kitty/opencode.conf): watcher ~/.config/opencode/plugins/kitty-sessions/kitty_sessions.py
// ~/.config/kitty/tab_bar.py marks paired tabs with a robot icon and the session's
// number in OpenCode's session tabs.
import { spawn } from "node:child_process"
import { appendFile, readFile, readlink, rename, rm, writeFile } from "node:fs/promises"
import { mkdirSync, rmSync } from "node:fs"
import { createServer } from "node:net"
import { homedir } from "node:os"
import { join } from "node:path"
import { Plugin } from "@opencode/plugin/tui"
import { SHELL_LANGUAGES, findLastBlock } from "../copy-code-block/tui.ts"

const SEND_ID = "local.send-last-code-block"
const KITTEN = join(import.meta.dirname, "kitty_sessions.py")
const SOCKET_DIR = join(process.env.XDG_RUNTIME_DIR ?? "/tmp", "oc-kitty")
// Debug log of every switch, cleared at logout with the runtime directory.
const LOG = join(SOCKET_DIR, "kitty-sessions.log")

const log = (message: string) => void appendFile(LOG, `${new Date().toISOString()} ${message}\n`).catch(() => {})
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

// Runs a command and returns stdout.
function run(command: string, args: string[], input = ""): Promise<string> {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { stdio: ["pipe", "pipe", "pipe"] })
    let out = ""
    let err = ""
    child.stdout.on("data", (chunk) => (out += chunk))
    child.stderr.on("data", (chunk) => (err += chunk))
    child.on("error", reject)
    child.on("close", (code) =>
      code === 0 ? resolve(out) : reject(new Error(err.trim() || `${command} ${args[0]} exited with ${code}`)),
    )
    child.stdin.end(input)
  })
}

// Runs `kitten @ <args>` and returns stdout.
const kitten = (args: string[], input = "") => run("kitten", ["@", ...args], input)

// Watermark images (one PNG per Kitty window id), drawn by Kitty top right at 30%.
// Kept in the XDG cache, not the runtime directory: a saved Kitty session stores each
// window's logo path, and the runtime directory is deleted at logout.
// Size, margin and color are part of the directory, so a change never reuses old images.
const LOGO_SIZE = 16
const LOGO_MARGIN = 2 // transparent pixels around the digits
const LOGO_COLOR = "777777" // mid gray: faint on a dark theme (Kitty adds 30% opacity)
const CACHE_DIR = process.env.XDG_CACHE_HOME || join(homedir(), ".cache")
const LOGO_DIR = join(CACHE_DIR, "oc-kitty", "logos", `${LOGO_SIZE}-${LOGO_MARGIN}-${LOGO_COLOR}`)
const LOGO_FONT = "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Bold.ttf"

// Gray window id on a transparent background (PNG32 keeps the alpha channel). -trim
// drops the font's empty line space above and below the digits, so the number sits
// close to the window's top edge.
const makeLogo = (id: number) =>
  run("magick", [
    "-background", "none", "-fill", `#${LOGO_COLOR}`, "-font", LOGO_FONT, "-pointsize", String(LOGO_SIZE),
    `label:${id}`, "-trim", "+repage", "-bordercolor", "none", "-border", String(LOGO_MARGIN),
    `PNG32:${join(LOGO_DIR, `${id}.png`)}`,
  ])

// Kitty session auto-save, loaded by ~/.config/kitty/opencode.py (goto_session).
const DATA_DIR = process.env.XDG_DATA_HOME || join(homedir(), ".local", "share")
const SESSION_FILE = join(DATA_DIR, "kitty", "sessions", "opencode.kitty-session")
const SAVE_EVERY = 5 * 60_000 // save at least this often
const SAVE_GAP = 60_000 // and after a change, but not more often than this
// Programs restarted with the session; any other program is restored as its shell.
const EDITORS = new Set(["nvim", "vim", "vi"])

// Reads one shell word (single quotes, double quotes, backslashes) starting at `start`;
// returns its value and the index after it.
function shellWord(line: string, start: number): [string, number] {
  let value = ""
  let i = start
  while (i < line.length && !/\s/.test(line[i])) {
    const c = line[i]
    if (c === "'") {
      const end = line.indexOf("'", i + 1)
      value += line.slice(i + 1, end < 0 ? line.length : end)
      i = end < 0 ? line.length : end + 1
    } else if (c === '"') {
      i++
      while (i < line.length && line[i] !== '"') value += line[i] === "\\" ? line[++i] : line[i], i++
      i++
    } else if (c === "\\") value += line[i + 1] ?? "", (i += 2)
    else value += c, i++
  }
  return [value, i]
}

// Kitty saves the program running in each shell (--use-foreground-process) as
// "cmd_at_shell_startup" in the first argument of its `launch` line. Keeps it only for
// editors, so a restore never re-runs something like `rm` or `terraform apply`.
export function keepOnlyEditors(session: string): string {
  const PREFIX = "kitty-unserialize-data="
  return session
    .split("\n")
    .map((line) => {
      if (!line.startsWith("launch ")) return line
      const [word, end] = shellWord(line, "launch ".length)
      if (!word.startsWith(PREFIX)) return line
      const data = JSON.parse(word.slice(PREFIX.length)) as { cmd_at_shell_startup?: string }
      const program = (data.cmd_at_shell_startup ?? "").trim().split(/\s+/).find((part) => !part.includes("="))
      if (data.cmd_at_shell_startup === undefined || EDITORS.has((program ?? "").split("/").pop()!)) return line
      delete data.cmd_at_shell_startup
      const quoted = `'${(PREFIX + JSON.stringify(data)).replaceAll("'", `'"'"'`)}'`
      return `launch ${quoted}${line.slice(end)}`
    })
    .join("\n")
}

type Answer = {
  error?: string
  status?: "ok" | "missing" | "shell" | "split"
  anchor?: number
  window?: number
  pid?: number
  away?: boolean
  moved?: boolean
}

type KittyWindow = { id: number; pid: number; at_prompt: boolean }

// Opens a new shell below `anchorID` and waits for its first prompt.
async function newShell(anchorID: number, cwd: string): Promise<KittyWindow> {
  const id = Number(
    (await kitten(["launch", "--match", `id:${anchorID}`, "--next-to", `id:${anchorID}`, "--location=hsplit", "--cwd", cwd, "--add-to-session=opencode"])).trim(),
  )
  return waitForPrompt(id)
}

// Waits for the first prompt of the new shell in window `id`, so a paste is not lost
// (max 10 s; zsh with zinit took about 3.5 s in testing).
async function waitForPrompt(id: number): Promise<KittyWindow> {
  for (let i = 0; i < 50; i++) {
    const all = JSON.parse(await kitten(["ls", "--match", `id:${id}`])) as { tabs: { windows: KittyWindow[] }[] }[]
    const window = all.flatMap((os) => os.tabs).flatMap((t) => t.windows).find((w) => w.id === id)
    if (window?.at_prompt) return window
    await sleep(200)
  }
  throw new Error("the new shell did not reach its prompt")
}

// Shows a Kitty notification from the shell with process `pid`, in the other OS window.
// Backup for focus-window: GNOME allows it after the <leader>o key press, but blocks it
// without a recent input event; a click on the notification always switches to the
// window. Kitty links an OSC 99 notification to the window that prints it, so the escape
// code is written to the terminal of that window's shell.
// The body shows the first line of `command` (max 80 characters), "…" when anything is
// cut, and the number of extra lines.
async function notify(pid: number, command: string): Promise<void> {
  const [first, ...rest] = command.trim().split("\n")
  const head = first.length > 80 ? first.slice(0, 79) : first
  const body = head + (head !== first || rest.length ? "…" : "") + (rest.length ? ` (+${rest.length} line${rest.length === 1 ? "" : "s"})` : "")
  const code = await run("kitten", ["notify", "--only-print-escape-code", "Command pasted", body])
  await appendFile(await readlink(`/proc/${pid}/fd/1`), code)
}

export default Plugin.define({
  id: "local.kitty-sessions",
  setup(context) {
    const selfID = process.env.KITTY_WINDOW_ID
    if (!selfID || process.env.OC_KITTY_SYNC !== "1") return
    // OpenCode reloads a changed plugin in the same process without stopping the old
    // copy, whose timers would keep running and fight the new one. Each copy takes a
    // generation number; a copy that is no longer the newest stops itself.
    const shared = globalThis as { __ocKittySessions?: number }
    const generation = (shared.__ocKittySessions = (shared.__ocKittySessions ?? 0) + 1)
    const newest = () => shared.__ocKittySessions === generation
    const toast = (message: string, variant: "success" | "warning" | "error") =>
      context.ui.toast.show({ message, variant })
    const routed = () => {
      const route = context.ui.router.current()
      return route.type === "session" ? route.sessionID : undefined
    }
    const directoryOf = (sessionID: string) =>
      context.data.session.get(sessionID)?.location?.directory ??
      (context.location ?? context.data.location.default()).directory
    const ask = async (command: "focus" | "adopt" | "shell" | "forget" | "close", sessionID: string) => {
      const answer = JSON.parse(await kitten(["kitten", KITTEN, command, selfID, sessionID, directoryOf(sessionID)])) as Answer
      log(`${command} ${sessionID}: ${JSON.stringify(answer)}`)
      if (answer.error) throw new Error(answer.error)
      return answer
    }

    // OpenCode tab numbers and states -> Kitty: each paired Kitty tab shows its session's
    // position in OpenCode's session tabs (session.tab.select.N) beside the robot icon,
    // both colored by the session's state (~/.config/kitty/tab_bar.py).
    // Sent only when something changes; "" forces the next send.
    let numbers = ""
    // Sessions open as OpenCode tabs at the last check (undefined: not known yet).
    let open: Set<string> | undefined
    type Tab = ReturnType<typeof context.ui.tabs.list>[number]
    // A question or permission first: it waits for the person, also during a reply.
    const stateOf = (tab: Tab) =>
      tab.attention ? "attention"
      : tab.busy ? "busy"
      : tab.unread === "error" ? "error"
      : tab.unread === "activity" ? "done"
      : "idle"
    const syncNumbers = () => {
      const tabs = context.ui.tabs.enabled() ? context.ui.tabs.list() : []
      closeGone(context.ui.tabs.enabled() ? new Set(tabs.map((tab) => tab.sessionID)) : undefined)
      const nums = JSON.stringify(Object.fromEntries(tabs.map((tab, i) => [tab.sessionID, i + 1])))
      const states = JSON.stringify(Object.fromEntries(tabs.map((tab) => [tab.sessionID, stateOf(tab)])))
      const next = nums + states
      if (next === numbers) return
      numbers = next
      // No retry on failure: the next change (or a new pairing) sends them again.
      // Two messages, so a Kitty still running an older kitty_sessions.py (it is loaded
      // once per Kitty start) keeps its numbers right and only rejects "states".
      kitten(["kitten", KITTEN, "numbers", selfID, nums, ""]).catch((error) => log(`numbers failed: ${error.message}`))
      kitten(["kitten", KITTEN, "states", selfID, states, ""]).catch((error) => log(`states failed: ${error.message}`))
    }

    // A session tab closed in OpenCode closes its Kitty tab. Only tabs this process saw
    // open and then saw go away count, so a start (empty list, then the restored tabs)
    // closes nothing. If several tabs vanish at once and none is left, it is more likely
    // a reload than a user action: nothing is closed.
    const closeGone = (now: Set<string> | undefined) => {
      const before = open
      open = now
      if (!before || !now) return
      const gone = [...before].filter((sessionID) => !now.has(sessionID))
      if (gone.length === 0) return
      if (now.size === 0 && gone.length > 1) return log(`all ${gone.length} tabs gone at once: not closing Kitty tabs`)
      for (const sessionID of gone)
        ask("close", sessionID).catch((error) => toast(`Kitty: ${error.message}`, "error"))
    }

    // OpenCode busy -> Kitty: the user variable oc_busy (1 or 0) on OpenCode's window, so
    // ~/.config/kitty/opencode.py does not restart OpenCode during a reply to switch
    // the layout. Busy: a session tab is replying, or the session shown is running.
    let busy: boolean | undefined
    const syncBusy = () => {
      const tabs = context.ui.tabs.enabled() ? context.ui.tabs.list() : []
      const sessionID = routed()
      const now = tabs.some((tab) => tab.busy) || (sessionID !== undefined && context.data.session.status(sessionID) === "running")
      if (now === busy) return
      busy = now
      kitten(["set-user-vars", "--match", `id:${selfID}`, `oc_busy=${now ? 1 : 0}`]).catch((error) => {
        busy = undefined // send it again in the next round
        log(`busy failed: ${error.message}`)
      })
    }

    // OpenCode -> Kitty. Returns the window id of a newly opened tab.
    const showInKitty = async (sessionID: string, command: "focus" | "adopt") => {
      const answer = await ask(command, sessionID)
      numbers = "" // a tab may have been paired: send the numbers again
      if (answer.moved === false) toast("Kitty tab paired, but it is busy: not moved to the session directory", "warning")
      if (answer.status !== "missing") return undefined
      const id = await kitten([
        "launch",
        "--type=tab",
        "--match", `id:${answer.anchor}`,
        "--keep-focus",
        "--add-to-session=opencode",
        "--cwd", directoryOf(sessionID),
        "--var", `oc_session=${sessionID}`,
        "--tab-title", context.data.session.get(sessionID)?.title ?? sessionID,
      ])
      numbers = "" // the new tab needs its number too
      return Number(id.trim())
    }

    // shortcut: checks the route every 200 ms in-process (no subprocess) instead of
    // a Solid effect; replace it if the router turns out to be reactive.
    // The first session shown after start adopts the active Kitty tab if that tab has
    // no session yet: it is the tab OpenCode was opened from.
    let first = true
    let shown: string | undefined
    const timer = setInterval(() => {
      if (!newest()) return stop()
      syncNumbers()
      syncBusy()
      const sessionID = routed()
      if (sessionID === shown) return
      shown = sessionID
      if (!sessionID) return
      const command = first ? "adopt" : "focus"
      first = false
      showInKitty(sessionID, command).catch((error) => toast(`Kitty: ${error.message}`, "error"))
    }, 200)

    // Watermarks: Kitty puts the window id in every window of a paired tab and removes it
    // elsewhere; it answers with the windows that still need an image, made here.
    // shortcut: one `kitten` call every 2 s, because new splits raise no OpenCode event.
    mkdirSync(LOGO_DIR, { recursive: true })

    // Session auto-save: Kitty saves every window except OpenCode's to a temporary file,
    // the filter keeps only editors, and a rename replaces the session file at once.
    mkdirSync(join(DATA_DIR, "kitty", "sessions"), { recursive: true })
    let lastLayout = ""
    let changed = false
    let lastSave = 0
    const saveSession = async () => {
      const raw = `${SESSION_FILE}.saving.kitty-session`
      const ready = `${SESSION_FILE}.new`
      const options = "--save-only --use-foreground-process --os-window-geometry '--match=session:opencode and not var:oc_host'"
      await kitten(["action", `save_as_session ${options} ${raw}`])
      await writeFile(ready, keepOnlyEditors(await readFile(raw, "utf8")))
      await rename(ready, SESSION_FILE)
      await rm(raw, { force: true })
    }
    // Called every logos round (2 s) with Kitty's layout fingerprint.
    const autoSave = async (layout: string | undefined, windows: number | undefined) => {
      if (layout === undefined || !windows) return // old watcher code, or nothing to save
      if (layout !== lastLayout) (changed = true), (lastLayout = layout)
      const since = Date.now() - lastSave
      if (!(changed && since >= SAVE_GAP) && since < SAVE_EVERY) return
      lastSave = Date.now()
      changed = false
      await saveSession().catch((error) => log(`session save failed: ${error.message}`))
    }

    let logoBusy = false
    const syncLogos = async () => {
      if (logoBusy || !newest()) return
      logoBusy = true
      try {
        const answer = JSON.parse(await kitten(["kitten", KITTEN, "logos", selfID, LOGO_DIR, ""])) as {
          missing?: number[]
          layout?: string
          windows?: number
        }
        for (const id of answer.missing ?? []) await makeLogo(id)
        await autoSave(answer.layout, answer.windows)
      } catch (error) {
        log(`logos failed: ${error instanceof Error ? error.message : String(error)}`)
      } finally {
        logoBusy = false
      }
    }
    void syncLogos()
    const logoTimer = setInterval(() => void syncLogos(), 2000)

    // Kitty -> OpenCode.
    mkdirSync(SOCKET_DIR, { recursive: true })
    const path = join(SOCKET_DIR, `${selfID}.sock`)
    rmSync(path, { force: true })
    const follow = async (data: string) => {
      let session: string
      let close: boolean | undefined
      let notice: string | undefined
      try {
        ;({ session, close, toast: notice } = JSON.parse(data) as { session: string; close?: boolean; toast?: string })
      } catch {
        return log(`bad message: ${data}`)
      }
      // A message from ~/.config/kitty/opencode.py (layout switch refused).
      if (notice) return toast(notice, "warning")
      if (close) {
        // The last window of the session's Kitty tab closed: close the session's tab
        // here too (the session itself is kept). Without session tabs, leave it.
        log(`Kitty tab of ${session} closed`)
        if (context.ui.tabs.enabled()) context.ui.tabs.close(session)
        else if (session === routed()) context.ui.router.navigate({ type: "home" })
        return
      }
      log(`Kitty tab -> ${session} (OpenCode shows ${routed()})`)
      if (session === routed()) return
      // The tab of a deleted session: unpair it instead of opening a session that is gone.
      // The plugin API does not say whether sync() rejects for an unknown session or
      // resolves and get() returns nothing, so both count as "gone".
      const known = await context.data.session.sync(session).then(
        () => context.data.session.get(session),
        (error) => void log(`sync ${session} failed: ${error instanceof Error ? error.message : String(error)}`),
      )
      if (!known) return void (await ask("forget", session))
      shown = session // so the route check does not send it back to Kitty
      first = false
      if (context.ui.tabs.enabled()) context.ui.tabs.focus(session)
      else context.ui.router.navigate({ type: "session", sessionID: session })
    }
    const server = createServer((socket) => {
      let data = ""
      socket.on("data", (chunk) => (data += chunk))
      socket.on("end", () => void follow(data).catch((error) => toast(`Kitty: ${error.message}`, "error")))
    })
    server.listen(path)

    // <leader>o
    const sendLast = async () => {
      // An older copy of this plugin may still hold the key: only the newest pastes.
      if (!newest()) return
      try {
        const sessionID = routed()
        if (!sessionID) return toast("Open a session first", "warning")
        const code = await findLastBlock(context.data, sessionID, SHELL_LANGUAGES)
        if (code === undefined) return toast("No sh code block found", "warning")
        let answer = await ask("shell", sessionID)
        if (answer.status === "missing") {
          // No tab for this session yet: open one, as switching sessions does, and
          // use its shell once it is ready.
          const id = await showInKitty(sessionID, "focus")
          if (id !== undefined) await waitForPrompt(id)
          answer = await ask("shell", sessionID)
          if (answer.status === "missing") throw new Error("no Kitty tab for this session")
        }
        const target =
          answer.status === "shell"
            ? { id: answer.window!, pid: answer.pid! }
            : await newShell(answer.anchor!, directoryOf(sessionID))
        // Bracketed paste keeps multi-line commands in the prompt instead of running them.
        await kitten(["send-text", "--match", `id:${target.id}`, "--bracketed-paste=auto", "--stdin"], code)
        await kitten(["focus-window", "--match", `id:${target.id}`])
        if (answer.away) {
          // The paste is done: a failed notification must not report it as failed.
          await notify(target.pid, code).catch(() => {})
          return toast("Pasted in the other Kitty window; press Enter to run it", "success")
        }
        toast("Pasted; press Enter to run it", "success")
      } catch (error) {
        toast(`Send failed: ${error instanceof Error ? error.message : String(error)}`, "error")
      }
    }

    context.keymap.layer(() => ({
      mode: "global",
      commands: [
        { id: SEND_ID, title: "Paste last command in Kitty shell", bind: "<leader>o", palette: true, run: () => void sendLast() },
      ],
      bindings: [SEND_ID],
    }))

    // The socket path is shared by every copy: only the newest one may remove it.
    function stop() {
      clearInterval(timer)
      clearInterval(logoTimer)
      server.close()
      if (newest()) rmSync(path, { force: true })
    }
    return stop
  },
})
