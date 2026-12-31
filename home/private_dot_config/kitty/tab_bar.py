from kitty.fast_data_types import Screen, get_boss
from kitty.tab_bar import (DrawData,
                           TabBarData,
                           ExtraData,
                           as_rgb,
                           draw_title,
                           )

# The line between the parts of a tab title, in black, then back to the tab's text color.
SEP = "{fmt.fg._000000}│{fmt.fg.tab}"

# Nerd Font half circles: the rounded ends of each tab (a "pill").
LEFT_CAP, RIGHT_CAP = "", ""


def draw_pill(
    draw_data: DrawData, screen: Screen, tab: TabBarData,
    before: int, max_tab_length: int, index: int, is_last: bool,
) -> int:
    # One tab as a pill: a rounded end, " title ", a rounded end, then one cell of the
    # bar color (tab_bar_background) as the gap to the next tab.
    tab_bg, tab_fg = screen.cursor.bg, screen.cursor.fg
    bar_bg = as_rgb(int(draw_data.default_bg))

    def cap(glyph: str) -> None:  # a half circle in the tab color, on the bar color
        screen.cursor.bg, screen.cursor.fg = bar_bg, tab_bg
        screen.draw(glyph)
        screen.cursor.bg, screen.cursor.fg = tab_bg, tab_fg

    if max_tab_length < 4:  # many tabs: no room for a pill
        screen.draw("…")
        return screen.cursor.x
    room = max_tab_length - 5  # title cells: minus two ends, two spaces and the gap
    cap(LEFT_CAP)
    if room < 1:
        screen.draw("…")
    else:
        screen.draw(" ")
        start = screen.cursor.x
        draw_title(draw_data, screen, tab, index, room)
        if screen.cursor.x - start > room:  # too long: cut it and end with "…"
            screen.cursor.x = start + room - 1
            screen.draw("…")
        screen.draw(" ")
    cap(RIGHT_CAP)
    screen.cursor.bg = bar_bg
    screen.draw(" ")
    return screen.cursor.x


# The first pill: how many tabs of this OS window are paired with an OpenCode session
# (robot) and how many are not (terminal). White with black text. The tab holding the
# OpenCode window itself (user variable oc_host) is not counted.
COUNTER_BG, COUNTER_FG = as_rgb(0xFFFFFF), as_rgb(0x000000)


def opencode_open(boss) -> bool:
    # An OpenCode window with the plugin is open (user variable oc_host, set by opencode.py).
    return any(w.user_vars.get("oc_host") for w in boss.window_id_map.values())


def tab_counts(tab_id: int) -> tuple[int | None, int]:
    # Without an open OpenCode window (oc_host), paired is None and every tab counts as
    # a plain one, like the robots on the tabs (opencode_marker).
    boss = get_boss()
    t = boss.tab_for_id(tab_id)
    tm = t.tab_manager_ref() if t is not None else None
    if tm is None:
        return None, 0
    if not opencode_open(boss):
        return None, len(tm.tabs)
    paired = other = 0
    for tab in tm.tabs:
        if any(w.user_vars.get("oc_session") for w in tab):
            paired += 1
        # A dock (OpenCode in the dock layout) is listed in the active tab but is not
        # part of it, so only an OpenCode window inside the tab skips it.
        elif not any(w.user_vars.get("oc_host") and not tab.windows.is_in_os_window_dock(w) for w in tab):
            other += 1
    return paired, other


def draw_counter(draw_data: DrawData, screen: Screen, tab_id: int) -> int:
    # Drawn before the first tab, like a pill, then a one-cell gap. Returns the cells used.
    paired, other = tab_counts(tab_id)
    start = screen.cursor.x
    fg, bg = screen.cursor.fg, screen.cursor.bg
    bar_bg = as_rgb(int(draw_data.default_bg))
    screen.cursor.bg, screen.cursor.fg = bar_bg, COUNTER_BG
    screen.draw(LEFT_CAP)
    screen.cursor.bg, screen.cursor.fg = COUNTER_BG, COUNTER_FG
    # nf-md-robot and nf-dev-terminal (Nerd Font), as escapes so editors keep them
    robots = f" \U000f06a9 {paired} │" if paired is not None else ""
    screen.draw(f"{robots}  {other} ")
    screen.cursor.bg, screen.cursor.fg = bar_bg, COUNTER_BG
    screen.draw(RIGHT_CAP)
    screen.cursor.bg = bar_bg
    screen.draw(" ")
    screen.cursor.fg, screen.cursor.bg = fg, bg  # the first tab's own colors
    return screen.cursor.x - start


# Title template colors for the OpenCode states the plugin sends (oc_state). Idle and
# unknown states keep the tab's text color.
STATE_COLORS = {
    "busy": "{fmt.fg._f1c21b}",  # yellow: replying
    "attention": "{fmt.fg._ee5396}",  # red: a question or permission waits for you
    "done": "{fmt.fg._42be65}",  # green: finished, not seen yet
    "error": "{fmt.bold}{fmt.fg._ee5396}",  # bold red: failed, not seen yet
}


def opencode_marker(tab_id: int) -> str:
    # A robot for a tab paired with an OpenCode session (OpenCode kitty-sessions plugin:
    # one of its windows has the user variable oc_session), after the session's number
    # in OpenCode's session tabs (oc_num) when it has one. Only while an OpenCode
    # window (user variable oc_host, set by the opencode.conf shortcut) is open: the
    # pairing stays after OpenCode closes, so a restarted OpenCode finds its tabs again.
    boss = get_boss()
    if not opencode_open(boss):
        return ""
    t = boss.tab_for_id(tab_id)
    if t is None:
        return ""
    for w in t:
        if w.user_vars.get("oc_session"):
            number = w.user_vars.get("oc_num")
            marker = f"{number} 󰚩" if number else "󰚩"
            # The session's state in OpenCode (oc_state) colors the number and the robot.
            color = STATE_COLORS.get(w.user_vars.get("oc_state", ""), "")
            if color:
                marker = f"{color}{marker}{{fmt.nobold}}{{fmt.fg.tab}}"
            # SEP (same as after the window count) separates the OpenCode marker
            # from the rest of the tab title.
            return f"{marker} {SEP} "
    return ""


def draw_tab(
    draw_data: DrawData, screen: Screen, tab: TabBarData,
    before: int, max_title_length: int, index: int, is_last: bool,
    extra_data: ExtraData,
) -> int:

    layout_icon = "?"
    if tab.layout_name == "splits":
        layout_icon = " "
    elif tab.layout_name == "grid":
        layout_icon = "󰝘 "
    elif tab.layout_name == "vertical":
        layout_icon = " "
    elif tab.layout_name == "horizontal":
        layout_icon = " "
    elif tab.layout_name == "stack":
        layout_icon = " "

    new_draw_data = draw_data._replace(
        title_template=""
        + opencode_marker(tab.tab_id)
        + layout_icon
        + "{num_windows}" + SEP + " "
        "{fmt.fg.yellow}{bell_symbol}{activity_symbol}{fmt.fg.tab}{title} — {fmt.nobold}"
        + "{tab.active_wd}"
    )

    # The counter goes before the first tab. kitty's layout pass draws it too, so the
    # first tab's measured length includes it and the other tabs make room for it.
    if index == 1:
        max_title_length = max(1, max_title_length - draw_counter(draw_data, screen, tab.tab_id))

    return draw_pill(
        new_draw_data, screen, tab,
        before, max_title_length, index, is_last)
