"""
TEGG Touch - core/mcp_window.py
Window tools for the user's AI agent: start TEGG Touch, bring it to the front, minimize it.

- launch_app runs in the MCP process (TEGG Touch is not running yet). Packaged, TEGGTouch.exe
  asks for administrator rights, so Windows shows its UAC prompt and the user decides; we never
  try to get around it. Then we wait for the app's pipe (core/mcp_bridge.py) to answer.
- show / minimize run inside the app (core/mcp_bridge.handle_request). "Front" means on top of
  every other window, without taking keyboard focus: the overlay is built never to steal focus
  from the game (WA_ShowWithoutActivating), so we raise it in the z-order only.
TEGG Touch has no single-instance guard, so launch_app only starts it when the pipe is silent.
"""

from __future__ import annotations

import logging
import os
import sys
import time

log = logging.getLogger(__name__)

UAC_NOTE = '安装版启动时 Windows 会弹出「是否允许此应用对你的设备进行更改」，需要用户点「是」。'


def app_command() -> tuple[str, str, str]:
    """(program, parameters, working folder) that start TEGG Touch itself."""
    if getattr(sys, 'frozen', False):
        folder = os.path.dirname(sys.executable)          # TEGGTouch-mcp.exe sits next to TEGGTouch.exe
        return os.path.join(folder, 'TEGGTouch.exe'), '', folder
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    python = sys.executable
    windowed = os.path.join(os.path.dirname(python), 'pythonw.exe')
    if os.path.isfile(windowed):
        python = windowed
    return python, f'"{os.path.join(root, "main.py")}"', root


def _shell_open(program: str, params: str, folder: str) -> int:
    """ShellExecute 'open': honours the exe's manifest, so an elevated app gets its UAC prompt."""
    import ctypes
    from ctypes import wintypes
    shell = ctypes.windll.shell32.ShellExecuteW
    shell.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
    shell.restype = ctypes.c_void_p
    return int(shell(None, 'open', program, params or None, folder, 1) or 0)


def launch(args: dict | None = None, wait: float = 30.0) -> dict:
    """Start TEGG Touch (MCP process side; only reached when the app did not answer the pipe)."""
    from core import mcp_bridge
    program, params, folder = app_command()
    if not os.path.isfile(program):
        return {'ok': False, 'error': f'找不到蛋挞程序: {program}'}
    code = _shell_open(program, params, folder)
    if code <= 32:
        if code == 5:
            return {'ok': False, 'error': '用户没有允许启动（Windows 的管理员权限提示被拒绝或关掉了）。'}
        return {'ok': False, 'error': f'启动蛋挞失败（错误 {code}）。'}
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(0.5)
        status = mcp_bridge.request('get_status', {}, timeout=5.0)
        if status and status.get('running'):
            return {'ok': True, 'started': True, 'mode': status.get('mode'), 'active_profile': status.get('active_profile'),
                    'note': '蛋挞已打开。'}
    return {'ok': True, 'started': False,
            'note': '已发出启动请求，但蛋挞还没准备好：可能在等用户点 Windows 的权限提示，或者还在加载。'
                    '稍后用 get_status 确认。'}


# ── inside the running app ─────────────────────────────────────────────────────────────────
def _raise_topmost(widget):
    """Above every window, without activating (keeps the game focused)."""
    widget.raise_()
    if sys.platform != 'win32':
        return
    try:
        import ctypes
        from ctypes import wintypes
        pos = ctypes.windll.user32.SetWindowPos
        pos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        HWND_TOPMOST, SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = -1, 0x0001, 0x0002, 0x0010
        pos(int(widget.winId()), HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
    except Exception as e:
        log.info('raise topmost failed: %s', e)


def show(window, already_running: bool = False) -> dict:
    from PyQt6.QtCore import Qt
    was_minimized = window.isMinimized()
    if was_minimized:
        # changeEvent brings back the current mode's toolbars
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
    window.show()
    _raise_topmost(window)
    for name in ('_edit_toolbar', '_run_toolbar', '_collapsed_bubble'):
        widget = getattr(window, name, None)
        if widget is not None and widget.isVisible():
            _raise_topmost(widget)
    result = {'ok': True, 'restored': was_minimized, 'mode': getattr(window, '_current_mode', 'edit'),
              'note': '蛋挞已在最上层（不会抢走游戏的键盘焦点）。'}
    if already_running:
        result.update(started=False, note='蛋挞已经在运行，已把它放到最上层。')
    return result


def minimize(window) -> dict:
    if window.isMinimized():
        return {'ok': True, 'note': '蛋挞已经是最小化的。'}
    window.minimize_to_taskbar()
    return {'ok': True, 'note': '蛋挞已最小化到任务栏；用 show_window 或点任务栏图标恢复。'}
