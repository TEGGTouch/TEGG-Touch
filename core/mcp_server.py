"""
TEGG Touch - core/mcp_server.py
`TEGGTouch.exe --mcp` (or `python main.py --mcp`): a local MCP server on stdio, for the user's own
AI agent (Claude Desktop, Cursor, Windsurf, Cline, Cherry Studio, VS Code …) to set TEGG Touch up.

- Standard MCP over stdio: JSON-RPC 2.0, one message per line. No network, no window.
- If TEGG Touch is running, every tool call is handed to it over a local named pipe
  (core/mcp_bridge.py): changes show up at once and screenshots are possible. Otherwise the tools
  edit the profile files directly (core/mcp_tools.run_tool); TEGG Touch picks them up next start.
- stdout carries protocol messages only; logging goes to logs/mcp.log.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading

log = logging.getLogger('teggtouch.mcp')

PROTOCOL = '2025-06-18'
INSTRUCTIONS = (
    '蛋挞 (TEGG Touch) 是一款无障碍输入软件：屏幕上的虚拟按键、中心轮盘、语音指令、键盘 / 手柄 / 摄像头辅助输入，'
    '帮行动不便的玩家用鼠标、语音、摄像头等方式玩游戏。这些工具只修改蛋挞的设置，不会替用户按键。\n'
    '建议流程：get_status → describe_profile → （需要时 action_syntax、screenshot_layout）→ 修改 → 告诉用户改了什么。\n'
    '为某个游戏做配置时，先 create_profile 新建方案再改，不要直接改用户已有的方案；每次修改都可以 undo_last_change 撤销。\n'
    '蛋挞在运行模式（正在玩）时，当前方案不能修改，请用户先回到编辑模式。'
)


# ── stdio that works in a windowed (no console) exe too ────────────────────────────────────
def _std_streams():
    """Binary stdin / stdout. A windowed PyInstaller exe has sys.stdin/stdout = None even when the
    parent gave it pipes, so fall back to the raw Windows handles."""
    stdin = getattr(sys.stdin, 'buffer', None)
    stdout = getattr(sys.stdout, 'buffer', None)
    if stdin is not None and stdout is not None:
        return stdin, stdout
    import ctypes
    import msvcrt
    kernel32 = ctypes.windll.kernel32
    kernel32.GetStdHandle.restype = ctypes.c_void_p

    def stream(which, mode):
        handle = kernel32.GetStdHandle(which)
        if not handle or handle == ctypes.c_void_p(-1).value:
            raise OSError('no standard handle')
        return os.fdopen(msvcrt.open_osfhandle(handle, os.O_BINARY | (os.O_RDONLY if mode == 'rb' else os.O_WRONLY)), mode, buffering=0)
    return stream(-10, 'rb'), stream(-11, 'wb')


class _Out:
    def __init__(self, stream):
        self._stream = stream
        self._lock = threading.Lock()

    def send(self, message: dict):
        data = (json.dumps({'jsonrpc': '2.0', **message}, ensure_ascii=False) + '\n').encode('utf-8')
        with self._lock:
            self._stream.write(data)
            self._stream.flush()


# ── calling a tool: in the running app if there is one, else here ─────────────────────────
def _call(name: str, args: dict) -> dict:
    from core import mcp_bridge, mcp_tools
    reply = mcp_bridge.request(name, args)
    if reply is not None:
        return reply
    if name == 'get_status':
        from core import config_manager as cfg
        return {'ok': True, 'running': False, **mcp_tools.versions(), 'active_profile': cfg.get_active_profile_name(),
                'note': '蛋挞现在没有运行。可以照常修改方案文件，下次打开蛋挞时生效；截图需要先打开蛋挞。'}
    if mcp_tools.needs_app(name):
        return {'ok': False, 'error': '这个功能需要蛋挞正在运行：先用 launch_app 打开蛋挞（或请用户自己打开）。'}
    return mcp_tools.run_tool(name, args)


def _content(result: dict) -> dict:
    """MCP tool result: a screenshot becomes an image block, everything else JSON text."""
    if result.get('image_png'):
        image = result.pop('image_png')
        return {'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False)},
                            {'type': 'image', 'data': image, 'mimeType': 'image/png'}]}
    text = result['text'] if set(result) <= {'ok', 'text'} and 'text' in result else json.dumps(result, ensure_ascii=False, indent=1)
    out = {'content': [{'type': 'text', 'text': text}]}
    if result.get('ok') is False:
        out['isError'] = True
    return out


def handle(message: dict, out: _Out):
    msg_id, method, params = message.get('id'), message.get('method'), message.get('params') or {}
    if msg_id is None:
        return                                          # notifications
    try:
        if method == 'initialize':
            from core.constants import APP_VERSION
            return out.send({'id': msg_id, 'result': {
                'protocolVersion': params.get('protocolVersion') or PROTOCOL,
                'capabilities': {'tools': {}},
                'serverInfo': {'name': 'teggtouch', 'title': '蛋挞 TEGG Touch', 'version': APP_VERSION},
                'instructions': INSTRUCTIONS}})
        if method == 'ping':
            return out.send({'id': msg_id, 'result': {}})
        if method == 'tools/list':
            from core.mcp_tools import tool_list
            return out.send({'id': msg_id, 'result': {'tools': tool_list()}})
        if method == 'tools/call':
            from core.mcp_tools import TOOLS
            name = params.get('name')
            if name not in TOOLS:
                return out.send({'id': msg_id, 'error': {'code': -32602, 'message': f'Unknown tool: {name}'}})
            from core.mcp_tools import check_args
            arguments = params.get('arguments') or {}
            try:
                problem = check_args(name, arguments)
                result = {'ok': False, 'error': problem} if problem else _call(name, arguments)
            except Exception as e:                       # a tool must never kill the server
                log.exception('tool %s failed', name)
                result = {'ok': False, 'error': f'{type(e).__name__}: {e}'}
            return out.send({'id': msg_id, 'result': _content(result)})
        out.send({'id': msg_id, 'error': {'code': -32601, 'message': f'Method not found: {method}'}})
    except Exception as e:
        log.exception('request failed')
        out.send({'id': msg_id, 'error': {'code': -32603, 'message': str(e)}})


def serve() -> int:
    stdin, stdout = _std_streams()
    out = _Out(stdout)
    log.info('MCP server started (pid %s)', os.getpid())
    for raw in iter(stdin.readline, b''):
        line = raw.strip()
        if not line:
            continue
        try:
            message = json.loads(line.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            out.send({'id': None, 'error': {'code': -32700, 'message': 'Parse error'}})
            continue
        handle(message, out)                             # sequential: tool calls change files
    log.info('MCP server stopped')
    return 0


def main() -> int:
    from core.log_setup import _app_dir
    folder = os.path.join(_app_dir(), 'logs')
    os.makedirs(folder, exist_ok=True)
    logging.basicConfig(filename=os.path.join(folder, 'mcp.log'), level=logging.INFO, encoding='utf-8',
                        format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    try:
        return serve()
    except Exception:
        log.exception('MCP server crashed')
        return 1
