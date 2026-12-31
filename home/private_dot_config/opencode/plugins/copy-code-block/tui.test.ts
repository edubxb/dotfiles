// Run: bun test ~/.config/opencode/plugins/copy-code-block
import { expect, mock, test } from "bun:test"

// The plugin API only exists inside OpenCode; lastCodeBlock does not need it.
mock.module("@opencode/plugin/tui", () => ({ Plugin: { define: (plugin: unknown) => plugin } }))
const { lastCodeBlock } = await import("./tui.ts")

const SHELL = new Set(["bash"])
const block = (...lines: string[]) => lines.join("\n")

test("returns the last block in the languages", () => {
  const text = block("```bash", "echo one", "```", "text", "```bash", "echo two", "```")
  expect(lastCodeBlock(text, SHELL)).toBe("echo two")
})

test("reads tilde fences", () => {
  expect(lastCodeBlock(block("~~~bash", "ls", "~~~"), SHELL)).toBe("ls")
})

test("reads an empty block", () => {
  expect(lastCodeBlock(block("```bash", "```"), SHELL)).toBe("")
})

test("skips untagged blocks", () => {
  expect(lastCodeBlock(block("```", "ls", "```"), SHELL)).toBeUndefined()
})

test("finds a block nested in a list and removes its indent", () => {
  const text = block("1. Step", "   - Sub step", "     ```bash", "     ls -la", "       --color", "     ```")
  expect(lastCodeBlock(text, SHELL)).toBe(block("ls -la", "  --color"))
})

test("ends a block at a longer closing fence", () => {
  const text = block("```bash", "echo one", "````", "prose", "```text", "two", "```")
  expect(lastCodeBlock(text, SHELL)).toBe("echo one")
})
