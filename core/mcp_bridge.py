"""
TEGG Touch - core/mcp_bridge.py
The local channel between `TEGGTouch.exe --mcp` (core/mcp_server.py) and the running app.

A Windows named pipe, current user only, one JSON request / reply per line:
    → {"tool": "add_button", "args": {...}}
    ← {"ok": true, ...}
App side (McpBridge): tools run in the GUI thread. Before changing the active profile the
scene is saved (so nothing typed in the editor is lost); in run mode the active profile is not
touched; afterwards the profile is reloaded from disk so the change is visible at once.
Screenshots render only TEGG Touch's own layer (keys, wheel), never the game or desktop.
"""

from __future__ import annotations

import base64
import getpass
import json
import logging
import time

log = logging.getLogger(__name__)


def pipe_name() -> str:
    user = ''.join(ch for ch in (getpass.getuser() or 'user') if ch.isalnum())[:32] or 'user'
    return f'TEGGTouch-mcp-{user}'


# ── client (the MCP process) ───────────────────────────────────────────────────────────────
def request(tool: str, args: dict, timeout: float = 30.0) -> dict | None:
    """Ask the running app to run a tool. None = TEGG Touch is not running."""
    path = r'\\.\pipe' + '\\' + pipe_name()
    deadline = time.monotonic() + 3.0
    while True:
        try:
            pipe = open(path, 'r+b', buffering=0)
            break
        except FileNotFoundError:
            return None
        except OSError as e:                          # ERROR_PIPE_BUSY: another client is talking
            if getattr(e, 'winerror', None) == 231 and time.monotonic() < deadline:
                time.sleep(0.1)
                continue
            log.info('bridge connect failed: %s', e)
            return None
    try:
        pipe.write((json.dumps({'tool': tool, 'args': args}, ensure_ascii=False) + '\n').encode('utf-8'))
        data = b''
        end = time.monotonic() + timeout
        while not data.endswith(b'\n') and time.monotonic() < end:
            chunk = pipe.read(65536)
            if not chunk:
                break
            data += chunk
        if not data:
            return {'ok': False, 'error': '蛋挞没有回应，请稍后再试。'}
        return json.loads(data.decode('utf-8'))
    finally:
        pipe.close()


# ── server (inside the running app) ────────────────────────────────────────────────────────
def screenshot(window) -> dict:
    """Render TEGG Touch's overlay (keys, wheel) on a dark background, with the screen centre marked."""
    from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, Qt
    from PyQt6.QtGui import QColor, QImage, QPainter, QPen
    size = window.viewport().size()
    image = QImage(size, QImage.Format.Format_ARGB32)
    image.fill(QColor('#1e1e1e'))
    painter = QPainter(image)
    window.render(painter)
    painter.setPen(QPen(QColor(255, 255, 255, 70), 1, Qt.PenStyle.DashLine))
    cx, cy = size.width() / 2, size.height() / 2
    painter.drawLine(QPointF(cx, 0), QPointF(cx, size.height()))
    painter.drawLine(QPointF(0, cy), QPointF(size.width(), cy))
    painter.end()
    if image.width() > 1600:
        image = image.scaledToWidth(1600, Qt.TransformationMode.SmoothTransformation)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, 'PNG')
    return {'ok': True, 'screen': {'w': size.width(), 'h': size.height()}, 'shown': {'w': image.width(), 'h': image.height()},
            'note': '虚线交点是屏幕中心（坐标原点）。只画了蛋挞自己的按键层。', 'image_png': base64.b64encode(bytes(data)).decode()}


def handle_request(window, tool: str, args: dict) -> dict:
    from core import config_manager as cfg
    from core import config_tools as ct
    from core import mcp_tools
    mode = getattr(window, '_current_mode', 'edit')
    active = cfg.get_active_profile_name()
    if tool == 'get_status':
        rect = window.geometry()
        return {'ok': True, 'running': True, 'mode': mode, 'active_profile': active, **mcp_tools.versions(),
                'screen': {'w': rect.width(), 'h': rect.height()},
                'note': '编辑模式下改动立即显示；运行模式（正在玩）时当前方案不能修改。'}
    if tool == 'screenshot_layout':
        return screenshot(window)
    if tool in ('launch_app', 'show_window'):
        from core import mcp_window
        return mcp_window.show(window, already_running=tool == 'launch_app')
    if tool == 'minimize_window':
        from core import mcp_window
        return mcp_window.minimize(window)
    if tool == 'switch_profile':
        name = args.get('name')
        if name not in cfg.list_profiles():
            return {'ok': False, 'error': f'没有这个方案: {name}'}
        if mode == 'run':
            return {'ok': False, 'error': '蛋挞正在运行模式，请让用户先回到编辑模式再切换方案。'}
        window._on_profile_switched(name)
        return {'ok': True, 'active': name}
    if tool == 'undo_last_change':
        latest = ct.recent_changes(1).get('changes') or [{}]
        target = latest[0].get('profile')
    elif mcp_tools.writes(tool):
        target = mcp_tools.target_profile(args)
    else:
        return mcp_tools.run_tool(tool, args)
    if target == active:
        if mode == 'run':
            return {'ok': False, 'error': '蛋挞正在运行模式（用户正在玩），当前方案不能修改。请让用户先回到编辑模式，或者改其他方案。'}
        window._scene.save_config()                     # keep whatever was just edited on screen
    result = mcp_tools.run_tool(tool, args)
    if result.get('ok') and result.get('profile', target) == active:
        window._on_profile_switched(active, save_current=False)
        result.setdefault('note', '已在蛋挞里生效。')
    return result


class McpBridge:
    """Listens on the pipe while the app runs. Create after the main window; keep a reference."""

    def __init__(self, window):
        from PyQt6.QtNetwork import QLocalServer
        self.window = window
        self.server = QLocalServer(window)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._accept)
        self.listening = self.server.listen(pipe_name())
        if not self.listening:
            log.info('MCP bridge not listening: %s', self.server.errorString())

    def _accept(self):
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            buffer = bytearray()

            def ready(sock=socket, buf=buffer):
                buf.extend(bytes(sock.readAll()))
                if b'\n' not in buf:
                    return
                line, _, _rest = bytes(buf).partition(b'\n')
                buf.clear()
                try:
                    message = json.loads(line.decode('utf-8'))
                    reply = handle_request(self.window, message.get('tool', ''), message.get('args') or {})
                except Exception as e:
                    log.exception('MCP bridge request failed')
                    reply = {'ok': False, 'error': f'{type(e).__name__}: {e}'}
                sock.write((json.dumps(reply, ensure_ascii=False) + '\n').encode('utf-8'))
                sock.flush()
                sock.disconnectFromServer()
            socket.readyRead.connect(ready)
            socket.disconnected.connect(socket.deleteLater)

    def close(self):
        self.server.close()
