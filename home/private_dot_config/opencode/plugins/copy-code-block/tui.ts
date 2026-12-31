// <leader>k copies the last shell block (a command to run) of the latest assistant
// reply to the clipboard with `wl-copy`.
// `messages.copy` (<leader>y) copies the whole message; this works on the code only.
// kitty-sessions imports `findLastBlock` and `SHELL_LANGUAGES` from here for <leader>o.
import { spawn } from "node:child_process"
import { Plugin } from "@opencode/plugin/tui"
import type { Data } from "@opencode/plugin/tui/context"

const COPY_ID = "local.copy-last-code-block"

// A fenced block: an opening fence of 3+ backticks or tildes with an optional
// language, the body, and a closing fence of at least as many of the same
// character. Any indent is accepted, so blocks nested in lists are found.
const FENCE = /^( *)((`|~)\3{2,})([^\n]*)\n(?:([\s\S]*?)\n)? *\2\3*[ \t]*$/gm

// Blocks that <leader>k copies and kitty-sessions pastes with <leader>o: commands
// to run only (not console output, not diffs). code-block-decoration frames more
// languages than these; this list is on purpose, not a mirror of that plugin.
export const SHELL_LANGUAGES = new Set(["bash", "sh", "shell", "zsh"])

export function lastCodeBlock(text: string, languages: Set<string>): string | undefined {
  let last: string | undefined
  for (const [, indent, , , info, body = ""] of text.matchAll(FENCE)) {
    const language = info.trim().split(/\s+/)[0].toLowerCase()
    // Remove the fence's indent from each line, as Markdown does.
    if (languages.has(language)) last = indent ? body.replace(new RegExp(`^ {0,${indent.length}}`, "gm"), "") : body
  }
  return last
}

// Last block in `languages` from the newest assistant reply of `sessionID` that has one.
export async function findLastBlock(data: Data, sessionID: string, languages: Set<string>) {
  await data.session.message.sync(sessionID)
  const messages = data.session.message.list(sessionID)
  for (let i = messages.length - 1; i >= 0; i--) {
    const message = messages[i]
    if (message.type !== "assistant") continue
    const text = message.content
      .flatMap((part) => (part.type === "text" ? [part.text] : []))
      .join("\n")
    const code = lastCodeBlock(text, languages)
    if (code !== undefined) return code
  }
  return undefined
}

function copyToClipboard(text: string): Promise<void> {
  return new Promise((resolve, reject) => {
    // wl-copy forks to keep serving the clipboard, so wait for "exit", not "close".
    const child = spawn("wl-copy", [], { stdio: ["pipe", "ignore", "ignore"] })
    child.on("error", reject)
    child.on("exit", (code) => (code === 0 ? resolve() : reject(new Error(`wl-copy exited with ${code}`))))
    child.stdin.end(text)
  })
}

export default Plugin.define({
  id: "local.copy-code-block",
  setup(context) {
    const toast = (message: string, variant: "success" | "warning" | "error") =>
      context.ui.toast.show({ message, variant })

    const copyLast = async () => {
      try {
        const route = context.ui.router.current()
        if (route.type !== "session") return toast("Open a session first", "warning")
        const code = await findLastBlock(context.data, route.sessionID, SHELL_LANGUAGES)
        if (code === undefined) return toast("No sh or bash block found", "warning")
        await copyToClipboard(code)
        const lines = code.split("\n").length
        toast(`Copied ${lines} line${lines === 1 ? "" : "s"}`, "success")
      } catch (error) {
        toast(`Copy failed: ${error instanceof Error ? error.message : String(error)}`, "error")
      }
    }

    context.keymap.layer(() => ({
      mode: "global",
      commands: [
        { id: COPY_ID, title: "Copy last code block", bind: "<leader>k", palette: true, run: () => void copyLast() },
      ],
      bindings: [COPY_ID],
    }))
  },
})
