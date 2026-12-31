// Run: bun test ~/.config/opencode/plugins/kitty-sessions
import { expect, mock, test } from "bun:test"

// The plugin API only exists inside OpenCode; keepOnlyEditors does not need it.
mock.module("@opencode/plugin/tui", () => ({ Plugin: { define: (plugin: unknown) => plugin } }))
mock.module("../copy-code-block/tui.ts", () => ({ SHELL_LANGUAGES: new Set(), findLastBlock: () => undefined }))
const { keepOnlyEditors } = await import("./tui.ts")

const line = (data: object, rest = " --var=oc_session=ses_1 --logo=/c/1.png") =>
  `launch '${`kitty-unserialize-data=${JSON.stringify(data)}`.replaceAll("'", `'"'"'`)}'${rest}`
const parsed = (text: string) => JSON.parse(text.match(/^launch '(.*?)'(?: |$)/)![1].slice("kitty-unserialize-data=".length))

test("keeps Neovim", () => {
  const input = `launch 'kitty-unserialize-data={"id": 14, "cmd_at_shell_startup": "nvim live/inputs.hcl"}' --var=oc_session=ses_1`
  expect(keepOnlyEditors(input)).toBe(input)
})

test("keeps editors after env assignments and with a path", () => {
  const input = line({ id: 2, cmd_at_shell_startup: "NVIM_APPNAME=lazyvim /usr/bin/nvim ." })
  expect(keepOnlyEditors(input)).toBe(input)
})

test("turns any other program back into the shell, and keeps the rest of the line", () => {
  const out = keepOnlyEditors(line({ id: 3, cmd_at_shell_startup: "terraform apply" }))
  expect(parsed(out)).toEqual({ id: 3 })
  expect(out.endsWith(" --var=oc_session=ses_1 --logo=/c/1.png")).toBe(true)
})

test("handles single quotes inside the saved command", () => {
  const out = keepOnlyEditors(line({ id: 4, cmd_at_shell_startup: "echo 'it''s'" }))
  expect(parsed(out.replaceAll(`'"'"'`, "'"))).toEqual({ id: 4 })
})

test("leaves other lines and launch lines without saved data alone", () => {
  const input = ["new_tab Jira", "layout splits", "launch --var=oc_host=1 opencode -c", line({ id: 5 })].join("\n")
  expect(keepOnlyEditors(input)).toBe(input)
})
