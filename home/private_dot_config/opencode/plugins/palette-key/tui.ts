// ctrl+p opens the command palette without the "ctrl+p commands" hint in the prompt
// footer. OpenCode shows that hint whenever `command.palette.show` has a key, and has
// no setting to hide it, so cli.json unbinds it ("none") and this command takes the key.
import { Plugin } from "@opencode/plugin/tui"

const ID = "local.palette-key"

export default Plugin.define({
  id: "local.palette-key",
  setup(context) {
    context.keymap.layer(() => ({
      mode: "global",
      commands: [
        { id: ID, title: "Open command palette", bind: "ctrl+p", palette: false, run: () => context.keymap.dispatch("command.palette.show") },
      ],
      bindings: [ID],
    }))
  },
})
