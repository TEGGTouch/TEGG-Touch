"""
TEGG Touch - mcp_main.py
Entry point of TEGGTouch-mcp.exe: the MCP server for the user's own AI app (core/mcp_server.py).

A separate small console exe because TEGGTouch.exe asks for administrator rights (uac_admin):
an AI app starting it normally would be refused or get a UAC prompt on every launch. This one runs
with normal rights, talks to the running TEGG Touch over the local pipe, or edits profiles directly.
"""

import os
import sys

if getattr(sys, 'frozen', False):
    os.chdir(os.path.dirname(sys.executable))
else:
    os.chdir(os.path.dirname(os.path.abspath(__file__)))

MESSAGE = '''
  这是蛋挞（TEGG Touch）给 AI 软件用的 MCP 服务，不需要双击打开。
  This is TEGG Touch's MCP server for AI apps. You don't need to open it yourself.

  · 使用蛋挞：打开同一个文件夹里的 TEGGTouch.exe。
    To use TEGG Touch, open TEGGTouch.exe in this folder.
  · 接入 AI：在蛋挞「设置 → AI 接入」里操作，AI 软件会自动启动这个服务。
    To connect an AI app, use Settings → AI connection in TEGG Touch; the AI app starts this server itself.

  按回车键打开蛋挞，或直接关闭这个窗口。
  Press Enter to open TEGG Touch, or just close this window.
'''


def double_clicked() -> bool:
    """A person opened the packaged helper (stdin is a console). AI apps always connect through pipes."""
    try:
        return getattr(sys, 'frozen', False) and sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError, OSError):
        return False


def explain_and_offer_app() -> int:
    print(MESSAGE)
    try:
        input()
    except (EOFError, KeyboardInterrupt):
        return 0
    app = os.path.join(os.path.dirname(sys.executable), 'TEGGTouch.exe')
    if os.path.isfile(app):
        os.startfile(app)      # Windows asks for administrator rights as usual; the user decides
    return 0


if __name__ == '__main__':
    if double_clicked():
        sys.exit(explain_and_offer_app())
    from core.mcp_server import main  # noqa: E402
    sys.exit(main())
