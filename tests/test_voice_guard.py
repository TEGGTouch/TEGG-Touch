"""
TEGG Touch - 语音防误触回归测试

用户反馈 (2026-12-03): 指令是单字「图」, 轻叹一声也会触发。
实测 (Windows TTS + vosk-model-small-cn): partial 提前触发时「兔子」「图片」「土」都被当成「图」;
改为短指令只认完整结果 + grammar 带语气垃圾词后, 只剩同音的「土」。
"""

import os
import sys

project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from engine.voice_engine import (  # noqa: E402
    FILLER_WORDS, build_grammar, is_short_phrase, match_command,
)

CMDS = {'图': ('图', 'xmacro:复制', 'click'), '鼠标': ('鼠标', 'mouse:right', 'click'),
        'go': ('go', 'w', 'press'), 'open_map': ('open map', 'm', 'click')}


def test_short_phrases():
    assert is_short_phrase('图')
    assert not is_short_phrase('鼠标')
    assert is_short_phrase('go') and is_short_phrase('run')
    assert not is_short_phrase('jump') and not is_short_phrase('open map')
    assert not is_short_phrase('') and not is_short_phrase('  ')


def test_grammar_adds_fillers_but_never_shadows_a_command():
    grammar = build_grammar(['图', '哈'], 'zh-CN')
    assert grammar[:2] == ['图', '哈'] and grammar[-1] == '[unk]'
    assert grammar.count('哈') == 1                     # user's own command, not a filler
    assert '唉' in grammar and '嗯' in grammar
    assert build_grammar(['go'], 'en')[-1] == '[unk]' and 'uh' in build_grammar(['go'], 'en')
    assert build_grammar(['x'], 'fr') == ['x', '[unk]']  # unknown language: no fillers
    for words in FILLER_WORDS.values():                  # Vosk ignores words missing from the model
        assert '嘶' not in words and '啊啊' not in words and 'uh-huh' not in words


def test_short_command_waits_for_the_final_result():
    assert match_command('图', CMDS, final=False) is None              # partial: 兔子 / 图片 start like this
    assert match_command('图', CMDS, final=True, word_confs=[1.0]) == '图'
    assert match_command('图', CMDS, final=True, word_confs=[0.4]) is None
    assert match_command('图 [unk]', CMDS, final=True, word_confs=[0.8, 1.0]) is None   # 图片
    assert match_command('go', CMDS, final=False) is None


def test_longer_commands_still_fire_early():
    assert match_command('鼠标', CMDS, final=False) == '鼠标'
    assert match_command('open map', CMDS, final=False) == 'open_map'
    assert match_command('鼠标', CMDS, final=True, word_confs=[0.3]) == '鼠标'          # no threshold for long ones


def test_fillers_and_noise_never_trigger():
    for text in ('唉', '嗯', '唉 呀', '[unk]', '', '  '):
        assert match_command(text, CMDS, final=True, word_confs=[1.0]) is None
        assert match_command(text, CMDS, final=False) is None


def test_dialog_warns_about_single_character_phrases():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from core.i18n import load_locale
    load_locale('zh-CN')
    from views.voice_settings_dialog import VoiceSettingsDialog
    dialog = VoiceSettingsDialog(voice_commands=[{'phrase': '鼠标', 'keys': 'mouse:right', 'action': 'click'}])
    try:
        dialog._phrase_edit.setText('图')
        assert not dialog._short_phrase_hint.isHidden()
        dialog._phrase_edit.setText('图片')
        assert dialog._short_phrase_hint.isHidden()
    finally:
        dialog.deleteLater()
        app.processEvents()
