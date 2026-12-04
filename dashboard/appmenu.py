"""The desktop window's menu bar: File, View and Help (with About).

SPEC lists the entries; `build(window)` turns it into a pywebview menu whose actions drive the page (the same buttons and tabs a click would use), open a
link or a folder, or close the window. Nothing here changes a project or starts the relay."""
import os, pathlib, subprocess, sys, threading, webbrowser

import about

SPEC = [
    ("File", [("Open another project…", "open-project"), ("Switch project…", "switch"), ("Open data folder", "data"), None, ("Quit Agent Relay", "quit")]),
    ("View", [("Overview", "tab:overview"), ("Plan", "tab:plan"), ("Tasks", "tab:tasks"), ("AIs & settings", "tab:setup"), None,
              ("Reload", "reload"), ("Full screen", "fullscreen")]),
    ("Help", [("Agent Relay on GitHub", "github"), ("Release notes", "releases"), None, ("About Agent Relay", "about")]),
]
TABS = {"overview", "plan", "tasks", "setup"}


def page_script(key):
    """The JavaScript a menu entry runs in the page, or None for an entry the window handles itself."""
    if key == "switch": return "document.getElementById('btnnew').click()"
    if key == "open-project": return "document.getElementById('btnopenproject').click()"
    if key == "about": return "showAbout()"
    if key == "reload": return "location.reload()"
    if key.startswith("tab:") and key[4:] in TABS: return "document.querySelector('.tab[data-tab=\"%s\"]').click()" % key[4:]
    return None


def open_folder(path):
    path = pathlib.Path(path)
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "nt": os.startfile(str(path))                                   # noqa: S606 - the folder is the app's own data folder
    else: subprocess.Popen(["xdg-open", str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def handlers(window, appdata):
    """Entry key -> what to do. Each runs on its own thread (pywebview calls menu actions that way), so a slow one never freezes the window."""
    do = {"data": lambda: open_folder(appdata), "quit": window.destroy, "fullscreen": window.toggle_fullscreen,
          "github": lambda: webbrowser.open(about.REPO_URL), "releases": lambda: webbrowser.open(about.RELEASES_URL)}
    for key in ("open-project", "switch", "about", "reload") + tuple("tab:" + t for t in TABS):
        do[key] = (lambda k: lambda: window.evaluate_js(page_script(k)))(key)
    return do


def build(window, appdata):
    """The pywebview menu, or [] when this pywebview has no menu support (the window then simply has no menu bar)."""
    try:
        from webview.menu import Menu, MenuAction, MenuSeparator
    except ImportError:
        return []
    do = handlers(window, appdata)
    def action(label, key):
        def run():
            try: do[key]()
            except Exception: pass                                               # a menu entry that cannot run must never take the window down
        return MenuAction(label, lambda: threading.Thread(target=run, daemon=True).start())
    return [Menu(title, [MenuSeparator() if entry is None else action(*entry) for entry in entries]) for title, entries in SPEC]
