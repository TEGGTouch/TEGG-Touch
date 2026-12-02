"""
TEGG Touch - core/mcp_setup.py
「复制安装提示词」: instead of us writing every AI app's config, give any agent that can read files
or run commands one sentence pointing at settings/AI_SETUP.md. That file (written with this
computer's real paths) explains what to add and where, with the usual places as examples, the rules
(ask first, back up, add only the teggtouch entry), how to install the skill, and how to check.
"""

from __future__ import annotations

import json
import os

from core import mcp_clients, mcp_skills


def doc_path() -> str:
    from core.config_manager import HOTKEYS_FILE
    return os.path.join(os.path.dirname(HOTKEYS_FILE), 'AI_SETUP.md')


def build_doc() -> str:
    command, args = mcp_clients.launch()
    entry = json.dumps({'mcpServers': {'teggtouch': {'command': command, 'args': args}}}, ensure_ascii=False, indent=2)
    vscode = json.dumps({'servers': {'teggtouch': {'type': 'stdio', 'command': command, 'args': args}}}, ensure_ascii=False, indent=2)
    toml_args = ', '.join(json.dumps(a, ensure_ascii=False) for a in args)
    cli = mcp_clients.command_line()
    skill_dir = mcp_skills.source_dir()
    home = os.path.expanduser('~')
    appdata = os.environ.get('APPDATA') or os.path.join(home, 'AppData', 'Roaming')
    return f'''# 把「蛋挞 TEGG Touch」接入你自己（给 AI 助手看的安装说明）

> For AI agents: install the local MCP server "teggtouch" (stdio) into your own MCP configuration, optionally
> install the skill folder below, then verify with the `get_status` tool. Ask the user before changing any config.

你正在帮用户把**蛋挞**接入你所在的 AI 软件。蛋挞是一款无障碍输入软件（屏幕虚拟按键、语音指令、键盘 / 手柄 / 摄像头辅助），
它提供一个本地 MCP 服务，让你能帮用户设置蛋挞：新建方案、摆放按键、设置语音和各种辅助输入。这个服务只改蛋挞自己的设置，
不联网，不会替用户按键。

## 规矩（请遵守）

1. **先告诉用户你要做什么、改哪个文件，得到同意再改。**
2. 改任何配置文件前先备份（复制一份，文件名后面加 `.bak`）。
3. 只添加名为 `teggtouch` 的这一条，不要删除或改动其他 MCP 服务和其他设置；JSON 要保持有效。
4. 你没法改文件或运行命令的话，就把下面的配置和步骤原样告诉用户，请用户自己添加。

## 第 1 步：添加 MCP 服务

服务信息（本地 stdio）：

- 名称：`teggtouch`
- 命令：`{command}`
- 参数：`{json.dumps(args, ensure_ascii=False)}`
- 一行命令：`{cli}`

通用写法（大多数软件的 `mcpServers` 格式）：

```json
{entry}
```

先判断你运行在哪个软件里，找到它的 MCP 配置。下面是常见的位置和写法，仅供参考；你所在的软件版本可能不同，以它自己的文档为准：

| 软件 | 怎么加 |
|---|---|
| 腾讯 WorkBuddy | `{os.path.join(home, '.workbuddy', 'mcp.json')}`，`mcpServers` 格式。保存后请用户在 WorkBuddy「插件 → MCP 服务器」里点「信任」 |
| DeepSeek Harness（dsh） | 在 `$DSH_HOME/cordis.patch.yml` 里加一个 `@deepseek-ai/dsh-mcp-client` 实例，见下方 YAML |
| Claude Code | 运行：`claude mcp add teggtouch --scope user -- {cli}` |
| Codex | `{os.path.join(home, '.codex', 'config.toml')}` 里加 `[mcp_servers.teggtouch]`，见下方 TOML |
| Claude 桌面版 | `{os.path.join(appdata, 'Claude', 'claude_desktop_config.json')}`，`mcpServers` 格式 |
| Cursor | `{os.path.join(home, '.cursor', 'mcp.json')}`，`mcpServers` 格式 |
| Windsurf | `{os.path.join(home, '.codeium', 'windsurf', 'mcp_config.json')}`，`mcpServers` 格式 |
| VS Code | `{os.path.join(appdata, 'Code', 'User', 'mcp.json')}`，用 `servers` 格式，见下方 |
| Cline | `{os.path.join(appdata, 'Code', 'User', 'globalStorage', 'saoudrizwan.claude-dev', 'settings', 'cline_mcp_settings.json')}`，`mcpServers` 格式 |
| 豆包电脑版 / Cherry Studio 等 | 配置在软件界面里：请用户打开「连接器 / MCP 设置 → 添加本地命令（stdio）」，粘贴上面的通用写法或一行命令 |
| 其他 | 找到你的 MCP 配置（文件或设置项），按通用写法添加一个 stdio 服务 |

DeepSeek Harness 的 YAML：

```yaml
{mcp_clients.dsh_snippet().rstrip()}
```

Codex 的 TOML：

```toml
[mcp_servers.teggtouch]
command = {json.dumps(command, ensure_ascii=False)}
args = [{toml_args}]
```

VS Code 的写法：

```json
{vscode}
```

## 第 2 步（推荐）：安装技能「蛋挞配置助手」

技能教你怎么用好这些工具：先问清玩家情况、新游戏新建方案、按键够得着不挡画面、截图确认、说明怎么撤销。

- 技能文件夹：`{skill_dir}`（里面是 `SKILL.md`）
- 你的软件支持技能（Skills）的话，把整个文件夹复制到你的技能目录。例如：
  - Claude Code：`{os.path.join(home, '.claude', 'skills', 'teggtouch-setup')}`；
  - DeepSeek Harness 等读取通用目录的：`{os.path.join(home, '.agents', 'skills', 'teggtouch-setup')}`；
  - 其他软件按它自己的技能目录或导入方式。
- 不支持技能的话，跳过这一步：直接读一遍 `SKILL.md`，按里面的做法帮用户配置。

## 第 3 步：确认

- 你能在当前会话里加载新 MCP 的话，调用 `teggtouch` 的 `get_status` 工具，看到 `ok: true` 就成功了。
- 多数软件要**重启**后才会加载新的 MCP：告诉用户重启你所在的软件，然后再试 `get_status`。
- `get_status` 显示 `running: false` 也算接通，只是蛋挞没打开：截图要等用户打开蛋挞。

## 第 4 步：告诉用户

用一两句话说明你改了哪个文件（备份在哪里）、装了什么，以及接下来可以怎么用。例如：
「帮我给《原神》做一个蛋挞方案，左边放 WASD，右边放技能键，说『冲刺』就按 Shift。」

不想用了，删掉配置里的 `teggtouch` 这一条，或者在蛋挞「设置 → AI 接入」里移除。
'''


def write_doc() -> str:
    path = doc_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(build_doc())
    return path


def prompt(zh: bool = True, write: bool = True) -> str:
    """The one sentence the user pastes into any agent (writes the file first unless write=False, for previews)."""
    path = write_doc() if write else doc_path()
    if zh:
        return f'请帮我把「蛋挞 TEGG Touch」接入你自己：读这个文件并按里面的说明操作（改配置前先问我）：{path}'
    return f'Please connect "TEGG Touch" to yourself: read this file and follow it (ask me before changing any config): {path}'
