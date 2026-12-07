"""
TEGG Touch - core/mcp_tools.py
The tools TEGG Touch offers to a user's own AI agent over MCP (core/mcp_server.py). One list,
used in two places: the MCP process runs them directly when TEGG Touch is closed, and the
running app runs them itself (core/mcp_bridge.py) so the screen updates at once.

Plain JSON Schema arguments and plain dict results, nothing client-specific, so any MCP client
can use them (Claude Desktop, Cursor, Windsurf, Cline, Cherry Studio, VS Code …).
Agents change settings only — they never press keys or move the mouse for the user. The only
window control is TEGG Touch's own window: start it, bring it to the front, minimize it.
One backup per tool call (core.config_tools._save), so undo_last_change reverts a whole call.
"""

from __future__ import annotations

import json
import os
import shutil
import time

from core import config_manager as cfg
from core import config_tools as ct
from core import mcp_window
from core.config_tools import ConfigTools as CT
from core.mcp_window import UAC_NOTE

# Version of the tool interface. Bump when a tool is added or removed or its arguments / results change
# in a way an AI must know about. get_status reports it; the skill's metadata says which one it was written for.
#   1 — 32 tools: settings, screenshot, undo, launch / show / minimize the window, batch add of keys / voice
#   2 — 36 tools (0.6.1): 语音V2 — list_voice_phrases, set_voice_mode, map_voice_phrases, unmap_voice_phrase;
#       the voice note follows 运行时启用语音 (voice_auto_start); describe_profile has voice / voice2
MCP_API = 2
BATCH_MAX = 50

PROFILE = {"type": "string", "description": "方案名；省略 = 当前方案"}
BINDINGS = {"type": "object", "description": "触发方式 → 动作，如 {\"hover\": \"w\", \"lclick\": \"space\"}。"
            "可用字段: hover, lclick, rclick, mclick, wheelup, wheeldown, xbutton1, xbutton2, "
            "hover_delay, hover_release_delay, hover_mode, hover_toggle, hover_toggle_delay, hover_toggle_release_delay, "
            "hover_repeat_interval, hover_toggle_repeat_interval（毫秒）, recenter_target，"
            "click_repeat（按住连点：{\"lclick\": {\"interval\": 80, \"press\": 30}}，毫秒，可用于 lclick / rclick / mclick / xbutton1 / xbutton2）。"
            "摇杆另有 activation（hover 鼠标进圈就工作 / hold 在圈里按住 activation_keys 才工作，如 \"mouse:left\"），用 update_button 的 fields 改。"
            "动作写法见 action_syntax",
            "additionalProperties": True}


def _obj(properties=None, required=()):
    return {"type": "object", "properties": properties or {}, "required": list(required), "additionalProperties": False}


def _add_button(a):
    result = CT.add_button(btn_type=a.get("type", "normal"), btn_name=a.get("name"), x=a.get("x", 0), y=a.get("y", 0),
                           w=a.get("w"), h=a.get("h"), stick_id=a.get("stick_id"), name=a.get("profile"))
    if result.get("ok") and a.get("bindings"):
        for field, value in a["bindings"].items():
            r = CT.set_button_binding(result["index"], field, value, name=a.get("profile"))
            if not r.get("ok"):
                return {**r, "note": "按键已添加，但这个绑定没设上"}
    return result


def _update_button(a):
    index, profile, done = a["index"], a.get("profile"), {}
    if a.get("name") is not None:
        done["name"] = CT.set_button_binding(index, "name", a["name"], name=profile)
    for field, value in (a.get("bindings") or {}).items():
        done[field] = CT.set_button_binding(index, field, value, name=profile)
    geometry = {k: a[k] for k in ("x", "y", "w", "h") if a.get(k) is not None}
    if geometry:
        done["geometry"] = CT.set_button_geometry(index, name=profile, **geometry)
    for field, value in (a.get("fields") or {}).items():
        done[field] = CT.set_element_field(index, field, value, name=profile)
    if not done:
        return {"ok": False, "error": "没有要改的内容"}
    failed = {k: v.get("error") for k, v in done.items() if not v.get("ok")}
    return {"ok": not failed, "index": index, "changed": [k for k in done if k not in failed], "errors": failed or None}


def _set_wheel(a):
    profile, done = a.get("profile"), []
    if a.get("visible") is not None:
        r = CT.set_param("wheel_visible", bool(a["visible"]), name=profile)
        if not r.get("ok"):
            return r
        done.append("visible")
    for sector in a.get("sectors") or []:
        index = sector.get("index")
        if sector.get("name") is not None:
            r = CT.set_wheel_sector(index, "name", sector["name"], name=profile)
            if not r.get("ok"):
                return r
        for field, value in (sector.get("bindings") or {}).items():
            r = CT.set_wheel_sector(index, field, value, name=profile)
            if not r.get("ok"):
                return r
        done.append(f"sector {index}")
    return {"ok": bool(done), "changed": done} if done else {"ok": False, "error": "没有要改的内容"}


def _update_voice(a):
    profile, index, done = a.get("profile"), a["index"], []
    for field in ("phrase", "keys", "action"):
        if a.get(field) is not None:
            r = CT.set_voice_command(index, field, a[field], name=profile)
            if not r.get("ok"):
                return r
            done.append(field)
    return {"ok": True, "index": index, "changed": done} if done else {"ok": False, "error": "没有要改的内容"}


VOICE_OFF = ('注意：这个方案的「运行时启用语音」是关的，进入运行模式时不会启动语音。用户要用语音的话，'
             '用 set_setting（key=voice_auto_start, value=true）打开，并告诉用户。')
VOICE_V2_IN_USE = ('注意：这个方案用的是语音V2，这里加的是旧版「语音」的指令，现在不会生效。'
                   '语音V2 请用 map_voice_phrases；或者用 set_voice_mode（mode=v1）改回旧版。')


def _with_voice_note(result, profile):
    """Old voice commands only work when the profile uses 语音 (v1) and starts voice on run — say so
    instead of failing silently."""
    if not result.get('ok'):
        return result
    c = cfg.load_profile(profile or cfg.get_active_profile_name())
    notes = []
    if c.get('voice_mode') == 'v2':
        result['voice_mode'] = 'v2'
        notes.append(VOICE_V2_IN_USE)
    if not c.get('voice_auto_start', True):
        result['run_enabled'] = False
        notes.append(VOICE_OFF)
    if notes:
        result['note'] = ' '.join(notes)
    return result


_V2_ITEM = {"phrase": {"type": "string", "description": "口令文字（或 list_voice_phrases 给的 id）。要短、彼此读音差别大"},
            "keys": {"type": "string", "description": "按键 / 组合键 / xmacro:宏名；cancel:last 松开上一个语音按住的键、"
                     "cancel:all 全部松开；recenter 或 recenter:<目标> 回中"},
            "action": {"type": "string", "enum": ["click", "press", "release", "auto"],
                       "description": "click 点一下 / press 按住 / release 松开 / auto 自动：短音点一下，长音按住"},
            "hold": {"type": "string", "enum": ["voice", "cancel", "time"],
                     "description": "auto 长音什么时候松开：voice 声音结束 / cancel 说取消口令才松开 / time 过 stop_s 秒"},
            "long": {"type": "string", "enum": ["press", "repeat"], "description": "auto 长音的效果：press 按住 / repeat 连击"},
            "repeat_ms": {"type": "integer", "description": "repeat 连击间隔，毫秒 50～1000"},
            "stop_s": {"type": "number", "description": "hold=time 时按多久，秒 0.5～10"},
            "click_ms": {"type": "integer", "description": "click / auto 短音每次按下多久，毫秒 30～1000"},
            "lang": {"type": "string", "enum": ["zh", "en"], "description": "口令语言；省略 = 当前录音语言"}}


def _map_voice(a):
    items = a["mappings"]
    if not items:
        return {"ok": False, "error": "mappings 是空列表"}
    if len(items) > BATCH_MAX:
        return {"ok": False, "error": f"一次最多 {BATCH_MAX} 句，请分几次"}
    for i, item in enumerate(items, 1):
        if not isinstance(item, dict):
            return {"ok": False, "error": f"第 {i} 项必须是对象"}
        problem = _check_object(_V2_ITEM, ["phrase", "keys"], item)
        if problem:
            return {"ok": False, "error": f"第 {i} 项：{problem}。这一批都没有改。"}
    return ct.map_voice_phrases(items, a.get("profile"))


def _batch_items(a, key, single, label):
    """Shared by add_buttons / add_voice_commands: check every item first, then add them all; if one
    fails halfway the profile goes back to how it was (one call = one undo step, all or nothing)."""
    items, profile = a[key], a.get("profile")
    if not items:
        return {"ok": False, "error": f"{key} 是空列表"}
    if len(items) > BATCH_MAX:
        return {"ok": False, "error": f"一次最多 {BATCH_MAX} 个，请分几次"}
    for i, item in enumerate(items, 1):
        problem = check_args(single, {**item, "profile": profile}) if isinstance(item, dict) else "每一项必须是对象"
        if problem:
            return {"ok": False, "error": f"第 {i} 个{label}：{problem}。这一批都没有添加。"}
    done = []
    for i, item in enumerate(items, 1):
        result = TOOLS[single][2]({**item, "profile": profile})
        if not result.get("ok"):
            ct.rollback_batch()
            return {"ok": False, "error": f"第 {i} 个{label}：{result.get('error') or result.get('note')}。这一批都没有添加。"}
        done.append(result)
    return {"ok": True, "profile": done[0].get("profile"), "count": len(done), "added": done}


def _add_buttons(a):
    result = _batch_items(a, "buttons", "add_button", "按键")
    if result.get("ok"):
        result["added"] = [{"index": r.get("index"), "name": (r.get("added") or {}).get("name")} for r in result["added"]]
    return result


def _add_voice_commands(a):
    result = _batch_items(a, "commands", "add_voice_command", "语音指令")
    if result.get("ok"):
        result["added"] = [{"index": r.get("index"), "phrase": (r.get("added") or {}).get("phrase")} for r in result["added"]]
        result = _with_voice_note(result, a.get("profile"))
    return result


def _switch_local(a):
    if a["name"] not in cfg.list_profiles():
        return {"ok": False, "error": f"没有这个方案: {a['name']}"}
    cfg.set_active_profile(a["name"])
    return {"ok": True, "active": a["name"], "note": "蛋挞没在运行；下次打开时使用这个方案"}


# name → (description, input schema, handler, writes-to-a-profile, needs the running app)
TOOLS = {
    "get_status": ("蛋挞是否在运行、当前模式（编辑 / 运行）、当前方案、屏幕大小，以及版本：蛋挞 version、"
                   "工具接口 mcp_api、蛋挞自带的技能 skill_version。先调用它了解情况。",
                   _obj(), None, False, False),
    "list_profiles": ("列出所有方案和当前方案。", _obj(), lambda a: CT.list_profiles(), False, False),
    "describe_profile": ("完整说明一个方案：所有按键（序号、类型、名字、位置、颜色、绑定）、中心轮盘、语音指令、宏、应用、"
                         "键盘辅助（映射 / 区域）、手柄辅助、摄像头辅助和外观参数。改之前先看它。",
                         _obj({"profile": PROFILE}), lambda a: ct.describe_profile(a.get("profile")), False, False),
    "get_profile_section": ("读取方案某一部分的原始 JSON，用于精确修改（例如先读 gamepad_mapping 再整体写回）。",
                            _obj({"section": {"type": "string", "enum": list(ct.SECTIONS)}, "profile": PROFILE}, ["section"]),
                            lambda a: ct.get_profile_section(a["section"], a.get("profile")), False, False),
    "action_syntax": ("动作写法说明：键盘、组合键、鼠标、手柄、宏、启动应用、回中，以及坐标系。", _obj(),
                      lambda a: {"ok": True, "text": ct.ACTION_SYNTAX}, False, False),
    "screenshot_layout": ("截取蛋挞按键层的画面（只画蛋挞自己的按键和轮盘，不拍游戏和桌面），用来对着画面调整位置。需要蛋挞正在运行。",
                          _obj(), None, False, True),
    "create_profile": ("新建方案：默认用出厂模板；blank=true 建空白方案；copy_from 复制已有方案。",
                       _obj({"name": {"type": "string"}, "copy_from": {"type": "string"}, "blank": {"type": "boolean"}}, ["name"]),
                       lambda a: ct.create_profile(a["name"], a.get("copy_from"), bool(a.get("blank"))), False, False),
    "switch_profile": ("切换到另一个方案（蛋挞在运行时立即生效）。", _obj({"name": {"type": "string"}}, ["name"]),
                       _switch_local, False, False),
    "add_button": ("在方案里加一个屏幕按键。type: normal 键盘键 / gp_button 手柄键 / center_band 回中带 / gp_stick 摇杆 / gp_wheel 方向盘。"
                   "x、y 是按键左上角，原点在屏幕中心；w、h 不填用默认（一格 = grid_size）。bindings 同时设好触发方式。",
                   _obj({"type": {"type": "string", "enum": ["normal", "gp_button", "center_band", "gp_stick", "gp_wheel"]},
                         "name": {"type": "string"}, "x": {"type": "number"}, "y": {"type": "number"},
                         "w": {"type": "number"}, "h": {"type": "number"},
                         "stick_id": {"type": "string", "enum": ["L", "R"]}, "bindings": BINDINGS, "profile": PROFILE},
                        ["type", "x", "y"]),
                   _add_button, True, False),
    "update_button": ("修改一个按键：名字、绑定、位置大小，或类型专有字段（fields，如摇杆 dead_zone、eight_way）。index 来自 describe_profile。",
                      _obj({"index": {"type": "integer"}, "name": {"type": "string"}, "bindings": BINDINGS,
                            "x": {"type": "number"}, "y": {"type": "number"}, "w": {"type": "number"}, "h": {"type": "number"},
                            "fields": {"type": "object", "additionalProperties": True}, "profile": PROFILE}, ["index"]),
                      _update_button, True, False),
    "move_button": ("按网格挪动一个按键：direction up/down/left/right，cells 格数。",
                    _obj({"index": {"type": "integer"}, "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                          "cells": {"type": "number"}, "profile": PROFILE}, ["index", "direction"]),
                    lambda a: CT.move_button(a["index"], a["direction"], a.get("cells", 1), name=a.get("profile")), True, False),
    "remove_button": ("删除一个按键。", _obj({"index": {"type": "integer"}, "profile": PROFILE}, ["index"]),
                      lambda a: CT.remove_button(a["index"], name=a.get("profile")), True, False),
    "set_wheel": ("中心轮盘：显示 / 隐藏，和各扇区（8 个，index 0-7）的名字与绑定。",
                  _obj({"visible": {"type": "boolean"},
                        "sectors": {"type": "array", "items": {"type": "object", "properties": {
                            "index": {"type": "integer", "minimum": 0, "maximum": 7}, "name": {"type": "string"}, "bindings": BINDINGS},
                            "required": ["index"]}}, "profile": PROFILE}),
                  _set_wheel, True, False),
    "add_voice_command": ("加一条语音指令：说出 phrase 就执行 keys。action: click 点一下 / press 按住 / release 松开。",
                          _obj({"phrase": {"type": "string"}, "keys": {"type": "string"},
                                "action": {"type": "string", "enum": ["click", "press", "release"]}, "profile": PROFILE},
                               ["phrase", "keys"]),
                          lambda a: _with_voice_note(CT.add_voice_command(a["phrase"], a["keys"], a.get("action", "click"),
                                                                          name=a.get("profile")), a.get("profile")), True, False),
    "update_voice_command": ("修改一条语音指令。", _obj({"index": {"type": "integer"}, "phrase": {"type": "string"}, "keys": {"type": "string"},
                                                     "action": {"type": "string", "enum": ["click", "press", "release"]}, "profile": PROFILE}, ["index"]),
                             _update_voice, True, False),
    "remove_voice_command": ("删除一条语音指令。", _obj({"index": {"type": "integer"}, "profile": PROFILE}, ["index"]),
                             lambda a: CT.remove_voice_command(a["index"], name=a.get("profile")), True, False),
    "list_voice_phrases": ("语音V2：这个方案用哪个语音版本、录音语言、语音库里的口令（当前录音语言）各配了什么、"
                           "待补录的口令，以及还缺什么（模组、开关）。配置语音V2 之前先看它。",
                           _obj({"profile": PROFILE}), lambda a: ct.voice2_overview(a.get("profile")), False, False),
    "set_voice_mode": ("选这个方案用哪个语音：v2 语音V2（推荐，用玩家自己的声音，口令要玩家录 3 遍）/ v1 语音（旧版，直接写文字）。"
                       "两边的设置都会保留。",
                       _obj({"mode": {"type": "string", "enum": ["v1", "v2"]}, "profile": PROFILE}, ["mode"]),
                       lambda a: ct.set_voice_mode(a["mode"], a.get("profile")), True, False),
    "map_voice_phrases": (f"语音V2：给口令配按键（一次最多 {BATCH_MAX} 句，整批算一次修改，有一项不对就整批不改）。"
                          "口令按文字或 id 找；语音库里还没有的口令会记成「待补录」，按键已经配好，玩家录完 3 遍就能用——"
                          "AI 不能替玩家录音，配完要告诉玩家去录（结果的 notes 里有步骤）。已配过的口令会被改成新的设置。",
                          _obj({"mappings": {"type": "array", "minItems": 1, "maxItems": BATCH_MAX,
                                             "items": {"type": "object", "properties": _V2_ITEM,
                                                       "required": ["phrase", "keys"], "additionalProperties": False}},
                                "profile": PROFILE}, ["mappings"]),
                          _map_voice, True, False),
    "unmap_voice_phrase": ("语音V2：清除一句口令在这个方案里的按键（口令和录音留在语音库，别的方案不受影响）。",
                           _obj({"phrase": {"type": "string", "description": "口令文字或 id"}, "profile": PROFILE}, ["phrase"]),
                           lambda a: ct.unmap_voice_phrase(a["phrase"], a.get("profile")), True, False),
    "add_macro": ("新建一个宏（按键序列），之后可以在任何绑定里用 xmacro:<宏名>。steps: [{type: key, key: \"w\", action: press|release|click} 或 {type: delay, ms: 100}]。",
                  _obj({"name": {"type": "string"}, "steps": {"type": "array", "items": {"type": "object", "additionalProperties": True}},
                        "profile": PROFILE}, ["name", "steps"]),
                  lambda a: CT.add_macro(a["name"], a["steps"], "xmacros", name=a.get("profile")), True, False),
    "remove_macro": ("删除一个宏。", _obj({"name": {"type": "string"}, "profile": PROFILE}, ["name"]),
                     lambda a: CT.remove_macro(a["name"], "xmacros", name=a.get("profile")), True, False),
    "add_app": ("登记一个可启动的应用（名字 + 快捷方式或程序路径），之后可用 app:<名字> 启动。",
                _obj({"name": {"type": "string"}, "path": {"type": "string"}, "profile": PROFILE}, ["name", "path"]),
                lambda a: CT.add_app(a["name"], a["path"], name=a.get("profile")), True, False),
    "remove_app": ("删除一个已登记的应用。", _obj({"index": {"type": "integer"}, "profile": PROFILE}, ["index"]),
                   lambda a: CT.remove_app(a["index"], name=a.get("profile")), True, False),
    "set_keyboard_assist": ("键盘辅助输入：开关、使用哪种（single 键盘映射 / zone 区域映射），以及整体替换映射列表或区域列表。"
                            "key_remaps: [{src, dst, mode: hold, enabled}]；key_zones: [{id, color, keys: [...], dst, mode}]。",
                            _obj({"enabled": {"type": "boolean"}, "mode": {"type": "string", "enum": ["single", "zone"]},
                                  "key_remaps": {"type": "array", "items": {"type": "object", "additionalProperties": True}},
                                  "key_zones": {"type": "array", "items": {"type": "object", "additionalProperties": True}},
                                  "profile": PROFILE}),
                            lambda a: ct.set_keyboard_assist(a.get("enabled"), a.get("mode"), a.get("key_remaps"), a.get("key_zones"), a.get("profile")),
                            True, False),
    "set_gamepad_assist": ("手柄辅助输入：整体写入 gamepad_mapping（先用 get_profile_section 读出来改，再写回）。" + ct.GAMEPAD_FORMAT,
                           _obj({"config": {"type": "object", "additionalProperties": True}, "profile": PROFILE}, ["config"]),
                           lambda a: ct.set_gamepad_assist(a["config"], a.get("profile")), True, False),
    "set_camera_assist": ("摄像头辅助：整体写入 camera_assist（enabled、mode: combo 复合操作 / always 一直响应、hands.left / right 的用途和按键）。"
                          "先用 get_profile_section 读出来改，再写回。" + ct.CAMERA_FORMAT,
                          _obj({"config": {"type": "object", "additionalProperties": True}, "profile": PROFILE}, ["config"]),
                          lambda a: ct.set_camera_assist(a["config"], a.get("profile")), True, False),
    "set_setting": ("改方案的一个参数，例如 transparency（0-1）、scene_scale、grid_size、wheel_style.color、button_colors.keyboard。"
                    "字典参数可用点路径只改一项。",
                    _obj({"key": {"type": "string"}, "value": {}, "profile": PROFILE}, ["key", "value"]),
                    lambda a: CT.set_param(a["key"], a["value"], name=a.get("profile")), True, False),
    "reset_setting": ("把一个参数恢复成出厂默认（和设置里的「重置」相同）。",
                      _obj({"key": {"type": "string"}, "profile": PROFILE}, ["key"]),
                      lambda a: CT.reset_param(a["key"], name=a.get("profile")), True, False),
    "recent_changes": ("最近通过这些工具做的修改（可撤销的记录）。",
                       _obj({"limit": {"type": "integer", "minimum": 1, "maximum": 50}}),
                       lambda a: ct.recent_changes(a.get("limit", 10)), False, False),
    "undo_last_change": ("撤销最近一次修改：把那个方案恢复成修改前的样子。", _obj(), lambda a: ct.undo_last_change(), False, False),
    "launch_app": ("打开蛋挞。已经在运行就只把它放到最上层，不会开第二个。先告诉用户：" + UAC_NOTE
                   + "最多等 30 秒蛋挞准备好。", _obj(), lambda a: mcp_window.launch(a), False, False),
    "show_window": ("把蛋挞放到所有窗口的最上层；最小化了就恢复。不会抢走游戏的键盘焦点。需要蛋挞正在运行（没运行就用 launch_app）。",
                    _obj(), None, False, True),
    "minimize_window": ("把蛋挞最小化到任务栏（和工具栏上的最小化按钮一样）。用户正在玩时先问一声。需要蛋挞正在运行。",
                        _obj(), None, False, True),
}


def _insert_after(after: str, name: str, spec):
    """Keep related tools next to each other in tools/list."""
    global TOOLS
    items = list(TOOLS.items())
    at = [k for k, _ in items].index(after) + 1
    TOOLS = dict(items[:at] + [(name, spec)] + items[at:])


def _items_of(single: str) -> dict:
    props = {k: v for k, v in TOOLS[single][1]["properties"].items() if k != "profile"}
    return {"type": "object", "properties": props, "required": TOOLS[single][1]["required"], "additionalProperties": False}


_insert_after("add_button", "add_buttons", (
    f"一次添加多个屏幕按键（最多 {BATCH_MAX} 个），每一项和 add_button 的参数一样。整批算一次修改，undo_last_change 一步撤回；"
    "有一项不对就整批不添加，并说明是第几项。布置新方案时优先用它。",
    _obj({"buttons": {"type": "array", "items": _items_of("add_button"), "minItems": 1, "maxItems": BATCH_MAX},
          "profile": PROFILE}, ["buttons"]),
    _add_buttons, True, False))
_insert_after("add_voice_command", "add_voice_commands", (
    f"一次添加多条语音指令（最多 {BATCH_MAX} 条），每一项和 add_voice_command 的参数一样。整批算一次修改，一步撤回；"
    "有一项不对就整批不添加。要加好几条时优先用它。",
    _obj({"commands": {"type": "array", "items": _items_of("add_voice_command"), "minItems": 1, "maxItems": BATCH_MAX},
          "profile": PROFILE}, ["commands"]),
    _add_voice_commands, True, False))


def versions() -> dict:
    """Shown in get_status (running or not)."""
    from core import mcp_skills
    from core.constants import APP_VERSION
    try:
        skill = mcp_skills.version()
    except Exception:
        skill = None
    return {'version': APP_VERSION, 'mcp_api': MCP_API, 'skill_version': skill}


_TYPES = {'integer': ('整数', lambda v: isinstance(v, int) and not isinstance(v, bool)),
          'number': ('数字', lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)),
          'string': ('文字', lambda v: isinstance(v, str)),
          'boolean': ('true / false', lambda v: isinstance(v, bool)),
          'array': ('列表', lambda v: isinstance(v, list)),
          'object': ('对象', lambda v: isinstance(v, dict))}


def _check_object(props: dict, required, args: dict) -> str:
    """'' when a flat object fits these properties (missing / unknown / type / enum)."""
    missing = [k for k in required if args.get(k) is None]
    if missing:
        return f'缺少参数：{"、".join(missing)}'
    unknown = [k for k in args if k not in props]
    if unknown:
        return f'不认识的参数：{"、".join(unknown)}（可用：{"、".join(props)}）'
    for key, value in args.items():
        spec = props.get(key) or {}
        kind = spec.get('type')
        if value is None:
            continue
        if isinstance(kind, str) and kind in _TYPES and not _TYPES[kind][1](value):
            return f'参数 {key} 应该是{_TYPES[kind][0]}，收到的是 {json.dumps(value, ensure_ascii=False)[:40]}'
        if 'enum' in spec and value not in spec['enum']:
            return f'参数 {key} 只能是：{"、".join(map(str, spec["enum"]))}'
    return ''


def check_args(name: str, args) -> str:
    """'' when the arguments fit the tool's schema (top level), else a message an AI can act on."""
    schema = TOOLS[name][1]
    if not isinstance(args, dict):
        return '参数必须是一个对象（JSON object）'
    props = schema.get('properties', {})
    missing = [k for k in schema.get('required', []) if args.get(k) is None]
    if missing:
        return f'缺少参数：{"、".join(missing)}'
    if schema.get('additionalProperties') is False:
        unknown = [k for k in args if k not in props]
        if unknown:
            return f'不认识的参数：{"、".join(unknown)}（这个工具可用：{"、".join(props) or "无参数"}）'
    for key, value in args.items():
        spec = props.get(key) or {}
        if value is None:
            continue
        kind = spec.get('type')
        if isinstance(kind, str) and kind in _TYPES and not _TYPES[kind][1](value):
            return f'参数 {key} 应该是{_TYPES[kind][0]}，收到的是 {json.dumps(value, ensure_ascii=False)[:40]}'
        if 'enum' in spec and value not in spec['enum']:
            return f'参数 {key} 只能是：{"、".join(map(str, spec["enum"]))}'
    if isinstance(args.get('profile'), str) and args['profile'] not in cfg.list_profiles():
        return f'没有这个方案：{args["profile"]}（用 list_profiles 查看全部方案）'
    return ''


def tool_list() -> list[dict]:
    return [{"name": name, "description": spec[0], "inputSchema": spec[1]} for name, spec in TOOLS.items()]


def writes(name: str) -> bool:
    return bool(TOOLS.get(name, (None,) * 5)[3])


def needs_app(name: str) -> bool:
    return bool(TOOLS.get(name, (None,) * 5)[4])


LABELS = {
    "add_button": "添加按键", "add_buttons": "添加按键", "add_voice_commands": "添加语音指令", "update_button": "修改按键", "move_button": "挪动按键", "remove_button": "删除按键",
    "set_wheel": "设置轮盘", "add_voice_command": "添加语音指令", "update_voice_command": "修改语音指令",
    "remove_voice_command": "删除语音指令", "set_voice_mode": "切换语音版本", "map_voice_phrases": "配置语音V2 口令",
    "unmap_voice_phrase": "清除语音V2 口令", "add_macro": "新建宏", "remove_macro": "删除宏", "add_app": "登记应用",
    "remove_app": "删除应用", "set_keyboard_assist": "设置键盘辅助", "set_gamepad_assist": "设置手柄辅助",
    "set_camera_assist": "设置摄像头辅助", "set_setting": "修改参数", "reset_setting": "恢复默认参数",
}


def describe_call(name: str, args: dict) -> str:
    """Short human line for the undo history: 「修改按键 #0：x、y、w、h」, 「添加语音指令「大招」→ q」."""
    label = LABELS.get(name, name)
    a = {k: v for k, v in (args or {}).items() if k != "profile"}
    for key, field in (("buttons", "name"), ("commands", "phrase"), ("mappings", "phrase")):
        if isinstance(a.get(key), list):
            names = [str(i.get(field)) for i in a[key] if isinstance(i, dict) and i.get(field)]
            return f"{label} ×{len(a[key])}" + (f"：{'、'.join(names)[:60]}" if names else "")
    if "index" in a:
        label += f" #{a.pop('index')}"
    for key in ("name", "phrase", "key"):
        if isinstance(a.get(key), str):
            label += f"「{a.pop(key)[:20]}」"
            break
    if name == "set_setting" and "value" in a:
        label += f" = {json.dumps(a.pop('value'), ensure_ascii=False)[:30]}"
    elif isinstance(a.get("keys"), str):
        label += f" → {a.pop('keys')[:20]}"
    rest = [k for k in a if k not in ("bindings", "fields", "sectors", "steps")] + \
           [f"{k}.{f}" for k in ("bindings", "fields") if isinstance(a.get(k), dict) for f in a[k]]
    return label + (f"：{'、'.join(rest)[:60]}" if rest else "")


def target_profile(args: dict) -> str:
    return (args or {}).get("profile") or cfg.get_active_profile_name()


def run_tool(name: str, args: dict | None) -> dict:
    """Run one tool here (files on disk). One backup per call for tools that write."""
    args = dict(args or {})
    spec = TOOLS.get(name)
    if spec is None:
        return {"ok": False, "error": f"没有这个工具: {name}"}
    problem = check_args(name, args)
    if problem:
        return {"ok": False, "error": problem}
    handler = spec[2]
    if handler is None:
        return {"ok": False, "error": "这个工具需要蛋挞正在运行"}
    try:
        if not spec[3]:
            return handler(args)
        profile = target_profile(args)
        if profile not in cfg.list_profiles():
            return {"ok": False, "error": f"没有这个方案: {profile}"}
        ct.begin_batch(profile, describe_call(name, args))
        try:
            return handler(args)
        finally:
            ct.end_batch()
    except PermissionError:
        # TEGG Touch installed where only administrators may write (it runs elevated itself)
        return {"ok": False, "error": "没有权限修改蛋挞的方案文件（蛋挞可能装在需要管理员权限的文件夹里）。"
                                      "请先打开蛋挞，再让 AI 修改：打开时由蛋挞自己写入。"}
