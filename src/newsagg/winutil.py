"""MODULE_CONTRACT: winutil.py
PURPOSE: Windows start-up helpers - window icon, message box, focusing the running copy; ctypes calls.
LINKS: cli._run_ui, ui.app.run_app
RATIONALE: the shortcut starts the program through pythonw (no console), so start-up messages are shown
    as Windows dialogs and icons through ctypes.
KEYWORDS: pythonw, no console, single instance, port_busy, MessageBoxW, WM_SETICON, ctypes, non-Windows
"""

from __future__ import annotations

import socket
import sys
import threading
import time
from pathlib import Path

from newsagg.logging_setup import log_event

ICON_PATH = Path(__file__).parent / "ui" / "assets" / "newsagg.ico"

_WM_SETICON = 0x0080
_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x0010
_SW_RESTORE = 9
_MB_ICONWARNING = 0x30


def port_busy(host: str, port: int) -> bool:
    """PURPOSE: True if a TCP connect to host:port succeeds, i.e. the program is probably already open.
    INVARIANTS: a connect attempt with a 0.5 s timeout; any other program on this port counts as busy too.
    RATIONALE: the single-copy check is a port probe, not a named mutex; the UI port marks the running copy.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def message_box(title: str, text: str) -> None:
    """PURPOSE: show a message box - the shortcut has no console to print to.
    INVARIANTS: on Windows it is a modal MessageBoxW with a warning icon; on other systems it prints the text.
    """
    if sys.platform != "win32":
        print(f"{title}: {text}")
        return
    import ctypes

    ctypes.windll.user32.MessageBoxW(None, text, title, _MB_ICONWARNING)


def _find_window(title: str) -> int:
    import ctypes

    return int(ctypes.windll.user32.FindWindowW(None, title) or 0)


def focus_window(title: str) -> bool:
    """PURPOSE: bring the window with this exact title to the front; False if there is no such window.
    INVARIANTS: matches by title only (FindWindowW); a minimized window is restored; returns True after the
        calls even if Windows refused SetForegroundWindow; returns False on non-Windows.
    """
    if sys.platform != "win32":
        return False
    import ctypes

    hwnd = _find_window(title)
    if not hwnd:
        return False
    user32 = ctypes.windll.user32
    user32.ShowWindow(hwnd, _SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    return True


def set_window_icon(title: str, icon: Path = ICON_PATH, *, wait_sec: float = 60) -> None:
    """PURPOSE: set the program icon on its window and on its taskbar button.
    INVARIANTS: returns at once; does nothing on non-Windows or when the icon file is missing; a daemon thread
        polls every 0.3 s for up to wait_sec for a window with this title, then sends WM_SETICON with a 16 px
        small and a 32 px big icon; if no window appears, only a DEBUG event `window_icon_not_set` is written.
    RATIONALE: the window is created by pywebview in a child process, so it would carry the Python icon;
        NiceGUI has no way to set it on Windows, so a background thread sends the message instead.
    LINKS: ui.app.run_app
    """
    if sys.platform != "win32" or not icon.exists():
        return

    def worker() -> None:
        import ctypes

        user32 = ctypes.windll.user32
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        # START_BLOCK: wait_for_window
        deadline = time.monotonic() + wait_sec
        while time.monotonic() < deadline:
            hwnd = _find_window(title)
            if hwnd:
                for kind, size in ((0, 16), (1, 32)):  # ICON_SMALL, ICON_BIG
                    handle = user32.LoadImageW(None, str(icon), _IMAGE_ICON, size, size, _LR_LOADFROMFILE)
                    if handle:
                        user32.SendMessageW(hwnd, _WM_SETICON, kind, handle)
                return
            time.sleep(0.3)
        log_event(
            "window_icon_not_set",
            fn="set_window_icon",
            block="wait_for_window",
            level="DEBUG",
            expect="window with the program title appears within wait_sec",
            wait_sec=wait_sec,
        )
        # END_BLOCK: wait_for_window

    threading.Thread(target=worker, name="window-icon", daemon=True).start()
