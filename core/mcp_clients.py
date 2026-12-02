"""
TEGG Touch - core/mcp_clients.py
Connecting TEGG Touch's MCP server (core/mcp_server.py) to the AI apps a user already has.

One-click for apps whose MCP config file is in a fixed place; everything else gets the common
`mcpServers` snippet to paste. Before writing another app's config we copy it next to itself
(<file>.teggtouch-backup-<time>), refuse to touch a file that is not valid JSON, and only add or
remove our own "teggtouch" entry.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time

NAME = 'teggtouch'


def launch() -> tuple[str, list[str]]:
    """Command + args that start the MCP server. Packaged: TEGGTouch-mcp.exe next to TEGGTouch.exe
    (no administrator rights — TEGGTouch.exe asks for them, which an AI app cannot satisfy).
    From source: this Python + main.py --mcp."""
    if getattr(sys, 'frozen', False):
        folder = os.path.dirname(sys.executable)
        helper = os.path.join(folder, 'TEGGTouch-mcp.exe')
        return (helper, []) if os.path.isfile(helper) else (sys.executable, ['--mcp'])
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # pythonw: no console window when an AI app starts it, and the same command whether TEGG Touch
    # itself runs under python.exe or pythonw.exe (stdio works with both)
    python = sys.executable
    windowed = os.path.join(os.path.dirname(python), 'pythonw.exe')
    if os.path.isfile(windowed):
        python = windowed
    return python, [os.path.join(root, 'main.py'), '--mcp']


def server_entry() -> dict:
    command, args = launch()
    return {'command': command, 'args': args}


def snippet() -> str:
    """The common format (Claude Desktop, Cursor, Windsurf, Cline, Cherry Studio …)."""
    return json.dumps({'mcpServers': {NAME: server_entry()}}, ensure_ascii=False, indent=2)


def command_line() -> str:
    command, args = launch()
    return ' '.join(f'"{p}"' if ' ' in p else p for p in [command, *args])


def _appdata():
    return os.environ.get('APPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Roaming')


# id → (display name, config file, folder that shows the app is installed, top-level key, entry style)
CLIENTS = {
    'claude': ('Claude 桌面版', lambda: os.path.join(_appdata(), 'Claude', 'claude_desktop_config.json'),
               lambda: os.path.join(_appdata(), 'Claude'), 'mcpServers', 'plain'),
    'cursor': ('Cursor', lambda: os.path.join(os.path.expanduser('~'), '.cursor', 'mcp.json'),
               lambda: os.path.join(os.path.expanduser('~'), '.cursor'), 'mcpServers', 'plain'),
    'windsurf': ('Windsurf', lambda: os.path.join(os.path.expanduser('~'), '.codeium', 'windsurf', 'mcp_config.json'),
                 lambda: os.path.join(os.path.expanduser('~'), '.codeium', 'windsurf'), 'mcpServers', 'plain'),
    'workbuddy': ('腾讯 WorkBuddy', lambda: os.path.join(os.path.expanduser('~'), '.workbuddy', 'mcp.json'),
                  lambda: os.path.join(os.path.expanduser('~'), '.workbuddy'), 'mcpServers', 'plain'),
    'vscode': ('VS Code', lambda: os.path.join(_appdata(), 'Code', 'User', 'mcp.json'),
               lambda: os.path.join(_appdata(), 'Code', 'User'), 'servers', 'typed'),
}


def _entry(style: str) -> dict:
    entry = server_entry()
    return {'type': 'stdio', **entry} if style == 'typed' else entry


def _read(path: str) -> dict:
    if not os.path.isfile(path):
        return {}
    with open(path, encoding='utf-8-sig') as f:
        text = f.read().strip()
    data = json.loads(text) if text else {}
    if not isinstance(data, dict):
        raise ValueError('not a JSON object')
    return data


def status(client: str) -> dict:
    """{'id', 'name', 'installed', 'state': 'connected' | 'outdated' | 'missing' | 'broken', 'path'}"""
    name, path_fn, folder_fn, key, style = CLIENTS[client]
    path = path_fn()
    info = {'id': client, 'name': name, 'path': path, 'installed': os.path.isdir(folder_fn())}
    try:
        current = (_read(path).get(key) or {}).get(NAME)
    except (OSError, ValueError):
        return {**info, 'state': 'broken'}
    if not current:
        return {**info, 'state': 'missing'}
    wanted = _entry(style)
    same = current.get('command') == wanted['command'] and current.get('args') == wanted['args']
    return {**info, 'state': 'connected' if same else 'outdated'}


def _write(path: str, data: dict):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.isfile(path):
        shutil.copy2(path, f'{path}.teggtouch-backup-{time.strftime("%Y%m%d-%H%M%S")}')
    tmp = path + '.teggtouch-tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def connect(client: str) -> dict:
    name, path_fn, _folder, key, style = CLIENTS[client]
    path = path_fn()
    data = _read(path)                                   # raises if the file is not valid JSON
    servers = data.get(key)
    if not isinstance(servers, dict):
        servers = {}
    servers[NAME] = _entry(style)
    data[key] = servers
    _write(path, data)
    return status(client)


def disconnect(client: str) -> dict:
    name, path_fn, _folder, key, _style = CLIENTS[client]
    path = path_fn()
    data = _read(path)
    servers = data.get(key)
    if isinstance(servers, dict) and NAME in servers:
        del servers[NAME]
        _write(path, data)
    return status(client)


# What to tell the user after a one-click connect (some apps need one more step).
AFTER_CONNECT = {
    'workbuddy': ('已写入。打开 WorkBuddy →「插件」→「MCP 服务器」，找到 teggtouch 点「信任」后生效。',
                  'Written. In WorkBuddy open Plugins → MCP servers and click Trust on teggtouch.'),
}


def dsh_snippet() -> str:
    """DeepSeek Harness (dsh): one @deepseek-ai/dsh-mcp-client instance in cordis.patch.yml."""
    command, args = launch()

    def quote(text):
        return "'" + text.replace("'", "''") + "'"
    lines = [
        '- insert:',
        '    - id: mcp-teggtouch',
        "      name: '@deepseek-ai/dsh-mcp-client'",
        '      config:',
        '        serverName: teggtouch',
        '        transport: stdio',
        f'        command: {quote(command)}',
        f'        args: [{", ".join(quote(a) for a in args)}]',
        '        toolCallTimeoutMs: 60000',
    ]
    return '\n'.join(lines) + '\n'
