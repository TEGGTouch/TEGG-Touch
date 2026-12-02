# AI 接入（面向用户的 MCP）

日期：2026-11-28　状态：第一版已实现（分支 feature/feedback-telemetry，未发版）

## 目标

让玩家用**自己的 AI 助手**设置蛋挞。支持 MCP 的软件都能用，比如 Claude 桌面版、Cursor、Windsurf、VS Code、Cline、Cherry Studio。玩家说出需要，比如「给《原神》做一个方案，左边放 WASD，右边放技能键，说『冲刺』就按 Shift」，AI 就会新建方案、摆好按键、设好语音和各种辅助输入。

为什么用 MCP，而不是把助手做在蛋挞里：
- 用户自带 agent，模型更强，也在持续进步；
- 蛋挞不用管 API 密钥，不用付模型费用，也不用维护对话界面；
- MCP 是开放标准，不绑定某一家。

蛋挞内置助手（`feature/agent-integration` 分支）暂不合并，只复用了它的配置工具层。

## 结构

```
用户的 AI 软件 ──stdio──► TEGGTouch-mcp.exe（mcp_main.py → core/mcp_server.py，不开窗口、不联网）
                              │
                              ├─ 蛋挞正在运行 → 命名管道（core/mcp_bridge.py，只允许当前 Windows 用户）
                              │                  → 在蛋挞里执行：立即显示，可以截图
                              └─ 蛋挞没运行   → 直接改方案文件，下次打开蛋挞时生效
```

- 两种情况都执行同一份工具清单：`core/mcp_tools.py`。底层是 `core/config_tools.py`，从内置助手的 `ConfigTools` 移植而来，去掉了替用户按键的部分。
- 协议用标准 MCP：stdio、JSON-RPC 2.0，一行一条消息。参数是普通 JSON Schema，结果只有文字和图片，不依赖任何软件的专有特性。
- stdout 只输出协议消息，日志写到 `logs/mcp.log`。打包后的 exe 没有控制台，所以直接从 Windows 取标准句柄（`_std_streams`）。用 pythonw 测试过。

## 工具（32 个）

| 用途 | 工具 |
|---|---|
| 了解情况 | get_status、list_profiles、describe_profile、get_profile_section、action_syntax、screenshot_layout |
| 方案 | create_profile（模板 / 空白 / 复制）、switch_profile |
| 屏幕按键 | add_button（可同时设绑定）、add_buttons（批量）、update_button、move_button、remove_button、set_wheel |
| 语音 / 宏 / 应用 | add_voice_command、add_voice_commands（批量）、update_voice_command、remove_voice_command、add_macro、remove_macro、add_app、remove_app |

批量工具（`add_buttons` / `add_voice_commands`，每次最多 50 项）：
- 每一项的参数和对应的单个工具一样，schema 也直接复用单个工具的。
- 先逐项检查，有一项不对就整批不加，并说明是第几项。
- 逐个添加时如果中途失败，就把方案恢复成调用前的样子（`rollback_batch`）。
- 整批只算一次修改，`undo_last_change` 一步撤回。撤销记录写成「添加语音指令 ×23：…」。
- 这两个工具来自实测：不装技能的 Claude 加 23 条语音时，调了 23 次工具。
| 辅助输入 | set_keyboard_assist（映射 / 区域）、set_gamepad_assist、set_camera_assist |
| 参数 | set_setting、reset_setting |
| 安全 | recent_changes、undo_last_change |
| 蛋挞窗口 | launch_app、show_window、minimize_window |

蛋挞窗口工具（`core/mcp_window.py`）：
- `launch_app` 在 MCP 进程里执行：蛋挞已经在运行（通道有回应）就只放到最上层；没运行才用 ShellExecute 启动 `TEGGTouch.exe`，最多等 30 秒，直到通道有回应。
  - 安装版需要管理员权限，Windows 会弹 UAC，由用户决定，不绕过。用户拒绝时返回明确的错误。
  - 蛋挞没有防止重复打开的机制，所以必须先确认通道没回应才启动。
- `show_window` 和 `minimize_window` 在蛋挞里执行。
  - 「最上层」只调整窗口叠放顺序（HWND_TOPMOST + SWP_NOACTIVATE），不抢键盘焦点：按键层本来就设计成不抢游戏的焦点。
  - 最小化用工具栏上的同一个功能，`minimize_to_taskbar`。

## 安全

- 只改配置，不替用户按键，也不移动鼠标。
- 每次调用前备份目标方案，放在 `settings/mcp_history`，保留最近 50 份：
  - 一次调用只备份一次，`undo_last_change` 会撤销整次调用；
  - 调用没有改动方案时，删掉这份备份。
- 蛋挞开着时：
  - 改当前方案前，先把界面上的编辑存盘；改完从磁盘重新加载；
  - 运行模式（正在玩）中拒绝修改当前方案。
- 截图只渲染蛋挞自己的按键层，不拍游戏和桌面。
- 写入都走现有的校验：键盘映射、区域、手柄辅助、摄像头辅助各自的规范化函数，数值类型自动纠正。

## 为什么单独一个 TEGGTouch-mcp.exe

`TEGGTouch.exe` 要管理员权限（`uac_admin`）。AI 软件用普通权限启动它，Windows 会直接拒绝，或者每次都弹授权框。
所以打包时多生成一个 `TEGGTouch-mcp.exe`：
- 控制台程序，不要管理员权限，和主程序在同一个文件夹，共用依赖（spec 里的第二个 EXE）；
- 源码运行时仍然用 `python main.py --mcp`。

2026-11-28 打包实测：
- 普通权限启动成功，0.6 秒，没有弹窗口；
- 连上了运行中的（开发版）蛋挞。

**还没验证**：正式版蛋挞以管理员权限运行时，普通权限的 helper 能不能连上它的管道（`UserAccessOption`，同一用户）。
蛋挞装在需要管理员权限的文件夹、又没打开时，写方案文件会失败。这时会提示用户先打开蛋挞。

## 接入（设置 →「AI 接入」）

**推荐：让 AI 自己接入。**
- 点「复制安装提示词」，得到一句话：「读这个文件并按说明操作：…\settings\AI_SETUP.md」。把它粘贴给任何能读写文件或运行命令的 agent。
- 说明文件 `core/mcp_setup.py` 每次按这台电脑的实际路径生成，里面有：
  - 规矩：先征得同意、先备份、只加 `teggtouch` 这一条；
  - 通用 `mcpServers` 写法，以及常见软件的位置和格式：WorkBuddy、dsh 的 YAML、Claude Code 命令、Codex 的 TOML、Claude 桌面版、Cursor、Windsurf、VS Code、Cline；豆包、Cherry Studio 等在软件界面里添加；
  - 怎么装技能；
  - 怎么用 `get_status` 确认，以及提醒用户重启。
- agent 不能改文件的，按说明把步骤告诉用户，让用户自己添加。

下面是手动接入方式，作为备选：

- 一键接入 / 更新 / 移除：Claude 桌面版、Cursor、Windsurf、腾讯 WorkBuddy、VS Code。这几个软件的配置文件位置固定。
  - WorkBuddy 写入后，还要在它的「插件 → MCP 服务器」里点一次「信任」。
  - 写入前把对方的配置备份到原文件旁边；
  - 配置文件不是有效 JSON 时不动它；
  - 只增删 `teggtouch` 这一条。
- 其他软件：
  - 通用 `mcpServers` 片段，点「复制配置」；
  - 只能填命令的软件，点「复制命令」。
- 豆包电脑版：在「连接器 → 自定义 MCP」里选「本地命令（stdio）」，粘贴配置。
  - 这是第三方接入指南的说法，官方文档没写，不同版本菜单可能不同。
- DeepSeek Harness（dsh）：在 `cordis.patch.yml` 里加一个 `@deepseek-ai/dsh-mcp-client`（stdio）实例。页面上有 YAML 写法和「复制 YAML」按钮。
- 「蛋挞配置助手」技能（`skills/teggtouch-setup/SKILL.md`，Anthropic 格式）：
  - 教 AI 怎么用好这些工具：先问清玩家情况、新游戏新建方案、够得着不挡画面、截图确认、说明怎么撤销；
  - 一键安装到 Claude Code（`~/.claude/skills`）和通用目录（`~/.agents/skills`，dsh 自动读取）；
  - WorkBuddy、豆包等用「导出技能文件」得到 zip，自己导入。
- 「修改记录」：显示最近的修改，可以「撤销最近一次修改」。

## 版本和技能更新

- **MCP 跟随蛋挞主版本发布。** 工具直接读写方案文件，并通过通道和蛋挞通信，必须和蛋挞配套。AI 软件里写的是安装目录下的 `TEGGTouch-mcp.exe`，蛋挞更新后 MCP 也就更新了，不用重新接入。
- **工具接口版本** `MCP_API`（`core/mcp_tools.py`）：增删工具，或者参数、结果有 AI 需要知道的变化时加 1。
  - `get_status` 返回 `version`（蛋挞版本）、`mcp_api`（工具接口版本）和 `skill_version`（蛋挞现在带的技能版本）。蛋挞开没开都会返回。
- **技能可以单独更新**，作为组件 `teggtouch-skill` 发布，走和摄像头组件同一套下载、校验、安装流程（`core/addons.py`）。
  - 技能只有文字，所以不分 Python 版本，包和清单的标记都是 `any`：`addons/teggtouch-skill/latest-any.json`。
  - `SKILL.md` 开头的 `metadata` 写着 `version` 和 `mcp-api`。技能会让 AI 对比 `get_status` 返回的版本：
    - AI 手上的技能比蛋挞带的旧，就提醒用户更新技能；
    - 蛋挞的 `mcp_api` 比技能写的小，就提醒用户更新蛋挞。
  - 安装包里带一份内置技能。下载的那份更新时，`mcp_skills.source_dir()` 用下载的；比内置的旧就忽略。
  - 「驱动和组件」页有一张「AI 技能：蛋挞配置助手」卡片。打开这一页时检查一次新版本。
  - 点「更新」：下载新版，然后把已经装进 AI 软件、但版本较旧的那几份重新复制一遍（`refresh_installed`）。用户没装过的地方不碰。
  - 清单里的 `minAppVersion` 是新技能会用到的工具所需的最低蛋挞版本。蛋挞比这个旧，就不提示更新。
- 发布技能：
  1. 先改 `SKILL.md` 里的 `version`；
  2. 运行 `python scripts/build_skill_addon.py --min-app <版本>`；
  3. 运行 `python scripts/publish_addon.py --id teggtouch-skill`，默认只检查不上传，加 `--publish` 才上传。

## 测试

- `tests/test_mcp.py`：协议、各工具、撤销、失败调用不留撤销记录、蛋挞端的存盘 / 重新加载 / 运行模式拒绝、一键接入（保留其他服务、格式不对的文件不碰、VS Code 格式）、真实子进程的 stdio（包括 pythonw）。
- 2026-11-28 对运行中的蛋挞实测：读状态、截图，在临时方案里新建和加按键，测完删除。

## 以后可以做

- 替用户执行按键：需要先确认再执行，按「帮助优先、知情透明」设计。
- 官网和手册写使用说明。
- 打包版 exe 的端到端验证：exe 有了 `--mcp` 参数之后，用 Claude 桌面版实际接一次。
