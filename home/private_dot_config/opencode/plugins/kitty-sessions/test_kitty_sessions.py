# Tests for kitty_sessions.py with fake Kitty objects (no Kitty needed).
# Run: python3 -B ~/.config/opencode/plugins/kitty-sessions/test_kitty_sessions.py
import os
import subprocess
import sys
import tempfile
import types

# kitty_sessions.py imports a Kitty module at the top; give it a stand-in.
handler = types.ModuleType('kittens.tui.handler')
handler.result_handler = lambda **_: (lambda f: f)
sys.modules['kittens'] = types.ModuleType('kittens')
sys.modules['kittens.tui'] = types.ModuleType('kittens.tui')
sys.modules['kittens.tui.handler'] = handler
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kitty_sessions as ks  # noqa: E402


class W:
    def __init__(self, id, tab, session=None, exe='zsh', at_prompt=True, pid=None, dock=False):
        self.id = id
        self.user_vars = {'oc_session': session} if session else {}
        self.at_prompt = at_prompt
        self.child = types.SimpleNamespace(foreground_processes=[{'cmdline': [exe]}], root_pid=pid or os.getpid())
        self.logo = None
        self.dock = dock
        self.created_in_session_name = ''
        self.tab = tab
        tab.list.append(self)

    def tabref(self):
        return self.tab

    def set_user_var(self, key, value):
        if value is None:
            self.user_vars.pop(key, None)
        else:
            self.user_vars[key] = value

    def set_logo(self, path, position='', alpha=-1):
        self.logo = (os.path.basename(path), position, alpha) if path else None


class Tab:
    _ids = iter(range(100, 1000))

    def __init__(self):
        self.id = next(Tab._ids)
        self.list = []
        self.active_window = None
        self.windows = types.SimpleNamespace(is_in_os_window_dock=lambda w: w.dock)

    def __iter__(self):
        return iter(self.list)


class Boss:
    def __init__(self, *tabs):
        self.all_tabs = list(tabs)
        self.window_id_map = {w.id: w for t in tabs for w in t}
        self.os_window_map = {}
        self.calls = []

    def close_tab_no_confirm(self, tab):
        self.calls.append(('no_confirm', tab))

    def close_tab(self, tab):
        self.calls.append(('confirm', tab))


class TM:
    def __init__(self, tabs, active):
        self.tabs = tabs
        self.active_tab_idx = active

    @property
    def active_tab(self):
        return self.tabs[self.active_tab_idx]

    def mark_tab_bar_dirty(self):
        pass

    def apply_tab_ordering(self, ids):  # same algorithm as Kitty 0.51
        by_id = {t.id: t for t in self.tabs}
        slots = [i for i, t in enumerate(self.tabs) if t.id in set(ids)]
        for slot, i in zip(slots, ids):
            self.tabs[slot] = by_id[i]

    def set_active_tab_idx(self, idx):
        self.active_tab_idx = idx


def test_has_jobs():
    # This test process stands in for a shell: its real children are checked in /proc.
    me = W(1, Tab())
    assert not ks.has_jobs(me), 'no children: no jobs'
    with tempfile.TemporaryDirectory() as d:
        helper = os.path.join(d, 'oh-my-posh')
        os.symlink('/usr/bin/sleep', helper)
        with subprocess.Popen([helper, '30']) as p:
            try:
                assert not ks.has_jobs(me), 'the prompt helper is not a job'
            finally:
                p.kill()
    with subprocess.Popen(['sleep', '30']) as p:
        try:
            assert ks.has_jobs(me), 'a suspended or background command is a job'
        finally:
            p.kill()
    assert ks.has_jobs(W(2, Tab(), pid=2**22 + 1)), 'unknown process: ask first'


def test_close():
    ks.has_jobs = lambda w: w.id == 7  # window 7 has a suspended job
    me_tab, idle, busy, jobs = Tab(), Tab(), Tab(), Tab()
    me = W(1, me_tab, 'S3')
    W(2, idle, 'S1'), W(3, idle)
    W(4, busy, 'S2'), W(5, busy, exe='terraform', at_prompt=False)
    W(6, jobs, 'S4'), W(7, jobs)
    dock_tab = Tab()
    W(8, dock_tab, 'S5'), W(9, dock_tab, dock=True)
    boss = Boss(me_tab, idle, busy, jobs, dock_tab)
    try:
        assert ks.close(boss, me, 'S1') == {'status': 'ok'} and boss.calls[-1] == ('no_confirm', idle)
        assert ks.close(boss, me, 'S2') == {'status': 'confirm'} and boss.calls[-1] == ('confirm', busy)
        assert ks.close(boss, me, 'S4') == {'status': 'confirm'} and boss.calls[-1] == ('confirm', jobs)
        assert 'error' in ks.close(boss, me, 'S3') and len(boss.calls) == 3
        assert ks.close(boss, me, 'S9') == {'status': 'missing'}
        # Dock layout: the OpenCode dock sits in the active tab, which still closes.
        assert ks.close(boss, dock_tab.list[1], 'S5') == {'status': 'ok'} and boss.calls[-1] == ('no_confirm', dock_tab)
    finally:
        ks.has_jobs = original_has_jobs


def test_on_close():
    sent = []
    original_send, ks.send = ks.send, sent.append
    try:
        boss = Boss()
        # Paired window closes while a split stays: the pairing moves, OpenCode is not told.
        tab = Tab()
        paired, split = W(1, tab, 'S1'), W(2, tab)
        paired.user_vars.update(oc_num='2', oc_state='busy')
        ks.on_close(boss, paired, {})
        assert sent == [] and split.user_vars == {'oc_session': 'S1', 'oc_num': '2', 'oc_state': 'busy'}
        tab.list.remove(paired)  # Kitty removes it after on_close
        # Last window closes: unpaired first, then OpenCode closes the session's tab.
        ks.on_close(boss, split, {})
        assert sent == [{'session': 'S1', 'close': True}] and 'oc_session' not in split.user_vars
        # A split without the pairing closes: nothing happens.
        sent.clear()
        tab2 = Tab()
        W(3, tab2, 'S2')
        ks.on_close(boss, W(4, tab2), {})
        assert sent == []
        # Only a dock is left: counts as the last window.
        tab3 = Tab()
        last = W(5, tab3, 'S3')
        W(6, tab3, dock=True)
        ks.on_close(boss, last, {})
        assert sent == [{'session': 'S3', 'close': True}]
    finally:
        ks.send = original_send


def test_numbers():
    tm = TM([], 0)
    a, x, b, c = Tab(), Tab(), Tab(), Tab()
    W(1, a, 'A'), W(2, x), W(3, b, 'B'), W(4, c, 'C')
    tm.tabs = [a, x, b, c]
    boss = Boss(a, x, b, c)
    boss.os_window_map = {1: tm}
    ks.numbers(boss, {'A': 2, 'B': 1})
    assert tm.tabs == [b, x, a, c] and tm.active_tab is a, 'reordered, active tab kept'
    assert [t.list[0].user_vars.get('oc_num') for t in tm.tabs] == ['1', None, '2', None]
    ks.numbers(boss, {'A': 1})
    assert tm.tabs == [b, x, a, c] and [t.list[0].user_vars.get('oc_num') for t in tm.tabs] == [None, None, '1', None]


def test_states():
    tm = TM([], 0)
    a, x, b = Tab(), Tab(), Tab()
    W(1, a, 'A'), W(2, x), W(3, b, 'B')
    tm.tabs = [a, x, b]
    boss = Boss(a, x, b)
    boss.os_window_map = {1: tm}
    ks.states(boss, {'A': 'busy', 'B': 'idle'})
    assert [t.list[0].user_vars.get('oc_state') for t in tm.tabs] == ['busy', None, 'idle']
    ks.states(boss, {'A': 'attention'})
    assert [t.list[0].user_vars.get('oc_state') for t in tm.tabs] == ['attention', None, None], 'closed tab: no state'


def test_logos():
    with tempfile.TemporaryDirectory() as d:
        paired, plain = Tab(), Tab()
        a, b, c = W(1, paired, 'S1'), W(2, paired), W(3, plain)
        boss = Boss(paired, plain)
        assert ks.logos(boss, d)['missing'] == [1, 2] and a.logo is None
        for i in (1, 2):
            open(os.path.join(d, f'{i}.png'), 'w').close()
        assert ks.logos(boss, d)['missing'] == []
        assert a.logo == ('1.png', 'top-right', 0.3) and b.logo and c.logo is None
        a.user_vars.clear()  # unpaired: both lose the watermark
        ks.logos(boss, d)
        assert a.logo is None and b.logo is None and ks._logos == {}
        a.user_vars['oc_session'] = 'S1'
        ks.logos(boss, d)
        host = W(9, Tab())
        host.user_vars['oc_host'] = '1'
        ks.on_close(boss, host, {})  # OpenCode closes: all watermarks go
        assert a.logo is None and b.logo is None and ks._logos == {}


def test_layout():
    tab, other = Tab(), Tab()
    tab.current_layout = other.current_layout = types.SimpleNamespace(name='splits')
    a, b = W(1, tab, 'S1'), W(2, tab, exe='nvim')
    host = W(3, other)
    host.user_vars['oc_host'] = '1'
    outside = W(4, other)  # a tab outside the Kitty session: never saved
    for w in (a, b, host, outside):
        w.child.current_cwd = '/repo'
    for w in (a, b, host):  # OpenCode in the session (an old file): still not saved
        w.created_in_session_name = 'opencode'
    tm = TM([tab, other], 0)
    tm.os_window_id = 1
    boss = Boss(tab, other)
    boss.os_window_map = {1: tm}
    first = ks.layout(boss)
    assert first['windows'] == 2, 'only the session windows, not OpenCode, are counted'
    assert ks.layout(boss) == first, 'same state, same fingerprint'
    outside.child.current_cwd = '/elsewhere'
    assert ks.layout(boss) == first, 'a window outside the session changes nothing'
    for w in (a, b):
        w.created_in_session_name = ''
    assert ks.layout(boss)['windows'] == 0, 'empty session: the plugin skips the save'
    for w in (a, b):
        w.created_in_session_name = 'opencode'
    b.child.foreground_processes = [{'cmdline': ['zsh']}]  # Neovim exits
    assert ks.layout(boss)['layout'] != first['layout']
    host.child.current_cwd = '/elsewhere'  # OpenCode moves: not part of the session
    tm.tabs = [tab, other]
    second = ks.layout(boss)
    host.child.current_cwd = '/repo'
    assert ks.layout(boss) == second


def test_adopt():
    # Dock layout: OpenCode is a dock in the active tab, next to an unpaired shell.
    tab = Tab()
    me, shell, split = W(1, tab, dock=True), W(2, tab), W(3, tab)
    shell.child.current_cwd = '/repo'
    tm = TM([tab], 0)
    tab.tab_manager_ref = lambda: tm
    boss = Boss(tab)
    assert ks.focus(boss, me, 'S1', True, '/repo') == {'status': 'ok', 'moved': True}
    assert shell.user_vars['oc_session'] == 'S1'
    assert tab.created_in_session_name == shell.created_in_session_name == 'opencode', 'adopted tabs are auto-saved'
    assert split.created_in_session_name == 'opencode', 'every split of an adopted tab is saved'
    assert me.created_in_session_name == '', 'the OpenCode dock stays out of the session'


def test_opencode_shortcut():
    # ~/.config/kitty/opencode.py with a fake boss. Its Kitty imports get stand-ins.
    import importlib.util
    fdt = types.ModuleType('kitty.fast_data_types')
    fdt.glfw_get_monitor_names = lambda: ['DP-2']
    sys.modules.setdefault('kitty', types.ModuleType('kitty'))
    sys.modules['kitty.fast_data_types'] = fdt
    spec = importlib.util.spec_from_file_location('opencode_kitten', os.path.expanduser('~/.config/kitty/opencode.py'))
    oc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(oc)
    told = []
    oc.tell = lambda host, message: told.append(message)

    def window(wid, focused_at=0.0, dock=False, **user_vars):
        tab = types.SimpleNamespace(windows=types.SimpleNamespace(is_in_os_window_dock=lambda w: dock))
        return types.SimpleNamespace(id=wid, user_vars=user_vars, last_focused_at=focused_at, tabref=lambda: tab)

    class ShortcutBoss:
        def __init__(self, *windows, restore_has_opencode=False):
            self.window_id_map = {w.id: w for w in windows or [window(1)]}
            self.calls, self.closed = [], []
            self.active_window = self.window_id_map[next(iter(self.window_id_map))]
            self.restore_has_opencode = restore_has_opencode

        @property
        def all_windows(self):
            return list(self.window_id_map.values())

        def set_active_window(self, w, switch_os_window_if_needed=False):
            self.active_window = w

        def mark_window_for_close(self, w):
            self.closed.append(w)

        def call_remote_control(self, source, args):
            self.calls.append((source, args))
            if args[:2] == ('action', 'goto_session') and self.restore_has_opencode:
                self.window_id_map[2] = window(2, oc_host='1')

    def launched(boss):
        return [a for _, a in boss.calls if a[0] == 'launch']

    with tempfile.NamedTemporaryFile(suffix='.kitty-session') as f:
        oc.SESSION = f.name
        # An old session file restores an OpenCode window: no second one is launched.
        boss = ShortcutBoss(restore_has_opencode=True)
        oc.handle_result([], None, 1, boss)
        assert [a[:2] for _, a in boss.calls] == [('action', 'goto_session')], boss.calls
        assert boss.active_window is boss.window_id_map[2]
        # Not open: restore, then launch outside the session, automatic layout (one monitor).
        boss = ShortcutBoss()
        oc.handle_result(['opencode.py'], None, 1, boss)
        assert '--type=os-window-dock' in launched(boss)[-1] and '--add-to-session=!' in launched(boss)[-1]
        boss = ShortcutBoss()
        oc.handle_result(['opencode.py', 'window'], None, 1, boss)
        assert '--type=os-window' in launched(boss)[-1], 'window forced with one monitor'
        oc.glfw_get_monitor_names = lambda: ['DP-1', 'DP-2']  # bound at import
        boss = ShortcutBoss()
        oc.handle_result(['opencode.py'], None, 1, boss)
        assert '--type=os-window' in launched(boss)[-1], 'two monitors: own OS window'
        boss = ShortcutBoss()
        oc.handle_result(['opencode.py', 'dock'], None, 1, boss)
        assert '--type=os-window-dock' in launched(boss)[-1], 'dock forced with two monitors'
        oc.glfw_get_monitor_names = lambda: ['DP-2']

    # Open as a dock, focus elsewhere: >a only focuses it.
    shell, old, host = window(1, 5.0), window(3, 1.0), window(9, 9.0, dock=True, oc_host='1', oc_busy='0')
    boss = ShortcutBoss(shell, old, host)
    oc.handle_result(['opencode.py'], None, 1, boss)
    assert boss.active_window is host and boss.calls == [] and boss.closed == []
    # >a again, now in OpenCode: switch to the OS window, started from the last used window.
    oc.handle_result(['opencode.py'], None, 9, boss)
    assert boss.closed == [host], 'the old OpenCode closes'
    source, args = boss.calls[-1]
    assert source is shell and '--type=os-window' in args, (source, args)
    # >d while already docked: only focus.
    boss = ShortcutBoss(shell, host)
    oc.handle_result(['opencode.py', 'dock'], None, 1, boss)
    assert boss.calls == [] and boss.active_window is host
    # Busy: no switch, a toast instead.
    host.user_vars['oc_busy'] = '1'
    boss = ShortcutBoss(shell, host)
    oc.handle_result(['opencode.py', 'window'], None, 1, boss)
    assert boss.calls == [] and boss.closed == [] and told[-1].startswith('OpenCode is busy')
    # OpenCode alone in Kitty: nothing to start the new one from.
    host.user_vars['oc_busy'] = '0'
    boss = ShortcutBoss(host)
    oc.handle_result(['opencode.py', 'window'], None, 9, boss)
    assert boss.closed == [] and told[-1].startswith('No other Kitty window')


original_has_jobs = ks.has_jobs

if __name__ == '__main__':
    for name, test in list(globals().items()):
        if name.startswith('test_'):
            test()
            print(f'ok {name}')
