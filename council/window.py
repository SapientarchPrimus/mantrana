import asyncio
import ctypes
import http.client
import json
import logging
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from council.config import data_dir, load_settings
from council.engine import Engine
from council.ledger import Ledger
from council.server import PORT, SHOW_HEADER, Running, port_is_free
from council.store import Store

ICON = Path(__file__).parent / "council.ico"
APP_ID = "Mantrana.Desktop"
log = logging.getLogger("council")


def hide_helper_windows() -> None:
    if sys.platform != "win32" or getattr(subprocess.Popen, "_council", False):
        return
    original = subprocess.Popen.__init__

    def quiet(self, *args, **kwargs):
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
        original(self, *args, **kwargs)

    subprocess.Popen.__init__ = quiet
    subprocess.Popen._council = True


PAGE = {"light": "#F0F0F3", "dark": "#0F0F11"}


def windows_theme() -> str:
    if sys.platform != "win32":
        return "light"
    import winreg

    try:
        path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return "light" if winreg.QueryValueEx(key, "AppsUseLightTheme")[0] else "dark"
    except OSError:
        return "light"


def shown_theme(theme: str) -> str:
    return windows_theme() if theme == "system" else theme


def paint_title_bar(window, theme: str) -> None:
    if sys.platform != "win32" or window.native is None:
        return
    try:
        shown = shown_theme(theme)
        handle = ctypes.c_void_p(window.native.Handle.ToInt64())
        red, green, blue = (int(PAGE[shown][i:i + 2], 16) for i in (1, 3, 5))
        for attribute, value in ((20, int(shown == "dark")), (35, blue << 16 | green << 8 | red)):
            number = ctypes.c_int(value)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, attribute, ctypes.byref(number), 4)
    except Exception:
        log.exception("Couldn't colour the title bar")


def allow_right_click(window) -> None:
    if sys.platform != "win32" or window.native is None:
        return
    try:
        from System import Action

        view = window.native.browser.webview

        def allow():
            view.CoreWebView2.Settings.AreDefaultContextMenusEnabled = True

        view.Invoke(Action(allow))
    except Exception:
        log.exception("Couldn't turn on the right-click menu")


def tell(message: str) -> None:
    log.error(message)
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, message, "Mantrana", 0x30)
    else:
        print(message)


def show_running_copy() -> str:
    if sys.platform == "win32":
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
    request = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/show", method="POST", headers={SHOW_HEADER: "1"}
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=5) as response:
            return "shown" if json.load(response).get("ok") is True else "other"
    except urllib.error.HTTPError as exc:
        return "closing" if exc.code == 503 else "other"
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        return "closing" if port_is_free(PORT) else "other"


def port_is_ours() -> bool | None:
    for _ in range(40):
        if port_is_free(PORT):
            return True
        found = show_running_copy()
        if found != "closing":
            return None if found == "shown" else False
        time.sleep(0.25)
    return False


def bring_forward(window) -> None:
    if window.events.closed.is_set():
        raise RuntimeError("The window is closed")
    if sys.platform == "win32" and window.native is not None:
        handle = ctypes.c_void_p(window.native.Handle.ToInt64())
        if ctypes.windll.user32.IsIconic(handle):
            ctypes.windll.user32.ShowWindow(handle, 9)
    window.show()


def open_window() -> int:
    try:
        ours = port_is_ours()
        if ours is None:
            return 0
        if not ours:
            tell(f"Another program is using port {PORT}, which Mantrana needs. Close it and open Mantrana again.")
            return 1
        data_dir().mkdir(parents=True, exist_ok=True)
        logging.basicConfig(
            filename=data_dir() / "council.log", filemode="w", level=logging.WARNING,
            format="%(asctime)s %(name)s %(message)s", encoding="utf-8",
        )
        import webview

        hide_helper_windows()
        if sys.platform == "win32":
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        engine = Engine(Store(data_dir() / "council.db"), Ledger(data_dir() / "usage.db"), load_settings())
        running = Running(engine)
        thread = threading.Thread(target=lambda: asyncio.run(running.serve()), daemon=True)
        thread.start()
        if not running.ready.wait(20) or running.failed:
            if show_running_copy() == "shown":
                return 0
            tell("Mantrana couldn't start. Details are in council.log in your .council folder.")
            return 1
        window = webview.create_window(
            "Mantrana", running.address, width=1240, height=840, min_size=(420, 560),
            text_select=True, zoomable=True, background_color=PAGE[shown_theme(engine.settings.theme)],
        )

        window.events.closed += running.stop
        window.events.loaded += lambda: allow_right_click(window)
        window.events.loaded += lambda: paint_title_bar(window, engine.settings.theme)
        running.on_show = lambda: bring_forward(window)
        running.on_theme = lambda theme: paint_title_bar(window, theme)
        webview.start(lambda: paint_title_bar(window, engine.settings.theme), icon=str(ICON), private_mode=True)
        running.stop()
        thread.join(10)
        return 0
    except Exception as exc:
        log.exception("Mantrana stopped")
        tell(f"Mantrana couldn't open its window: {exc}\n\nDetails are in council.log in your .council folder.")
        return 1


def make_shortcuts() -> int:
    if sys.platform != "win32":
        print("Shortcuts are only made on Windows.")
        return 1
    program = Path(sys.executable).with_name("pythonw.exe")
    script = f"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$shell = New-Object -ComObject WScript.Shell
foreach ($place in 'Desktop', 'Programs') {{
  $link = $shell.CreateShortcut((Join-Path $shell.SpecialFolders.Item($place) 'Mantrana.lnk'))
  $link.TargetPath = {quoted(program)}
  $link.Arguments = '-m council'
  $link.WorkingDirectory = {quoted(Path(__file__).parents[1])}
  $link.IconLocation = {quoted(ICON)}
  $link.Description = 'Claude, Gemini and local models in one place'
  $link.Save()
  $old = Join-Path $shell.SpecialFolders.Item($place) 'Council.lnk'
  if ((Test-Path $old) -and ($shell.CreateShortcut($old).TargetPath -eq {quoted(program)})) {{ Remove-Item $old }}
}}
"""
    done = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, text=True, errors="replace",
    )
    if done.returncode:
        print(f"Couldn't make the shortcuts: {done.stderr.strip()}")
        return 1
    print("Added Mantrana to your desktop and Start menu.")
    return 0


def quoted(path: Path) -> str:
    return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", str(path)) + "'"
