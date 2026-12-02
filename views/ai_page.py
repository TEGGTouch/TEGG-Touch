"""
TEGG Touch - views/ai_page.py
设置 → 「AI 接入」: connect TEGG Touch to the user's own AI app over MCP (core/mcp_server.py).

  - one card per app with a fixed MCP config file (Claude Desktop, Cursor, Windsurf, WorkBuddy, VS Code):
    接入 / 更新 / 移除 (core/mcp_clients.py backs their config up first)
  - any other MCP app: the common snippet + 复制配置 / 复制命令; how to add it in 豆包; the
    DeepSeek Harness (dsh) YAML
  - 「蛋挞配置助手」 skill: install for Claude Code / the shared ~/.agents/skills folder, or export
  - 修改记录: what agents changed recently, with 撤销最近一次修改
"""

from __future__ import annotations

import logging

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from core import mcp_clients, mcp_skills
from core.i18n import get_font
from views.components_page import _Card
from views.gamepad_assist_setup_dialog import PRIMARY_BTN, SECONDARY_BTN
from views.key_remap_dialog import _make_font
from views.ui_components import AMBER_BG, AMBER_TEXT, RECESSED_BG, SMALL_RADIUS, ui_text

log = logging.getLogger(__name__)

STATES = {
    'connected': ('installed', ('已接入', 'Connected')),
    'outdated': ('update', ('需要更新', 'Update needed')),
    'missing': ('missing', ('未接入', 'Not connected')),
    'broken': ('missing', ('配置文件有误', 'Config file invalid')),
}


def _label(text, fn, px=13, color='#AAA', bold=False):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setFont(_make_font(fn, px, bold=bold))
    label.setStyleSheet(f'color: {color}; background: transparent;')
    return label


def _button(text, primary=False):
    button = QPushButton(text)
    button.setFixedHeight(36)
    button.setMinimumWidth(button.sizeHint().width() + 28)
    button.setStyleSheet(PRIMARY_BTN if primary else SECONDARY_BTN)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


def _panel():
    frame = QFrame()
    frame.setObjectName('aipanel')
    frame.setStyleSheet(f'QFrame#aipanel {{ background: {RECESSED_BG}; border-radius: 8px; }}')
    v = QVBoxLayout(frame)
    v.setContentsMargins(18, 14, 18, 16)
    v.setSpacing(10)
    return frame, v


class AiPage(QWidget):
    def __init__(self, host=None, parent=None):
        super().__init__(parent)
        self.host = host
        self.fn = fn = get_font()
        self.setStyleSheet('background: transparent;')
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(12)
        lay.addWidget(_label(ui_text('AI 接入', 'AI connection'), fn, 18, 'white', True))
        lay.addWidget(_label(ui_text(
            '蛋挞的功能非常丰富，所以也很难快速理解。让 AI 来帮助你。我提供了 MCP 和 Skills 让 Agent 来接入，让你的 AI 熟知所有操作方法，'
            '比如「给《原神》做一个方案，左边放 WASD，右边放技能键，说『冲刺』就按 Shift」，它会新建方案、摆好按键、设好语音和手柄 / 摄像头辅助。'
            '只修改蛋挞的设置，不会替你按键；每次修改都能撤销。',
            'TEGG Touch can do a lot, which also makes it hard to learn quickly. Let AI help you. The MCP server and skill below teach your '
            'AI agent every part of TEGG Touch: ask for "a Genshin profile with WASD on the left, skills on the right, and say \'dash\' '
            'for Shift" and it creates the profile, places the keys and sets voice commands and gamepad / camera assist. It only changes '
            'TEGG Touch settings, never presses keys for you, and every change can be undone.'), fn))

        self._cards = {}
        for client in mcp_clients.CLIENTS:
            card = _Card(mcp_clients.CLIENTS[client][0], '', fn)
            self._cards[client] = card

        other, ov = _panel()
        ov.addWidget(_label(ui_text('其他支持 MCP 的 AI 软件', 'Other MCP apps'), fn, 15, 'white', True))
        ov.addWidget(_label(ui_text('Cline、Cherry Studio 等：在它的 MCP 设置里添加下面的配置（多数软件都用这个格式）；'
                                    '只能填命令的，填「命令」。',
                                    'Cline, Cherry Studio and others: add this to their MCP settings; apps that ask for a command take '
                                    'the command line.'), fn))
        self._snippet = QPlainTextEdit(mcp_clients.snippet())
        self._snippet.setReadOnly(True)
        self._snippet.setFont(_make_font('Consolas', 12))
        self._snippet.setFixedHeight(196)
        self._snippet.setStyleSheet('QPlainTextEdit { background: #1A1A1A; color: #DDD; border: none; border-radius: 6px; padding: 6px; }')
        ov.addWidget(self._snippet)
        row = QHBoxLayout()
        copy_json = _button(ui_text('复制配置', 'Copy config'), primary=True)
        copy_json.clicked.connect(lambda: self._copy(mcp_clients.snippet(), ui_text('配置已复制', 'Config copied')))
        row.addWidget(copy_json)
        copy_cmd = _button(ui_text('复制命令', 'Copy command'))
        copy_cmd.clicked.connect(lambda: self._copy(mcp_clients.command_line(), ui_text('命令已复制', 'Command copied')))
        row.addWidget(copy_cmd)
        self._copied = _label('', fn, 13, AMBER_BG)
        row.addWidget(self._copied, 1)
        ov.addLayout(row)

        doubao, bv = _panel()
        bv.addWidget(_label(ui_text('豆包电脑版', 'Doubao desktop'), fn, 15, 'white', True))
        bv.addWidget(_label(ui_text('打开豆包 →「连接器」→「手动添加 / 自定义 MCP」，类型选「本地命令（stdio）」，'
                                    '然后粘贴配置，或者按「复制命令」填命令。不同版本的菜单名可能不一样；只能填网址的入口用不了。',
                                    'Doubao → Connectors → add custom MCP → local command (stdio), then paste the config or the command.'), fn))
        brow = QHBoxLayout()
        copy_doubao = _button(ui_text('复制配置', 'Copy config'), primary=True)
        copy_doubao.clicked.connect(lambda: self._copy_to(self._doubao_copied, mcp_clients.snippet(), ui_text('配置已复制', 'Config copied')))
        brow.addWidget(copy_doubao)
        copy_doubao_cmd = _button(ui_text('复制命令', 'Copy command'))
        copy_doubao_cmd.clicked.connect(lambda: self._copy_to(self._doubao_copied, mcp_clients.command_line(), ui_text('命令已复制', 'Command copied')))
        brow.addWidget(copy_doubao_cmd)
        self._doubao_copied = _label('', fn, 13, AMBER_BG)
        brow.addWidget(self._doubao_copied, 1)
        bv.addLayout(brow)

        dsh, dv = _panel()
        dv.addWidget(_label('DeepSeek Harness（dsh）', fn, 15, 'white', True))
        dv.addWidget(_label(ui_text('把下面这段加进 dsh 的 cordis.patch.yml（$DSH_HOME/cordis.patch.yml 对所有 profile 生效），保存后重启 dsh。',
                                    'Add this to dsh\'s cordis.patch.yml ($DSH_HOME/cordis.patch.yml applies to every profile), then restart dsh.'), fn))
        dsh_text = QPlainTextEdit(mcp_clients.dsh_snippet())
        dsh_text.setReadOnly(True)
        dsh_text.setFont(_make_font('Consolas', 12))
        dsh_text.setFixedHeight(172)
        dsh_text.setStyleSheet('QPlainTextEdit { background: #1A1A1A; color: #DDD; border: none; border-radius: 6px; padding: 6px; }')
        dv.addWidget(dsh_text)
        drow = QHBoxLayout()
        copy_dsh = _button(ui_text('复制 YAML', 'Copy YAML'))
        copy_dsh.clicked.connect(lambda: self._copy_to(self._dsh_copied, mcp_clients.dsh_snippet(), ui_text('已复制', 'Copied')))
        drow.addWidget(copy_dsh)
        self._dsh_copied = _label('', fn, 13, AMBER_BG)
        drow.addWidget(self._dsh_copied, 1)
        dv.addLayout(drow)

        skill, sv = _panel()
        sv.addWidget(_label(ui_text('「蛋挞配置助手」技能', '"TEGG Touch setup" skill'), fn, 15, 'white', True))
        sv.addWidget(_label(ui_text('MCP 让 AI 能改蛋挞，技能教 AI 怎么改得好：先问清玩家的情况，给新游戏新建方案，按键放在够得着、不挡画面的地方，'
                                    '改完截图确认，再说明怎么撤销。接入 MCP 后再装上它，配出来的方案更稳。',
                                    'MCP lets the AI change TEGG Touch; the skill teaches it to do it well. Install it alongside MCP.'), fn))
        self._skill_rows = {}
        for target, (label, _path) in mcp_skills.TARGETS.items():
            row = QHBoxLayout()
            row.addWidget(_label(label, fn, 13, '#DDD', True), 1)
            state = _label('', fn, 13, '#AAA')
            row.addWidget(state)
            install = _button(ui_text('安装', 'Install'), primary=True)
            install.clicked.connect(lambda _=False, t=target: self._skill_install(t))
            row.addWidget(install)
            remove = _button(ui_text('移除', 'Remove'))
            remove.clicked.connect(lambda _=False, t=target: self._skill_remove(t))
            row.addWidget(remove)
            sv.addLayout(row)
            self._skill_rows[target] = (state, install, remove)
        erow = QHBoxLayout()
        erow.addWidget(_label(ui_text('WorkBuddy、豆包等：导出技能文件，在它的「技能 / Skills」里导入。',
                                      'WorkBuddy, Doubao and others: export the skill and import it in their Skills.'), fn, 12, '#888'), 1)
        export = _button(ui_text('导出技能文件', 'Export skill'))
        export.clicked.connect(self._skill_export)
        erow.addWidget(export)
        sv.addLayout(erow)
        self._skill_version = _label('', fn, 12, '#888')
        sv.addWidget(self._skill_version)
        self._skill_msg = _label('', fn, 13, AMBER_BG)
        self._skill_msg.hide()
        sv.addWidget(self._skill_msg)

        changes, cv = _panel()
        head = QHBoxLayout()
        head.addWidget(_label(ui_text('修改记录', 'Changes by AI'), fn, 15, 'white', True), 1)
        self._undo = _button(ui_text('撤销最近一次修改', 'Undo last change'))
        self._undo.clicked.connect(self._undo_last)
        head.addWidget(self._undo)
        cv.addLayout(head)
        cv.addWidget(_label(ui_text('AI 每次修改前都会自动备份那个方案。蛋挞在运行模式（正在玩）时，AI 不能改当前方案；'
                                    '截图只拍蛋挞自己的按键层，不拍游戏和桌面。',
                                    'Each change backs the profile up first. In run mode the current profile cannot be changed; '
                                    'screenshots show only TEGG Touch\'s own keys, never the game or desktop.'), fn, 12, '#888'))
        self._history = _label('', fn, 13, '#CCC')
        cv.addWidget(self._history)
        self._undo_msg = _label('', fn, 13, AMBER_BG)
        self._undo_msg.hide()
        cv.addWidget(self._undo_msg)

        # 推荐: 让 AI 自己接入 (一句提示词 + settings/AI_SETUP.md), 适用于能读写文件 / 运行命令的任何 agent。
        # 主卡: 琥珀描边 + 暖色底, 和下面手动接入的灰卡拉开层级
        auto = QFrame()
        auto.setObjectName('aihero')
        auto.setStyleSheet(f'QFrame#aihero {{ background: #26211A; border: 1px solid {AMBER_BG}; border-radius: 8px; }}')
        av = QVBoxLayout(auto)
        av.setContentsMargins(22, 18, 22, 18)
        av.setSpacing(12)
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        title_row.addWidget(_label(ui_text('让你的 AI 自己接入', 'Let your AI connect itself'), fn, 17, 'white', True))
        tag = QLabel(ui_text('推荐', 'Recommended'))
        tag.setFont(_make_font(fn, 12, bold=True))
        tag.setStyleSheet(f'color: {AMBER_TEXT}; background: {AMBER_BG}; border-radius: {SMALL_RADIUS}px; padding: 2px 8px;')
        title_row.addWidget(tag, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch(1)
        av.addLayout(title_row)
        av.addWidget(_label(ui_text('不用自己找配置文件，AI 会自己装好蛋挞的 MCP 和技能。',
                                    'No config files to hunt for: your AI installs the TEGG Touch MCP server and skill itself.'), fn, 13, '#CCC'))
        steps = QHBoxLayout()
        steps.setSpacing(28)
        for number, zh, en in ((1, '复制提示词', 'Copy the prompt'), (2, '粘贴给你的 AI', 'Paste it to your AI'),
                               (3, '同意修改后重启 AI', 'Approve, then restart the AI')):
            step = QLabel(f'<span style="color:{AMBER_BG}; font-weight:bold;">{number}</span>&nbsp;&nbsp;{ui_text(zh, en)}')
            step.setFont(_make_font(fn, 14))
            step.setStyleSheet('color: #EEE; background: transparent;')
            steps.addWidget(step)
        steps.addStretch(1)
        av.addLayout(steps)
        from core import mcp_setup
        from core.i18n import get_lang
        preview = QLabel(mcp_setup.prompt(zh=get_lang().startswith('zh'), write=False))
        preview.setWordWrap(True)
        preview.setFont(_make_font(fn, 13))
        preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        preview.setStyleSheet('color: #DDD; background: #1A1A1A; border-radius: 6px; padding: 10px 12px;')
        av.addWidget(preview)
        arow = QHBoxLayout()
        arow.setSpacing(16)
        copy_prompt = _button(ui_text('复制安装提示词', 'Copy setup prompt'), primary=True)
        copy_prompt.setFixedHeight(44)
        copy_prompt.setFont(_make_font(fn, 14, bold=True))
        copy_prompt.setMinimumWidth(copy_prompt.sizeHint().width() + 48)
        copy_prompt.clicked.connect(self._copy_prompt)
        arow.addWidget(copy_prompt)
        open_doc = QPushButton(ui_text('查看安装说明', 'View setup notes'))
        open_doc.setFont(_make_font(fn, 13))
        open_doc.setCursor(Qt.CursorShape.PointingHandCursor)
        open_doc.setStyleSheet(f'QPushButton {{ color: {AMBER_BG}; background: transparent; border: none; '
                               f'padding: 0; text-decoration: underline; }}')
        open_doc.clicked.connect(self._open_doc)
        arow.addWidget(open_doc)
        self._prompt_copied = _label('', fn, 13, AMBER_BG)
        arow.addWidget(self._prompt_copied, 1)
        av.addLayout(arow)
        av.addWidget(_label(ui_text(
            '适用于 WorkBuddy、DeepSeek Harness、Claude、Codex、Cursor 等能读写文件或运行命令的 AI；改配置前它会先问你。'
            '网页版 AI 改不了文件，会把步骤告诉你，由你自己添加。',
            'Works with AI apps that can read files or run commands (WorkBuddy, DeepSeek Harness, Claude, Codex, Cursor...); '
            'they ask before changing any config. Web chat AIs tell you the steps instead.'), fn, 12, '#999'))

        # 分割线中间夹小标题: 下面是备选的手动接入
        manual = QWidget()
        mrow = QHBoxLayout(manual)
        mrow.setContentsMargins(0, 10, 0, 2)
        mrow.setSpacing(12)
        for i in range(2):
            line = QFrame()
            line.setFixedHeight(1)
            line.setStyleSheet('background: #3A3A3A; border: none;')
            mrow.addWidget(line, 1)
            if i == 0:
                manual_text = _label(ui_text('或者手动接入', 'Or connect by hand'), fn, 13, '#999')
                manual_text.setWordWrap(False)
                mrow.addWidget(manual_text, 0)

        # 顺序: 大众的、通用的在前 (WorkBuddy、DeepSeek Harness、豆包、Claude 桌面版、其他软件),
        # 开发者工具在后 (Cursor、Windsurf、VS Code), 最后是技能和修改记录
        for widget in (auto, manual, self._cards['workbuddy'], dsh, doubao, self._cards['claude'], other,
                       self._cards['cursor'], self._cards['windsurf'], self._cards['vscode'], skill, changes):
            lay.addWidget(widget)
        lay.addStretch()
        self.refresh()

    # ── state ──
    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self):
        for client, card in self._cards.items():
            info = mcp_clients.status(client)
            state, (zh, en) = STATES[info['state']]
            if not info['installed'] and info['state'] == 'missing':
                card.set_state('missing')
                card.chip.setText(ui_text('没有检测到', 'Not found'))
                card.version.setText(ui_text('这台电脑上没有找到它；装好后回到这里接入。', 'Not found on this computer.'))
                card.set_buttons([])
                continue
            card.set_state(state)
            card.chip.setText(ui_text(zh, en))
            card.version.setText(info['path'])
            buttons = []
            if info['state'] in ('missing', 'outdated'):
                buttons.append((ui_text('接入' if info['state'] == 'missing' else '更新', 'Connect' if info['state'] == 'missing' else 'Update'),
                                lambda _=False, c=client: self._connect(c), True))
            if info['state'] in ('connected', 'outdated'):
                buttons.append((ui_text('移除', 'Remove'), lambda _=False, c=client: self._disconnect(c), False))
            card.set_buttons(buttons)
            if info['state'] == 'broken':
                card.say(ui_text('它的配置文件不是有效的 JSON，蛋挞不会去改。可以用上面的「复制配置」手动添加。',
                                 'Its config file is not valid JSON, so TEGG Touch leaves it alone. Add the snippet by hand.'), error=True)
        version = mcp_skills.version() or '?'
        self._skill_version.setText(ui_text(
            f'技能版本 {version}' + ('（已从服务器更新）' if mcp_skills.origin() == 'downloaded' else '')
            + '。新版本在「设置 → 驱动和组件」里更新，已装好的会一起更新。',
            f'Skill version {version}. Newer versions update in Settings → Components, together with installed copies.'))
        for target, (state, install, remove) in self._skill_rows.items():
            current = mcp_skills.status(target)
            state.setText({'installed': ui_text('已安装', 'Installed'), 'outdated': ui_text('有新版本', 'Update available'),
                           'missing': ui_text('未安装', 'Not installed')}[current])
            state.setStyleSheet(f'color: {"#4ADE80" if current == "installed" else AMBER_BG if current == "outdated" else "#9CA3AF"}; background: transparent;')
            install.setText(ui_text('更新', 'Update') if current == 'outdated' else ui_text('安装', 'Install'))
            install.setVisible(current != 'installed')
            remove.setVisible(current != 'missing')
        from core import config_tools
        changes = config_tools.recent_changes(5).get('changes') or []
        self._history.setText('\n'.join(f'{c["time"]}　{c["profile"]}' + (f'　{c["what"]}' if c.get('what') else '')
                                         for c in changes)
                              if changes else ui_text('还没有修改。', 'No changes yet.'))
        self._undo.setEnabled(bool(changes))

    def _connect(self, client):
        card = self._cards[client]
        try:
            mcp_clients.connect(client)
        except (OSError, ValueError) as e:
            card.say(ui_text(f'接入失败：{e}', f'Could not connect: {e}'), error=True)
            return
        self.refresh()
        name = mcp_clients.CLIENTS[client][0]
        after = mcp_clients.AFTER_CONNECT.get(client)
        card.say(ui_text(*after) if after else ui_text(f'已接入。重启 {name} 后，它就能看到「teggtouch」这组工具。',
                                                      f'Connected. Restart {name} to see the "teggtouch" tools.'))

    def _disconnect(self, client):
        card = self._cards[client]
        try:
            mcp_clients.disconnect(client)
        except (OSError, ValueError) as e:
            card.say(ui_text(f'移除失败：{e}', f'Could not remove: {e}'), error=True)
            return
        self.refresh()
        card.say(ui_text('已移除。', 'Removed.'))

    def _copy_prompt(self):
        from core import mcp_setup
        from core.i18n import get_lang
        try:
            text = mcp_setup.prompt(zh=get_lang().startswith('zh'))
        except OSError as e:
            self._prompt_copied.setText(ui_text(f'生成说明失败：{e}', f'Could not write the notes: {e}'))
            return
        self._copy_to(self._prompt_copied, text, ui_text('提示词已复制，粘贴给你的 AI 助手', 'Copied; paste it to your AI assistant'))

    def _open_doc(self):
        import os
        from core import mcp_setup
        try:
            os.startfile(mcp_setup.write_doc())
        except OSError as e:
            self._prompt_copied.setText(str(e))

    def _copy(self, text, done):
        self._copy_to(self._copied, text, done)

    def _copy_to(self, label, text, done):
        QGuiApplication.clipboard().setText(text)
        label.setText(done)

    def _skill_say(self, text, error=False):
        self._skill_msg.setText(text)
        self._skill_msg.setStyleSheet(f'color: {"#F87171" if error else AMBER_BG}; background: transparent;')
        self._skill_msg.show()

    def _skill_install(self, target):
        try:
            mcp_skills.install(target)
        except OSError as e:
            self._skill_say(ui_text(f'安装失败：{e}', f'Could not install: {e}'), error=True)
            return
        self.refresh()
        self._skill_say(ui_text('已安装，重新打开 AI 软件后生效。', 'Installed; reopen the AI app to use it.'))

    def _skill_remove(self, target):
        try:
            mcp_skills.uninstall(target)
        except OSError as e:
            self._skill_say(ui_text(f'移除失败：{e}', f'Could not remove: {e}'), error=True)
            return
        self.refresh()
        self._skill_say(ui_text('已移除。', 'Removed.'))

    def _skill_export(self):
        import os
        from PyQt6.QtWidgets import QFileDialog
        default = os.path.join(os.path.expanduser('~'), 'Desktop', mcp_skills.SKILL + '.zip')
        path, _ = QFileDialog.getSaveFileName(self.window(), ui_text('导出技能文件', 'Export skill'), default, 'Zip (*.zip)')
        if not path:
            return
        try:
            mcp_skills.export_zip(path if path.lower().endswith('.zip') else path + '.zip')
        except OSError as e:
            self._skill_say(ui_text(f'导出失败：{e}', f'Export failed: {e}'), error=True)
            return
        self._skill_say(ui_text(f'已导出：{path}', f'Exported: {path}'))

    def _undo_last(self):
        from core import config_manager as cfg
        from core import config_tools
        window = self.host.parent() if self.host is not None else None
        active = cfg.get_active_profile_name()
        latest = (config_tools.recent_changes(1).get('changes') or [{}])[0]
        if latest.get('profile') == active and window is not None and getattr(window, '_current_mode', 'edit') == 'run':
            self._say(ui_text('正在运行模式，回到编辑模式再撤销。', 'Return to edit mode first.'), error=True)
            return
        result = config_tools.undo_last_change()
        if not result.get('ok'):
            self._say(result.get('error', ''), error=True)
            return
        if result['profile'] == active and window is not None and hasattr(window, '_on_profile_switched'):
            window._on_profile_switched(active, save_current=False)
        self.refresh()
        what = f'（{result["undone"]}）' if result.get('undone') else ''
        self._say(ui_text(f'已撤销对「{result["profile"]}」的最近一次修改{what}。', f'Undid the last change to "{result["profile"]}".'))

    def _say(self, text, error=False):
        self._undo_msg.setText(text)
        self._undo_msg.setStyleSheet(f'color: {"#F87171" if error else AMBER_BG}; background: transparent;')
        self._undo_msg.show()
