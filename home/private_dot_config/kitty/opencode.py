# ctrl+alt+o>a (opencode.conf): opens OpenCode for the kitty-sessions plugin
# (~/.config/opencode/plugins/kitty-sessions), in the layout that fits the monitors:
# - one monitor: a dock on the left of the current OS window;
# - two or more: its own OS window (move it to the other monitor once; GNOME keeps it).
# ctrl+alt+o>d and ctrl+alt+o>w pass "dock" or "window" to force that layout.
# If OpenCode is already open (a window with the user variable oc_host), the shortcut
# never starts a second copy:
# - >a focuses OpenCode; when OpenCode already has the focus, it switches the layout
#   (dock <-> own OS window);
# - >d and >w focus OpenCode, or switch to that layout when it has the other one.
# Kitty cannot move a dock to an OS window or back, so a switch closes OpenCode and
# starts it again (`opencode -c` reopens the last session). It is refused while the
# plugin reports a running reply (user variable oc_busy=1).
import json
import os
import socket
from typing import Any

from kittens.tui.handler import result_handler
from kitty.fast_data_types import glfw_get_monitor_names

# Marks the window for the plugin (OC_KITTY_SYNC) and for tab_bar.py and the
# session auto-save (oc_host).
COMMON = ('--env=OC_KITTY_SYNC=1', '--var=oc_host=1', '--add-to-session=!')
OPENCODE = ('opencode', '-c')
# Tabs, splits and folders as the plugin last auto-saved them (Kitty session "opencode").
SESSION = os.path.expanduser('~/.local/share/kitty/sessions/opencode.kitty-session')
# The plugin's sockets, one per OpenCode window id (tui.ts).
SOCKET_DIR = os.path.join(os.environ.get('XDG_RUNTIME_DIR', '/tmp'), 'oc-kitty')


def main(args: list[str]) -> None:
    pass


def find_host(boss: Any) -> Any:
    return next((w for w in boss.window_id_map.values() if w.user_vars.get('oc_host')), None)


def layout_of(w: Any) -> str:
    tab = w.tabref()
    return 'dock' if tab is not None and tab.windows.is_in_os_window_dock(w) else 'window'


def launch(boss: Any, source: Any, layout: str) -> None:
    if layout == 'window':
        args = ('launch', '--type=os-window', '--cwd=current', *COMMON, *OPENCODE)
    else:
        args = ('launch', '--type=os-window-dock', '--dock-edge=left', '--dock-size=125', *COMMON, *OPENCODE)
    boss.call_remote_control(source, args)


def tell(host: Any, message: str) -> None:
    # Shows `message` as a toast in OpenCode, through the plugin's socket.
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(0.05)  # this runs in Kitty's main loop: never block it for long
    try:
        s.connect(os.path.join(SOCKET_DIR, f'{host.id}.sock'))
        s.sendall(json.dumps({'toast': message}).encode())
    except OSError:
        pass
    finally:
        s.close()


def switch(boss: Any, host: Any, layout: str) -> None:
    if host.user_vars.get('oc_busy') == '1':
        boss.set_active_window(host, switch_os_window_if_needed=True)
        return tell(host, 'OpenCode is busy: layout not changed')
    # The new OpenCode starts from the window used last before OpenCode, not from
    # OpenCode itself, which is closing (with its OS window, in the window layout).
    others = [w for w in boss.all_windows if not w.user_vars.get('oc_host')]
    if not others:
        return tell(host, 'No other Kitty window to start OpenCode from')
    source = max(others, key=lambda w: w.last_focused_at)
    boss.mark_window_for_close(host)
    launch(boss, source, layout)


@result_handler(no_ui=True)
def handle_result(args: list[str], answer: Any, target_window_id: int, boss: Any) -> None:
    choice = args[1] if len(args) > 1 else ''
    host = find_host(boss)
    if host is not None:
        current = layout_of(host)
        if choice:
            wanted = choice
        elif boss.active_window is host:
            wanted = 'window' if current == 'dock' else 'dock'
        else:
            wanted = current
        if wanted == current:
            boss.set_active_window(host, switch_os_window_if_needed=True)
        else:
            switch(boss, host, wanted)
        return
    # goto_session switches to the session when its tabs are open, and loads the file
    # into the current OS window when they are not, so tabs are never duplicated.
    if os.path.exists(SESSION):
        boss.call_remote_control(boss.window_id_map.get(target_window_id), ('action', 'goto_session', SESSION))
        # An older session file may still hold an OpenCode window: use it, not a second one.
        host = find_host(boss)
        if host is not None:
            boss.set_active_window(host, switch_os_window_if_needed=True)
            return
    if not choice:
        choice = 'window' if len(glfw_get_monitor_names()) > 1 else 'dock'
    launch(boss, boss.window_id_map.get(target_window_id), choice)
