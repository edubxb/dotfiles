# Kitty side of the kitty-sessions OpenCode plugin (tui.ts, next to this file).
# A Kitty tab is paired with an OpenCode session when one of its windows has the
# user variable oc_session=<session id>. This file is used in two ways:
# 1. As a custom kitten, run by the plugin, which prints a JSON answer:
#    kitten @ kitten kitty_sessions.py <focus|adopt|shell|forget|close> <OpenCode window id> <session id> <session directory>
#    kitten @ kitten kitty_sessions.py numbers <OpenCode window id> <JSON session id -> number> ""
#    kitten @ kitten kitty_sessions.py states <OpenCode window id> <JSON session id -> state> ""
#    kitten @ kitten kitty_sessions.py logos <OpenCode window id> <watermark image directory> ""
# 2. As a global watcher (kitty.conf: watcher <path to this file>): sends the
#    session of the newly active tab to the plugin sockets, so OpenCode follows,
#    tells OpenCode to close a session's tab when the last window of its Kitty tab
#    closes, and redraws the tab bars when the OpenCode window closes.
import json
import os
import shlex
import socket
from typing import Any

from kittens.tui.handler import result_handler

VAR = 'oc_session'
NUM = 'oc_num'  # the session's position in OpenCode's session tabs
STATE = 'oc_state'  # its state there: busy, attention, error, done or idle (tab_bar.py colors)
SOCKET_DIR = os.path.join(os.environ.get('XDG_RUNTIME_DIR', '/tmp'), 'oc-kitty')
SHELLS = {'zsh', 'bash'}
# The Kitty session the plugin auto-saves (opencode.kitty-session, loaded by
# ~/.config/kitty/opencode.py); tui.ts uses the same name.
SESSION = 'opencode'


def session_of(tab: Any) -> str | None:
    for w in tab:
        if s := w.user_vars.get(VAR):
            return str(s)
    return None


def paired_tab(boss: Any, session: str) -> Any:
    return next((t for t in boss.all_tabs if session_of(t) == session), None)


def foreground_exe(w: Any) -> str:
    fg = w.child.foreground_processes
    return os.path.basename((fg[0].get('cmdline') or [''])[0]).lstrip('-') if fg else ''


def is_idle_shell(w: Any) -> bool:
    return bool(w.at_prompt) and foreground_exe(w) in SHELLS


def layout(boss: Any) -> dict[str, Any]:
    # What the session auto-save stores, as a fingerprint the plugin compares between
    # rounds: OS windows, tabs (order, layout, active), windows (folder, program,
    # pairing). Only the windows the save keeps: in the Kitty session SESSION (what
    # `--match=session:` checks), never the OpenCode window. `windows` counts them; with
    # 0, Kitty shows a "nothing to save" error, so the plugin skips the save.
    state = []
    count = 0
    for tm in boss.os_window_map.values():
        tabs = []
        for tab in tm.tabs:
            windows = [
                (w.id, w.child.current_cwd, foreground_exe(w), w.user_vars.get(VAR))
                for w in tab
                if w.created_in_session_name == SESSION and not w.user_vars.get('oc_host')
            ]
            count += len(windows)
            tabs.append((tab.id, tab.current_layout.name, windows))
        state.append((tm.os_window_id, tm.active_tab_idx, tabs))
    return {'layout': json.dumps(state), 'windows': count}


# Children every idle shell keeps (the Oh My Posh prompt helper, `oh-my-posh serve`).
HELPERS = {'oh-my-posh'}


def has_jobs(w: Any) -> bool:
    # True when the window's shell has a child process other than a prompt helper: a
    # job suspended with Ctrl+Z or started with `&`. Unknown counts as True (ask first).
    pid = w.child.root_pid
    try:
        with open(f'/proc/{pid}/task/{pid}/children') as f:
            children = f.read().split()
        for child in children:
            with open(f'/proc/{child}/comm') as f:
                if f.read().strip() not in HELPERS:
                    return True
    except OSError:
        return True
    return False


def focus(boss: Any, me: Any, session: str, adopt: bool, directory: str) -> dict[str, Any]:
    # Activates the paired tab without moving the focus. Without a paired tab:
    # with `adopt`, pairs the active tab if it has no session yet and moves its
    # shell to the session's `directory`, else returns the window next to which
    # the plugin opens a new tab.
    if (tab := paired_tab(boss, session)) is not None:
        tm = tab.tab_manager_ref()
        if tm is not None and tm.active_tab is not tab:
            focused = boss.active_window
            tm.set_active_tab(tab)
            # A tab switch moves the focus into the new tab, also away from an
            # OS window dock (OpenCode in the dock layout): put it back.
            if focused is not None and boss.active_window is not focused:
                boss.set_active_window(focused)
        return {'status': 'ok'}

    own_tab = me.tabref()
    if own_tab is None:
        return {'error': 'OpenCode tab not found in Kitty'}
    own_tm = own_tab.tab_manager_ref()
    if own_tab.windows.is_in_os_window_dock(me):
        tm, anchor = own_tm, me  # dock layout: the tabs are in OpenCode's OS window
    else:
        others = [tm for tm in boss.os_window_map.values() if tm is not own_tm]
        if len(others) != 1 or others[0].active_window is None:
            return {'error': 'expected OpenCode in a dock, or exactly one other Kitty OS window'}
        tm, anchor = others[0], others[0].active_window  # two monitors: the other OS window

    tab = tm.active_tab
    if adopt and tab is not None and session_of(tab) is None:
        windows = [w for w in tab if not tab.windows.is_in_os_window_dock(w)]
        if windows:
            w = windows[0]
            w.set_user_var(VAR, session)
            # Saved with the session: the save matches windows, so every split joins it.
            tab.created_in_session_name = SESSION
            for x in windows:
                x.created_in_session_name = SESSION
            tm.mark_tab_bar_dirty()  # redraw, so tab_bar.py shows the marker
            return {'status': 'ok', 'moved': move_shell(w, directory)}
    return {'status': 'missing', 'anchor': anchor.id}


def move_shell(w: Any, directory: str) -> bool:
    # Changes the directory of an idle shell to `directory`. Returns False when the
    # window runs something else, so it is left alone.
    if os.path.realpath(w.child.current_cwd or '') == os.path.realpath(directory):
        return True
    if not is_idle_shell(w):
        return False
    # Ctrl+E Ctrl+U first: end of line, then clear it (zsh and bash, Emacs keys),
    # so text typed at the prompt cannot join the command.
    w.write_to_child(f'\x05\x15cd -- {shlex.quote(directory)}\r')
    return True


def shell(boss: Any, me: Any, session: str) -> dict[str, Any]:
    # The shell for <leader>o: an idle shell in the paired tab (its active window
    # first), else the window to split for a new one. Without a paired tab, the
    # plugin opens one first.
    tab = paired_tab(boss, session)
    if tab is None:
        return {'status': 'missing'}
    windows = [w for w in tab if not tab.windows.is_in_os_window_dock(w)]
    if not windows:
        return {'error': 'the Kitty tab of this session has no windows'}
    active = tab.active_window if tab.active_window in windows else windows[0]
    away = active.os_window_id != me.os_window_id
    for w in [active, *windows]:
        if is_idle_shell(w):
            return {'status': 'shell', 'window': w.id, 'pid': w.child.root_pid, 'away': away}
    return {'status': 'split', 'anchor': active.id, 'away': away}


def forget(boss: Any, session: str) -> dict[str, Any]:
    # Unpairs the tab of a session that OpenCode no longer knows (deleted), so it
    # loses the robot icon and stops sending that session to OpenCode.
    if (tab := paired_tab(boss, session)) is not None:
        for w in tab:
            if w.user_vars.get(VAR) == session:
                w.set_user_var(VAR, None)
        if (tm := tab.tab_manager_ref()) is not None:
            tm.mark_tab_bar_dirty()
    return {'status': 'ok'}


def close(boss: Any, me: Any, session: str) -> dict[str, Any]:
    # Closes the tab of a session whose OpenCode tab was closed. A tab with only idle
    # shells (no suspended or background jobs) closes at once; a tab running anything
    # else goes through Kitty's close confirmation (confirm_os_window_close), so nothing
    # is killed silently.
    tab = paired_tab(boss, session)
    if tab is None:
        return {'status': 'missing'}
    # Docks (OpenCode in the dock layout) sit in the active tab but are not part of it.
    windows = [w for w in tab if not tab.windows.is_in_os_window_dock(w)]
    if any(w is me for w in windows):
        return {'error': 'not closing the Kitty tab that holds OpenCode'}
    if all(is_idle_shell(w) and not has_jobs(w) for w in windows):
        boss.close_tab_no_confirm(tab)
        return {'status': 'ok'}
    boss.close_tab(tab)
    return {'status': 'confirm'}


# Watermark image set per window id, so each round only changes what moved.
_logos: dict[int, str] = {}


def clear_logos(boss: Any, keep: set[int] | frozenset[int] = frozenset()) -> None:
    for wid in [wid for wid in _logos if wid not in keep]:
        if (w := boss.window_id_map.get(wid)) is not None:
            w.set_logo('')
        del _logos[wid]


def logos(boss: Any, directory: str) -> dict[str, Any]:
    # A faint watermark with the Kitty window id, top right, in every window of a
    # paired tab (<directory>/<window id>.png, made by the plugin). Other windows lose
    # theirs. Returns the window ids whose image does not exist yet.
    wanted: set[int] = set()
    missing = []
    for tab in boss.all_tabs:
        if session_of(tab) is None:
            continue
        for w in tab:
            if tab.windows.is_in_os_window_dock(w):
                continue
            wanted.add(w.id)
            path = os.path.join(directory, f'{w.id}.png')
            if _logos.get(w.id) == path:
                continue
            if not os.path.exists(path):
                missing.append(w.id)
                continue
            w.set_logo(path, 'top-right', 0.3)
            _logos[w.id] = path
    clear_logos(boss, keep=wanted)
    return {'status': 'ok', 'missing': missing}


def states(boss: Any, mapping: dict[str, str]) -> dict[str, Any]:
    # Copies OpenCode's session tab states (session id -> busy, attention, error, done or
    # idle) to the user variable STATE of each paired tab, for ~/.config/kitty/tab_bar.py.
    # A session that is not open as an OpenCode tab gets none.
    for tm in boss.os_window_map.values():
        for tab in tm.tabs:
            for w in tab:
                if session := w.user_vars.get(VAR):
                    value = mapping.get(str(session))
                    if w.user_vars.get(STATE) != value:
                        w.set_user_var(STATE, value)
                        tm.mark_tab_bar_dirty()
                    break
    return {'status': 'ok'}


def numbers(boss: Any, mapping: dict[str, int]) -> dict[str, Any]:
    # Copies OpenCode's session tab numbers (session id -> position) to the user
    # variable NUM of each paired tab, for ~/.config/kitty/tab_bar.py, and orders the
    # numbered tabs like OpenCode's tabs. A session that is not open as an OpenCode
    # tab gets no number; unnumbered tabs keep their place.
    for tm in boss.os_window_map.values():
        numbered = []
        for tab in tm.tabs:
            for w in tab:
                if session := w.user_vars.get(VAR):
                    number = mapping.get(str(session))
                    value = str(number) if number is not None else None
                    if w.user_vars.get(NUM) != value:
                        w.set_user_var(NUM, value)
                        tm.mark_tab_bar_dirty()
                    if number is not None:
                        numbered.append((number, tab))
                    break
        wanted = [tab.id for _, tab in sorted(numbered, key=lambda pair: pair[0])]
        if wanted != [tab.id for _, tab in numbered]:
            active = tm.active_tab
            # Puts the numbered tabs in OpenCode's order, inside the slots they use now.
            tm.apply_tab_ordering(wanted)
            # apply_tab_ordering keeps the active index, not the active tab: restore it.
            if active is not None:
                tm.set_active_tab_idx(tm.tabs.index(active))
            tm.mark_tab_bar_dirty()
    return {'status': 'ok'}


def main(args: list[str]) -> None:
    pass


@result_handler(no_ui=True)
def handle_result(args: list[str], answer: Any, target_window_id: int, boss: Any) -> str:
    _, command, self_id, session, directory = args
    me = boss.window_id_map.get(int(self_id))
    if me is None:
        return json.dumps({'error': 'OpenCode window not found in Kitty'})
    if command in ('focus', 'adopt'):
        return json.dumps(focus(boss, me, session, command == 'adopt', directory))
    if command == 'shell':
        return json.dumps(shell(boss, me, session))
    if command == 'forget':
        return json.dumps(forget(boss, session))
    if command == 'close':
        return json.dumps(close(boss, me, session))
    if command == 'logos':  # here the session argument is the image directory
        return json.dumps({**logos(boss, session), **layout(boss)})
    if command == 'numbers':  # here the session argument is a JSON map: session id -> number
        return json.dumps(numbers(boss, json.loads(session)))
    if command == 'states':  # here the session argument is a JSON map: session id -> state
        return json.dumps(states(boss, json.loads(session)))
    return json.dumps({'error': f'unknown command {command}'})


def on_close(boss: Any, window: Any, data: dict[str, Any]) -> None:
    # When the OpenCode window closes, redraw every tab bar so ~/.config/kitty/tab_bar.py
    # hides the robot icon at once, not at the next unrelated redraw.
    if window.user_vars.get('oc_host'):
        for tm in boss.os_window_map.values():
            tm.mark_tab_bar_dirty()
        clear_logos(boss)  # the watermarks show only while OpenCode is open
        return
    session = window.user_vars.get(VAR)
    tab = window.tabref()
    if tab is None:
        return
    # Kitty calls on_close before it removes the window from its tab.
    others = [w for w in tab if w is not window and not tab.windows.is_in_os_window_dock(w)]
    if not session:
        # Not the paired window: in a paired tab, the window with the pairing stays
        # open, so the tab is not closing.
        return
    if others:
        # The tab stays: keep it paired by moving the variables to a remaining window.
        for key in (VAR, NUM, STATE):
            if (value := window.user_vars.get(key)) is not None:
                others[0].set_user_var(key, value)
        return
    # The last window of a paired tab: close the session's tab in OpenCode too. Unpair
    # it first, so OpenCode's answering "close" does not find this closing tab again.
    window.set_user_var(VAR, None)
    send({'session': str(session), 'close': True})


def send(payload: dict[str, Any]) -> None:
    # Sends `payload` to every running OpenCode with the plugin (one socket each).
    message = (json.dumps(payload) + '\n').encode()
    try:
        names = os.listdir(SOCKET_DIR)
    except OSError:
        return
    for name in names:
        if not name.endswith('.sock'):
            continue
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(0.05)  # this runs in Kitty's main loop: never block it for long
        try:
            s.connect(os.path.join(SOCKET_DIR, name))
            s.sendall(message)
        except OSError:
            pass  # a stale socket from an OpenCode that exited
        finally:
            s.close()


# Last session sent per OS window, so the many tab bar redraws send only changes.
_last: dict[int, str] = {}


def on_tab_bar_dirty(boss: Any, window: Any, data: dict[str, Any]) -> None:
    tm = data['tab_manager']
    tab = tm.active_tab
    session = session_of(tab) if tab is not None else None
    if not session or _last.get(tm.os_window_id) == session:
        return
    _last[tm.os_window_id] = session
    send({'session': session})
