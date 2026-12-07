"""
TEGG Touch - core/config_tools.py
Programmatic, validated editing of TEGG Touch profiles — the tool layer behind the user-facing
MCP server (core/mcp_server.py) and, inside the running app, core/mcp_bridge.py.

Ported from the in-app assistant's ConfigTools (branch feature/agent-integration, agent/tool_layer.py)
without the input-execution half: agents may read and change settings, never press keys for the user.

Every write goes through _save(): the profile file is copied to settings/mcp_history first
(undo_last_change restores it), then written atomically by core.config_manager.
Coordinates: origin at the screen centre, x < 0 left / x > 0 right, y < 0 up / y > 0 down.
"""

from __future__ import annotations

import copy
import inspect
import json
import logging
import os
import shutil
import time

from core import button_theme
from core.constants import (DEFAULT_WHEEL_STYLE, DEFAULT_CURSOR_STYLES,
                            DEFAULT_BALL_STYLES, DEFAULT_CURSOR_SHAPE)
from core import config_manager as cfg

logger = logging.getLogger(__name__)

# save_config_to_file 接受的顶层参数白名单 (从签名推导, 去掉 filepath / buttons)
_PARAM_FIELDS = frozenset(
    name for name, p in inspect.signature(cfg.save_config_to_file).parameters.items()
    if p.kind == inspect.Parameter.KEYWORD_ONLY and name != "buttons"
)

HISTORY_KEEP = 50


def history_dir() -> str:
    return os.path.join(os.path.dirname(cfg.HOTKEYS_FILE), 'mcp_history')


_batch = {"active": False, "profile": None, "backup": None}


def _backup(name: str, what: str | None = None):
    """Copy the profile file into settings/mcp_history (what undo restores); returns the copy's path."""
    path = cfg._profile_path(name)
    if not os.path.isfile(path):
        return None
    folder = history_dir()
    os.makedirs(folder, exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S') + f'-{int(time.time() * 1000) % 1000:03d}'
    safe = ''.join(ch if ch.isalnum() or ch in '-_' else '_' for ch in name)[:40]
    backup = os.path.join(folder, f'{stamp}__{safe}.json')
    shutil.copy2(path, backup)
    with open(backup + '.meta', 'w', encoding='utf-8') as f:
        json.dump({'profile': name, 'what': what}, f, ensure_ascii=False)
    entries = sorted(e for e in os.listdir(folder) if e.endswith('.json'))
    for old in entries[:-HISTORY_KEEP]:
        for suffix in ('', '.meta'):
            try:
                os.remove(os.path.join(folder, old + suffix))
            except OSError:
                pass
    return backup


def begin_batch(profile: str, what: str | None = None):
    """One backup for a whole tool call (several saves inside it undo together). Loading first lets
    config_manager's on-load migration rewrite the file before the copy, so an unchanged call
    compares equal and leaves no undo entry. `what` (e.g. 「修改按键 #0：x、y、w、h」) is shown in
    recent_changes so an agent or the user can tell which step an undo takes back."""
    try:
        cfg.load_profile(profile)
    except Exception:
        logger.debug('pre-load before backup failed', exc_info=True)
    _batch.update(active=True, profile=profile, backup=_backup(profile, what))


def rollback_batch():
    """Put the profile back as it was at begin_batch (a batch tool failed halfway: all or nothing)."""
    backup, profile = _batch["backup"], _batch["profile"]
    if backup and os.path.isfile(backup):
        shutil.copy2(backup, cfg._profile_path(profile))


def end_batch():
    """Drop the backup if the call changed nothing."""
    backup, profile = _batch["backup"], _batch["profile"]
    _batch.update(active=False, profile=None, backup=None)
    if backup and os.path.isfile(backup):
        try:
            with open(backup, 'rb') as a, open(cfg._profile_path(profile), 'rb') as b:
                same = a.read() == b.read()
        except OSError:
            same = False
        if same:
            for suffix in ('', '.meta'):
                try:
                    os.remove(backup + suffix)
                except OSError:
                    pass


def _save(name: str, c: dict):
    """Save (atomic); outside a batch, back up first so undo can restore it."""
    if not (_batch["active"] and _batch["profile"] == name):
        _backup(name)
    return cfg.save_profile(name, c)


# 模型经 tool_use 常把数字/布尔当字符串传 (value schema 无类型约束), 会污染
# profile 里的标量参数 (如 transparency 变成 '0.42' 字符串, setWindowOpacity 崩)。
_TRUE_STRS = {"true", "1", "yes", "on", "是", "开"}
_FALSE_STRS = {"false", "0", "no", "off", "否", "关"}


def _coerce_to_type(value, ref):
    """把 value 转成参考值 ref 的类型 (bool/int/float)。转不动就原样返回。

    ref 为已存在的旧值; None (未设置过) 时无从推断类型, 保持原样。
    bool 要在 int 前判 (bool 是 int 子类)。
    """
    if ref is None or type(value) is type(ref):
        return value
    try:
        if isinstance(ref, (dict, list)):
            # 模型常把字典/列表值当 JSON 字符串传 (如 wheel_style='{\"color\":\"#FF8C00\"}')
            if isinstance(value, str):
                parsed = json.loads(value)
                return parsed if isinstance(parsed, type(ref)) else value
            return value
        if isinstance(ref, bool):
            if isinstance(value, str):
                s = value.strip().lower()
                if s in _TRUE_STRS:
                    return True
                if s in _FALSE_STRS:
                    return False
                return value  # 无法判定, 保留原值给上层/模型看到
            return bool(value)
        if isinstance(ref, int):
            return int(value)
        if isinstance(ref, float):
            return float(value)
    except (TypeError, ValueError):
        return value
    return value



# 按钮上允许 agent 改写的绑定字段 (白名单)
_BUTTON_BINDING_FIELDS = {
    "hover", "lclick", "rclick", "mclick", "wheelup", "wheeldown",
    "xbutton1", "xbutton2", "hover_delay", "hover_release_delay",
    "hover_mode", "hover_toggle", "recenter_target",
    "hover_repeat_interval", "hover_toggle_delay", "hover_toggle_release_delay", "hover_toggle_repeat_interval",
}

# 按钮上允许 agent 改写的全部字段 = 绑定字段 + 元信息 (如按钮显示名)。
# name 不是"绑定"但用户常要改, 复用 set_button_binding 通道 (省一个工具)。
_BUTTON_WRITABLE_FIELDS = _BUTTON_BINDING_FIELDS | {"name"}

# 元素类型 → 人类可读标签 (用户常按类型描述: "摇杆" "回中带")
_TYPE_LABELS = {
    "normal": "普通键", "center_band": "回中带", "gp_button": "手柄键",
    "gp_stick": "摇杆", "gp_wheel": "手柄方向盘",
    "wheel_sector": "轮盘扇区", "wheel_center_ring": "轮盘中心环",
    "wheel_inner_ring": "轮盘内环",
}

# 颜色不存在按钮数据里 (每个按钮 color/bg_color 常为 null), 而是按类型走 button_theme
# 这个"单一色源": keyboard 组=普通键/中心轮盘, gamepad 组=手柄键+摇杆, center_band 组=回中带,
# 方向盘(gp_wheel)单列, 取 wheel_style.color。这里直接复用 button_theme, 不再自造映射,
# 否则会像先前那样把蓝色方向盘误判成 gamepad 色。


def _element_color_hex(btype: str | None, button_colors: dict | None,
                       wheel_style: dict | None) -> str:
    """按元素类型解析其"代表色"(=用户眼里的描边/边框色), 与渲染完全一致。"""
    if btype == "gp_wheel":
        base = (wheel_style or {}).get("color") or button_theme.DEFAULT_WHEEL_BASE
        return button_theme.derive_shades(base)["border"]
    if btype and btype.startswith("gp"):      # gp_button / gp_stick
        group = "gamepad"
    elif btype == "center_band":
        group = "center_band"
    else:                                     # normal / 其它
        group = "keyboard"
    return button_theme.derive_family(group, (button_colors or {}).get(group))["border"]


def _color_name_from_hex(h) -> str | None:
    """#RRGGBB → 中文粗略色名 (走 HSL, 兼容用户自定义 button_colors)。"""
    if not isinstance(h, str):
        return None
    s = h.lstrip("#")
    if len(s) != 6:
        return None
    try:
        r, g, b = (int(s[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return None
    mx, mn = max(r, g, b), min(r, g, b)
    d = mx - mn
    lightness = (mx + mn) / 2
    if lightness < 0.12:
        return "黑"
    if d < 0.08:
        return "白" if lightness > 0.9 else "灰"
    if mx == r:
        hue = ((g - b) / d) % 6
    elif mx == g:
        hue = (b - r) / d + 2
    else:
        hue = (r - g) / d + 4
    hue *= 60
    for lim, name in ((12, "红"), (40, "橙"), (70, "黄"), (160, "绿"),
                      (195, "青"), (255, "蓝"), (300, "紫"), (345, "玫红")):
        if hue < lim:
            return name
    return "红"


def _screen_wh(geometry, default=(1920, 1080)) -> tuple[int, int]:
    """从 'WxH+X+Y' 解析屏幕宽高 (方位判断的参考系)。"""
    try:
        wh = str(geometry).split("+")[0].split("x")
        return int(wh[0]), int(wh[1])
    except (ValueError, AttributeError, IndexError):
        return default


def _region_label(cx: float, cy: float, sw: int, sh: int) -> str:
    """元素中心坐标 → 九宫格方位标签。坐标系原点=屏幕中心, y 越大越靠下。

    校准基准 (用户实测): 玫红手柄键中心约 (-1700,-750) 在屏幕左上 → 本函数返回"左上"。
    阈值用屏幕三分之一; 超出屏幕边缘的坐标仍归到最靠近的边 (不裁剪)。
    """
    hx = cx / (sw / 2) if sw else 0
    hy = cy / (sh / 2) if sh else 0
    col = "左" if hx < -1 / 3 else ("右" if hx > 1 / 3 else "中")
    row = "上" if hy < -1 / 3 else ("下" if hy > 1 / 3 else "中")
    table = {
        ("左", "上"): "左上", ("中", "上"): "正上", ("右", "上"): "右上",
        ("左", "中"): "正左", ("中", "中"): "居中", ("右", "中"): "正右",
        ("左", "下"): "左下", ("中", "下"): "正下", ("右", "下"): "右下",
    }
    return table[(col, row)]


# ── list 型配置的元素级编辑约束 ──
_VOICE_FIELDS = {"phrase", "keys", "action"}           # 语音命令可改字段
_ACTIONS = {"click", "press", "release"}               # action 合法取值
_MACRO_POOLS = {"xmacros", "macros", "gp_macros"}      # 三个宏池 (推荐 xmacros 统一池)
_WHEEL_SECTOR_COUNT = 8                                 # 轮盘扇区固定 8 个 (只改不增删)
# 可由 agent 新增的按钮类型 (共用 ButtonData schema); gp_stick/gp_wheel 数据模型特殊/单例,
# 新增交给 UI, 这里只允许删除。
_ADDABLE_BTN_TYPES = {"normal", "gp_button", "center_band"}
_BTN_TYPE_DEFAULT_NAME = {"normal": "按钮", "gp_button": "手柄键", "center_band": "回中带"}

# 移动方向 → (dx, dy) 单位向量; 坐标系 y<0 为上 (与屏幕一致)
_MOVE_DIRS = {
    "up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0),
    "上": (0, -1), "下": (0, 1), "左": (-1, 0), "右": (1, 0),
}

# 元素的结构字段: 有专用工具(几何)或不可改, set_element_field 不碰
_ELEMENT_STRUCTURAL = {"x", "y", "w", "h", "type"}


# "重置为默认"的默认源 —— 与 UI 各重置按钮用的是**同一份权威常量**, 不另算默认:
#   _on_wheel_reset→DEFAULT_WHEEL_STYLE, _on_bc_reset→DEFAULT_BUTTON_COLORS,
#   _on_arrow_reset→DEFAULT_CURSOR_STYLES, _on_ball_reset→DEFAULT_BALL_STYLES。
# 其余普通参数的默认取自 default_profile 模板。
_RESET_DEFAULTS = {
    "wheel_style": lambda: dict(DEFAULT_WHEEL_STYLE),
    "button_colors": lambda: dict(button_theme.DEFAULT_BUTTON_COLORS),
    "cursor_styles": lambda: {k: dict(v) for k, v in DEFAULT_CURSOR_STYLES.items()},
    "ball_styles": lambda: {k: dict(v) for k, v in DEFAULT_BALL_STYLES.items()},
    "cursor_shape": lambda: DEFAULT_CURSOR_SHAPE,
}


def _default_for_top(top: str):
    """取顶层键的出厂默认: 优先专用常量源, 否则查默认 profile 模板。返回 (found, value)。"""
    if top in _RESET_DEFAULTS:
        return True, _RESET_DEFAULTS[top]()
    try:
        tmpl = cfg._load_default_template()
    except Exception:
        tmpl = {}
    if isinstance(tmpl, dict) and top in tmpl:
        return True, copy.deepcopy(tmpl[top])
    return False, None


def _norm_macro_step(step: dict) -> dict:
    """规范化一个宏步骤: {type:'delay', ms} 或 {type:'key', key, action}。"""
    if not isinstance(step, dict):
        raise ValueError(f"步骤须为对象: {step!r}")
    if step.get("type") == "delay":
        return {"type": "delay", "ms": int(step.get("ms", 100))}
    key = step.get("key") or step.get("keys") or ""
    if not key:
        raise ValueError(f"指令步骤缺 key: {step!r}")
    action = step.get("action", "click")
    if action not in _ACTIONS:
        raise ValueError(f"非法 action: {action}")
    return {"type": step.get("type", "key"), "key": key, "action": action}


class ConfigTools:
    """程序化读写蛋挞配置。全部走 config_manager 公开 API, 原子写有保证。"""

    @staticmethod
    def list_profiles() -> dict:
        return {"active": cfg.get_active_profile_name(),
                "profiles": cfg.list_profiles()}

    @staticmethod
    def _resolve_name(name: str | None) -> str:
        return name or cfg.get_active_profile_name()

    @staticmethod
    def read_profile(name: str | None = None) -> dict:
        """读取完整 profile dict (含默认值填充)。"""
        return cfg.load_profile(ConfigTools._resolve_name(name))

    @staticmethod
    def summarize_profile(name: str | None = None) -> dict:
        """给 agent 看的全量摘要: 每个元素的 类型/名字/方位/颜色/坐标/所有非空字段,
        加全部顶层参数、语音、轮盘、宏、应用。目标是让配置助手感知 profile 里的全部数据
        (需要更原始的完整 dict 时用 read_profile)。
        """
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        sw, sh = _screen_wh(c.get("geometry"))
        bcolors = c.get("button_colors") or {}
        wstyle = c.get("wheel_style") or {}

        promoted = {"x", "y", "w", "h", "type", "name"}
        elements = []
        for i, b in enumerate(c.get("buttons", [])):
            x, y = b.get("x") or 0, b.get("y") or 0
            w, h = b.get("w") or 0, b.get("h") or 0
            btype = b.get("type", "normal")
            hexc = _element_color_hex(btype, bcolors, wstyle)
            # 其余所有非空字段全暴露 (绑定 + 各类型专有参数), 不再挑挑拣拣
            fields = {k: v for k, v in b.items()
                      if k not in promoted and v not in (None, "")}
            elements.append({
                "index": i,
                "type": btype,
                "type_label": _TYPE_LABELS.get(btype, btype),
                "name": b.get("name", ""),
                "region": _region_label(x + w / 2, y + h / 2, sw, sh),
                "color": {"name": _color_name_from_hex(hexc), "hex": hexc},
                "pos": {"x": x, "y": y, "w": w, "h": h},
                "fields": fields,
            })

        # 全部顶层标量参数 (transparency / voice_* / wheel_* / sim_mode ...); geometry
        # 已拆进 screen, 列表/字典类另行结构化, 故这里只收标量。
        params = {k: v for k, v in c.items()
                  if not isinstance(v, (list, dict)) and k != "geometry"}
        voice = [{"phrase": v.get("phrase"), "keys": v.get("keys"),
                  "action": v.get("action")} for v in c.get("voice_commands", [])]
        return {
            "profile": name,
            "screen": {"w": sw, "h": sh,
                       "note": "坐标系原点=屏幕中心; x<0 左 / x>0 右; y<0 上 / y>0 下 (y 越大越靠下)"},
            "button_count": len(elements),
            "buttons": elements,
            "params": params,
            "button_colors": bcolors,
            "voice_enabled": c.get("voice_enabled"),
            "voice_commands": voice,
            "wheel": {
                "visible": c.get("wheel_visible"), "mode": c.get("wheel_mode"),
                "enlarged": c.get("wheel_enlarged"),
                "sector_count": len(c.get("wheel_sectors") or []),
                "sectors": [
                    {"index": i, "name": s.get("name", ""), "angle": s.get("angle"),
                     "bindings": {k: v for k, v in s.items()
                                  if k not in ("name", "angle") and v not in (None, "", 0, "trigger")}}
                    for i, s in enumerate(c.get("wheel_sectors") or [])
                ],
                "center_ring": c.get("wheel_center_ring"),
                "color": wstyle.get("color"),   # 方向盘颜色 (独立于 button_colors)
            },
            # 宏: 展开 name + steps (三个池; xmacros 为统一池)
            "xmacros": c.get("xmacros", []),
            "macros": c.get("macros", []),
            "gp_macros": c.get("gp_macros", []),
            "apps": [{"name": a.get("name"), "path": a.get("path")}
                     for a in c.get("apps", [])],
        }

    @staticmethod
    def set_button_binding(button_index: int, field: str, value: str,
                           name: str | None = None) -> dict:
        """改写某个按钮的一个字段 (绑定 / 名字) 并保存。返回 before/after。"""
        if field not in _BUTTON_WRITABLE_FIELDS:
            return {"ok": False, "error": f"不允许的字段: {field}",
                    "allowed": sorted(_BUTTON_WRITABLE_FIELDS)}
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        buttons = c.get("buttons", [])
        if not (0 <= button_index < len(buttons)):
            return {"ok": False, "error": f"button_index 越界: {button_index} (共 {len(buttons)} 个)"}
        before = buttons[button_index].get(field)
        value = _coerce_to_type(value, before)  # hover_delay(int)/hover_toggle(bool) 防字符串污染
        buttons[button_index][field] = value
        _save(name, c)
        return {"ok": True, "profile": name, "button_index": button_index,
                "field": field, "before": before, "after": value}

    @staticmethod
    def set_param(key: str, value, name: str | None = None) -> dict:
        """改写 profile 顶层参数并保存。

        - 标量参数: key='transparency', value=0.5
        - 嵌套标量 (dict 里的一项, 推荐用点路径): key='wheel_style.color', value='#FF8C00'
          → 只改该项, 保留 dict 其它键。
        - 整个 dict 参数: key='wheel_style', value={...} 会与旧 dict **合并** (不覆盖其它键)。
        值的类型按旧值自动纠正 (数字/布尔/字典 JSON 字符串都会被还原成正确类型)。
        """
        top = key.split(".", 1)[0]
        if top not in _PARAM_FIELDS:
            return {"ok": False, "error": f"不允许的参数: {top}",
                    "allowed": sorted(_PARAM_FIELDS)}
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)

        # ── 点路径: 改 dict 里的一个嵌套项 (如 wheel_style.color) ──
        if "." in key:
            parts = key.split(".")
            container = c
            for p in parts[:-1]:
                nxt = container.get(p)
                if not isinstance(nxt, dict):
                    nxt = {}
                    container[p] = nxt
                container = nxt
            leaf = parts[-1]
            before = container.get(leaf)
            value = _coerce_to_type(value, before)
            container[leaf] = value
            _save(name, c)
            return {"ok": True, "profile": name, "key": key,
                    "before": before, "after": value}

        # ── 顶层参数 ──
        before = c.get(key)
        value = _coerce_to_type(value, before)  # 数字/布尔/JSON字符串 → 正确类型
        # dict 参数 (wheel_style / button_colors ...) 合并而非整体覆盖, 避免丢兄弟键
        if isinstance(before, dict) and isinstance(value, dict):
            value = {**before, **value}
        c[key] = value
        _save(name, c)
        return {"ok": True, "profile": name, "key": key,
                "before": before, "after": value}

    @staticmethod
    def reset_param(key: str, name: str | None = None) -> dict:
        """把某参数重置为出厂默认 (等价于面板里的"重置"按钮, 用同一份默认常量)。
        支持点路径: key='wheel_style.color' 重置方向盘颜色回默认蓝; key='button_colors'
        重置全部配色组; key='transparency' 回默认。用户说"重置/恢复默认"时用它。
        """
        top = key.split(".", 1)[0]
        found, default_top = _default_for_top(top)
        if not found:
            return {"ok": False, "error": f"该参数无已知默认值, 无法重置: {top}"}
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)

        if "." in key:
            parts = key.split(".")
            d = default_top                       # 在默认值里定位 leaf
            for p in parts[1:]:
                if not isinstance(d, dict) or p not in d:
                    return {"ok": False, "error": f"默认值里没有此项: {key}"}
                d = d[p]
            container = c                          # 在 profile 里定位并写入
            for p in parts[:-1]:
                nxt = container.get(p)
                if not isinstance(nxt, dict):
                    nxt = {}
                    container[p] = nxt
                container = nxt
            leaf = parts[-1]
            before, after = container.get(leaf), d
            container[leaf] = d
        else:
            before, after = c.get(top), default_top   # 整项替换回默认 (不合并)
            c[top] = default_top

        _save(name, c)
        return {"ok": True, "profile": name, "key": key,
                "before": before, "after": after, "reset_to_default": True}

    # ════════════════════════════════════════════════════════════
    # list 型配置的元素级编辑 (语音命令 / 轮盘扇区 / 宏 / 应用 / 按钮)
    # ════════════════════════════════════════════════════════════

    # ── 语音命令 ──
    @staticmethod
    def add_voice_command(phrase: str, keys: str, action: str = "click",
                          name: str | None = None) -> dict:
        """新增一条语音命令 (短语→按键)。"""
        if action not in _ACTIONS:
            return {"ok": False, "error": f"action 须为 {sorted(_ACTIONS)}"}
        if not (phrase or "").strip():
            return {"ok": False, "error": "phrase 不能为空"}
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        cmds = c.setdefault("voice_commands", [])
        item = {"phrase": phrase, "keys": keys or "", "action": action}
        cmds.append(item)
        _save(name, c)
        return {"ok": True, "profile": name, "index": len(cmds) - 1, "added": item}

    @staticmethod
    def remove_voice_command(index: int, name: str | None = None) -> dict:
        """按 index 删除一条语音命令。"""
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        cmds = c.get("voice_commands", [])
        if not (0 <= index < len(cmds)):
            return {"ok": False, "error": f"index 越界: {index} (共 {len(cmds)} 条)"}
        removed = cmds.pop(index)
        _save(name, c)
        return {"ok": True, "profile": name, "removed": removed}

    @staticmethod
    def set_voice_command(index: int, field: str, value, name: str | None = None) -> dict:
        """改某条语音命令的一个字段 (phrase/keys/action)。"""
        if field not in _VOICE_FIELDS:
            return {"ok": False, "error": f"不允许的字段: {field}",
                    "allowed": sorted(_VOICE_FIELDS)}
        if field == "action" and value not in _ACTIONS:
            return {"ok": False, "error": f"action 须为 {sorted(_ACTIONS)}"}
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        cmds = c.get("voice_commands", [])
        if not (0 <= index < len(cmds)):
            return {"ok": False, "error": f"index 越界: {index} (共 {len(cmds)} 条)"}
        before = cmds[index].get(field)
        cmds[index][field] = value
        _save(name, c)
        return {"ok": True, "profile": name, "index": index,
                "field": field, "before": before, "after": value}

    # ── 轮盘扇区 (固定 8 个, 只改绑定) ──
    @staticmethod
    def set_wheel_sector(index: int, field: str, value, name: str | None = None) -> dict:
        """改某个轮盘扇区的一个绑定/名字字段 (扇区数量固定, 不可增删)。"""
        if field not in _BUTTON_WRITABLE_FIELDS:
            return {"ok": False, "error": f"不允许的字段: {field}",
                    "allowed": sorted(_BUTTON_WRITABLE_FIELDS)}
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        secs = c.get("wheel_sectors", [])
        if not (0 <= index < len(secs)):
            return {"ok": False, "error": f"扇区 index 越界: {index} (共 {len(secs)} 个)"}
        before = secs[index].get(field)
        value = _coerce_to_type(value, before)
        secs[index][field] = value
        _save(name, c)
        return {"ok": True, "profile": name, "index": index,
                "field": field, "before": before, "after": value}

    # ── 应用 ──
    @staticmethod
    def add_app(app_name: str, path: str, name: str | None = None) -> dict:
        """新增一个可启动应用 (name + .lnk/可执行路径)。"""
        if not (app_name or "").strip() or not (path or "").strip():
            return {"ok": False, "error": "app_name 与 path 都不能为空"}
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        apps = c.setdefault("apps", [])
        item = {"name": app_name, "path": path}
        apps.append(item)
        _save(name, c)
        return {"ok": True, "profile": name, "index": len(apps) - 1, "added": item}

    @staticmethod
    def remove_app(index: int, name: str | None = None) -> dict:
        """按 index 删除一个应用。"""
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        apps = c.get("apps", [])
        if not (0 <= index < len(apps)):
            return {"ok": False, "error": f"index 越界: {index} (共 {len(apps)} 个)"}
        removed = apps.pop(index)
        _save(name, c)
        return {"ok": True, "profile": name, "removed": removed}

    # ── 宏 ──
    @staticmethod
    def add_macro(macro_name: str, steps: list, pool: str = "xmacros",
                  name: str | None = None) -> dict:
        """新建一个宏 (name + steps)。steps 每步: {type:'delay',ms} 或 {type:'key',key,action}。"""
        if pool not in _MACRO_POOLS:
            return {"ok": False, "error": f"pool 须为 {sorted(_MACRO_POOLS)}"}
        if not (macro_name or "").strip():
            return {"ok": False, "error": "宏名不能为空"}
        try:
            norm = [_norm_macro_step(s) for s in (steps or [])]
        except (ValueError, TypeError) as e:
            return {"ok": False, "error": f"步骤非法: {e}"}
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        pool_list = c.setdefault(pool, [])
        if any(m.get("name") == macro_name for m in pool_list):
            return {"ok": False, "error": f"宏名已存在: {macro_name}"}
        item = {"name": macro_name, "steps": norm}
        pool_list.append(item)
        _save(name, c)
        return {"ok": True, "profile": name, "pool": pool, "added": item}

    @staticmethod
    def remove_macro(macro_name: str, pool: str = "xmacros",
                     name: str | None = None) -> dict:
        """按名字删除一个宏。"""
        if pool not in _MACRO_POOLS:
            return {"ok": False, "error": f"pool 须为 {sorted(_MACRO_POOLS)}"}
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        pool_list = c.get(pool, [])
        idx = next((i for i, m in enumerate(pool_list)
                    if m.get("name") == macro_name), None)
        if idx is None:
            return {"ok": False, "error": f"未找到宏: {macro_name}"}
        removed = pool_list.pop(idx)
        _save(name, c)
        return {"ok": True, "profile": name, "pool": pool, "removed": removed}

    # ── 按钮增删 ──
    @staticmethod
    def add_button(btn_type: str = "normal", btn_name: str | None = None,
                   x: float = 0, y: float = 0,
                   w: float | None = None, h: float | None = None,
                   stick_id: str | None = None, name: str | None = None) -> dict:
        """新增一个元素 (normal/gp_button/center_band/gp_stick/gp_wheel)。
        方向盘 gp_wheel 是单例: 已存在则直接返回它 (视为"已启用")。
        摇杆 gp_stick 可传 stick_id ('L'=左 / 'R'=右; 省略默认 L)。
        x/y 为屏幕中心原点坐标 (x<0左 x>0右 y<0上 y>0下); 省略 w/h 用类型默认。
        """
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        buttons = c.setdefault("buttons", [])

        # 摇杆 / 方向盘: 用各自数据模型的默认值构造 (与 UI add_gp_stick/add_gp_wheel 一致)
        if btn_type in ("gp_stick", "gp_wheel"):
            from models.gamepad_model import GamepadStickData, GamepadWheelData
            if btn_type == "gp_wheel":
                exist = next((i for i, b in enumerate(buttons)
                              if b.get("type") == "gp_wheel"), None)
                if exist is not None:                 # 单例: 已有即"已启用"
                    return {"ok": True, "profile": name, "index": exist,
                            "already_exists": True, "note": "方向盘已存在 (单例), 无需重复添加"}
                data = GamepadWheelData(x=float(x), y=float(y))
            else:
                sid = str(stick_id).upper() if stick_id else None
                data = (GamepadStickData(x=float(x), y=float(y), stick_id=sid)
                        if sid in ("L", "R") else GamepadStickData(x=float(x), y=float(y)))
            btn = data.to_dict()
            if w:
                btn["w"] = float(w)
            if h:
                btn["h"] = float(h)
            if btn_name:
                btn["name"] = btn_name
            buttons.append(btn)
            _save(name, c)
            return {"ok": True, "profile": name, "index": len(buttons) - 1,
                    "added": {"type": btn_type, "name": btn.get("name", "")}}

        if btn_type not in _ADDABLE_BTN_TYPES:
            return {"ok": False, "error": f"未知类型: {btn_type}"}
        gs = c.get("grid_size") or 100
        # 未指定名字 → 按类型编号命名 (手柄键01/按钮01/回中带01), 便于用户指明
        if btn_name:
            auto_name = btn_name
        else:
            from core.naming import next_numbered_name
            prefix = _BTN_TYPE_DEFAULT_NAME[btn_type]
            existing = [b.get("name") for b in buttons if b.get("type") == btn_type]
            auto_name = next_numbered_name(existing, prefix)
        btn = {
            "type": btn_type,
            "name": auto_name,
            "x": float(x), "y": float(y),
            "w": max(gs, float(w)) if w else gs, "h": max(gs, float(h)) if h else gs,
        }
        if btn_type == "center_band":            # 回中带默认零延迟 (与 UI 新建一致)
            btn["hover_delay"] = 0
            btn["hover_release_delay"] = 0
        buttons.append(btn)
        _save(name, c)
        return {"ok": True, "profile": name, "index": len(buttons) - 1, "added": btn}

    @staticmethod
    def remove_button(index: int, name: str | None = None) -> dict:
        """按 index 删除一个按钮 (任意类型, index 同 summarize_profile)。"""
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        buttons = c.get("buttons", [])
        if not (0 <= index < len(buttons)):
            return {"ok": False, "error": f"index 越界: {index} (共 {len(buttons)} 个)"}
        removed = buttons.pop(index)
        _save(name, c)
        return {"ok": True, "profile": name,
                "removed": {"type": removed.get("type"), "name": removed.get("name")}}

    # ── 元素位置 / 尺寸 (所有元素含方向盘 gp_wheel 都按各自 buttons.x/y 渲染) ──
    @staticmethod
    def move_button(index: int, direction: str, cells: float = 1,
                    name: str | None = None) -> dict:
        """按网格相对移动某元素 (方向 上/下/左/右, cells 格数)。坐标系 y<0 上, 一格=grid_size。
        注意: 这移动的是 buttons 里的元素 (含方向盘 gp_wheel); 中心轮盘整组偏移是另一回事
        (wheel_x/wheel_y, 用 set_param)。"""
        d = _MOVE_DIRS.get(str(direction).strip().lower())
        if d is None:
            return {"ok": False, "error": "direction 须为 上/下/左/右 (up/down/left/right)"}
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        buttons = c.get("buttons", [])
        if not (0 <= index < len(buttons)):
            return {"ok": False, "error": f"index 越界: {index} (共 {len(buttons)} 个)"}
        try:
            step = float(cells) * (c.get("grid_size") or 100)
        except (TypeError, ValueError):
            return {"ok": False, "error": f"cells 非法: {cells}"}
        b = buttons[index]
        bx, by = float(b.get("x") or 0), float(b.get("y") or 0)
        nx, ny = bx + d[0] * step, by + d[1] * step
        b["x"], b["y"] = nx, ny
        _save(name, c)
        return {"ok": True, "profile": name, "index": index, "direction": direction,
                "cells": cells, "before": {"x": bx, "y": by}, "after": {"x": nx, "y": ny}}

    @staticmethod
    def set_button_geometry(index: int, x: float | None = None, y: float | None = None,
                            w: float | None = None, h: float | None = None,
                            name: str | None = None) -> dict:
        """绝对设置某元素的位置/尺寸 (x/y 屏幕中心原点坐标, 任意子集)。含方向盘 gp_wheel。"""
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        buttons = c.get("buttons", [])
        if not (0 <= index < len(buttons)):
            return {"ok": False, "error": f"index 越界: {index} (共 {len(buttons)} 个)"}
        b = buttons[index]
        gs = c.get("grid_size") or 100
        before = {k: b.get(k) for k in ("x", "y", "w", "h")}
        changed = {}
        try:
            for k, v in (("x", x), ("y", y), ("w", w), ("h", h)):
                if v is not None:
                    val = float(v)
                    if k in ("w", "h"):
                        val = max(gs, val)
                    b[k] = val
                    changed[k] = b[k]
        except (TypeError, ValueError):
            return {"ok": False, "error": "x/y/w/h 须为数字"}
        if not changed:
            return {"ok": False, "error": "至少提供 x/y/w/h 之一"}
        _save(name, c)
        return {"ok": True, "profile": name, "index": index,
                "before": before, "after": changed}

    @staticmethod
    def set_element_field(index: int, field: str, value, name: str | None = None) -> dict:
        """改某元素的任意字段 (含类型专有/高级字段: 摇杆 dead_zone/eight_way/mode/wasd_*、
        方向盘 control_mode/lt_*、按钮 hover_repeat_interval 等)。值按旧值类型自动纠正。
        结构字段 x/y/w/h 请用 set_button_geometry/move_button; type 不可改。
        常规绑定 (hover/lclick/name…) 用 set_button_binding 更稳。"""
        if field in _ELEMENT_STRUCTURAL:
            return {"ok": False, "error": f"{field} 是结构字段: x/y/w/h 用 set_button_geometry/"
                    "move_button, type 不可改"}
        name = ConfigTools._resolve_name(name)
        c = cfg.load_profile(name)
        buttons = c.get("buttons", [])
        if not (0 <= index < len(buttons)):
            return {"ok": False, "error": f"index 越界: {index} (共 {len(buttons)} 个)"}
        b = buttons[index]
        before = b.get(field)
        value = _coerce_to_type(value, before)  # 按旧值类型纠正 (bool/int/float/dict)
        b[field] = value
        _save(name, c)
        return {"ok": True, "profile": name, "index": index,
                "field": field, "before": before, "after": value}


# ════════════════════════════════════════════════════════════════
# Added for the MCP server: profiles, keyboard / gamepad / camera assist, undo
# ════════════════════════════════════════════════════════════════

SECTIONS = ('buttons', 'wheel_sectors', 'voice_commands', 'xmacros', 'apps', 'key_remaps', 'key_zones',
            'gamepad_mapping', 'camera_assist', 'button_colors', 'wheel_style', 'cursor_styles')


def create_profile(new_name: str, copy_from: str | None = None, blank: bool = False) -> dict:
    """New profile from the default template, an empty one (blank), or a copy of another."""
    new_name = (new_name or '').strip()
    if not new_name:
        return {"ok": False, "error": "方案名不能为空"}
    if new_name in cfg.list_profiles():
        return {"ok": False, "error": f"方案已存在: {new_name}"}
    if copy_from and copy_from not in cfg.list_profiles():
        return {"ok": False, "error": f"没有这个方案: {copy_from}"}
    if not cfg.create_profile(new_name, from_template=not blank):
        return {"ok": False, "error": "创建失败"}
    if copy_from:
        cfg.save_profile(new_name, cfg.load_profile(copy_from))
    return {"ok": True, "profile": new_name, "copied_from": copy_from, "blank": bool(blank and not copy_from)}


def describe_profile(name: str | None = None) -> dict:
    """Everything an agent needs to understand a profile, grouped like the toolbar."""
    from engine.camera_mapper import normalize_config as camera_config
    from engine.gamepad_mapper import normalize_config as gamepad_config
    name = ConfigTools._resolve_name(name)
    out = ConfigTools.summarize_profile(name)
    c = cfg.load_profile(name)
    out["keyboard_assist"] = {
        "enabled": bool(c.get("key_remap_enabled")),
        "mode": "zone" if c.get("key_remap_mode") == "zone" else "single",
        "key_remaps": c.get("key_remaps", []),
        "key_zones": c.get("key_zones", []),
    }
    out["gamepad_assist"] = gamepad_config(c.get("gamepad_mapping"))
    out["camera_assist"] = camera_config(c.get("camera_assist"))
    v2 = voice2_overview(name)
    out["voice"] = {"voice_mode": v2["voice_mode"], "run_enabled": v2["run_enabled"],
                    "note": "voice_mode=v2 时用语音V2 的口令（voice2，list_voice_phrases 查看详情），"
                            "v1 时用 voice_commands。运行时是否启动语音看 run_enabled（voice_auto_start）。"}
    out["voice2"] = {k: v2[k] for k in ("recording_lang", "module_ready", "mapped_count", "pending", "notes") if k in v2}
    out["voice2"]["mapped"] = [p for p in v2["phrases"] if p["mapping"]]
    out.pop("macros", None)
    out.pop("gp_macros", None)
    return out


def get_profile_section(section: str, name: str | None = None) -> dict:
    if section not in SECTIONS:
        return {"ok": False, "error": f"section 须为 {list(SECTIONS)}"}
    name = ConfigTools._resolve_name(name)
    return {"ok": True, "profile": name, "section": section, "value": cfg.load_profile(name).get(section)}


def set_keyboard_assist(enabled=None, mode: str | None = None, key_remaps=None, key_zones=None,
                        name: str | None = None) -> dict:
    """键盘辅助输入: switch, which mode is in use (single = 键盘映射, zone = 区域映射), and either list
    (replaced as a whole). key_remaps: [{src, dst, mode: hold|toggle|..., enabled}];
    key_zones: [{id, color, keys: [...], dst, mode}]."""
    from core.key_zones import normalize_zones
    name = ConfigTools._resolve_name(name)
    c = cfg.load_profile(name)
    changed = {}
    if enabled is not None:
        c["key_remap_enabled"] = bool(_coerce_to_type(enabled, True))
        changed["enabled"] = c["key_remap_enabled"]
    if mode is not None:
        if mode not in ("single", "zone"):
            return {"ok": False, "error": "mode 须为 single (键盘映射) 或 zone (区域映射)"}
        c["key_remap_mode"] = mode
        changed["mode"] = mode
    if key_remaps is not None:
        c["key_remaps"] = cfg._validate_key_remaps(key_remaps)
        changed["key_remaps"] = len(c["key_remaps"])
    if key_zones is not None:
        c["key_zones"] = normalize_zones(key_zones)
        changed["key_zones"] = len(c["key_zones"])
    if not changed:
        return {"ok": False, "error": "没有要改的内容"}
    _save(name, c)
    return {"ok": True, "profile": name, "changed": changed}


GAMEPAD_FORMAT = ('格式: {"enabled": true, "controllers": {"1": {"buttons": {"A": "space", "LB": "gp:RB"}, '
                  '"left_stick": {"mode": "dir8", "actions": {"up": "w", "left": "a"}}}}}。controllers 的键用 "1"-"6"'
                  '（第几个手柄，没插手柄也能设）；按键名: ' + ', '.join(
                      ('D-Up', 'D-Down', 'D-Left', 'D-Right', 'Start', 'Back', 'L3', 'R3', 'LB', 'RB', 'A', 'B', 'X', 'Y', 'LT', 'RT'))
                  + '；值是动作字符串（见 action_syntax），不是对象。摇杆 mode: pass / dir8 / dir4 / mouse / off；'
                  'unmapped: forward（没映射的照常传给游戏）/ block。')
CAMERA_FORMAT = ('格式: {"enabled": true, "mode": "combo" | "always", "hands": {"left": {"enabled": true, "role": "gestures", '
                 '"gestures": {"Closed_Fist": "space", "Victory": "e"}}, "right": {"enabled": true, "role": "move", '
                 '"output": "dir8", "actions": {"up": "w", "down": "s", "left": "a", "right": "d"}}}}。'
                 'role: gestures 手势按键 / air_mouse 隔空鼠标 / move 移动；值是动作字符串。'
                 'air_mouse 的手可设 lift_center: true（张开手时指针回到屏幕中心），以及手指动作 fingers: true、'
                 'tap_index / tap_middle（食指 / 中指点一下的动作，默认 mouse:left / mouse:right）、scroll（两指抬起滚动）、'
                 'scroll_speed 1-100、scroll_reverse。'
                 'mode: combo 复合操作（真鼠标优先：鼠标在动时摄像头暂停，鼠标停下后摄像头接手）/ '
                 'always 一直响应（不管鼠标，给不用鼠标的人）。')


def _dropped(given, kept, stored, path=''):
    """Paths in what the agent sent that normalisation threw away (and that were not already
    in the stored value, which may carry harmless legacy keys)."""
    lost = []
    if isinstance(given, dict):
        for key, value in given.items():
            here = f'{path}.{key}' if path else str(key)
            sub_stored = stored.get(key) if isinstance(stored, dict) else None
            if not isinstance(kept, dict) or key not in kept:
                if value not in (None, '', {}, []) and sub_stored is None:
                    lost.append(here)
            else:
                lost += _dropped(value, kept[key], sub_stored, here)
    return lost


def _set_assist(section: str, config, normalize, fmt: str, name: str | None) -> dict:
    if isinstance(config, str):
        config = json.loads(config)
    if not isinstance(config, dict):
        return {"ok": False, "error": "config 须为对象。" + fmt}
    name = ConfigTools._resolve_name(name)
    c = cfg.load_profile(name)
    kept = normalize(config)
    lost = _dropped(config, kept, c.get(section) or {})
    if lost:
        return {"ok": False, "error": f"这些内容格式不对，蛋挞用不了（没有保存）: {', '.join(lost[:8])}。" + fmt}
    c[section] = kept
    _save(name, c)
    return {"ok": True, "profile": name, section: kept}


def set_gamepad_assist(config: dict, name: str | None = None) -> dict:
    """手柄辅助输入: the whole gamepad_mapping object (read it with get_profile_section first).
    Refuses (saves nothing) when entries would be dropped, and explains the format."""
    from engine.gamepad_mapper import normalize_config
    result = _set_assist("gamepad_mapping", config, normalize_config, GAMEPAD_FORMAT, name)
    if result.get("ok"):
        result["gamepad_assist"] = result.pop("gamepad_mapping")
    return result


def set_camera_assist(config: dict, name: str | None = None) -> dict:
    """摄像头辅助: the whole camera_assist object (enabled, mode combo|always, hands.left/right).
    Refuses (saves nothing) when entries would be dropped, and explains the format."""
    from engine.camera_mapper import normalize_config
    return _set_assist("camera_assist", config, normalize_config, CAMERA_FORMAT, name)


# ════════════════════════════════════════════════════════════════
# 语音V2 (MCP API 2): the profile's phrase mapping. Phrases + recordings live in the global voice
# library (core/voice_library.py); an AI cannot record, so a phrase not recorded yet is stored as
# 待补录 (mapping + its words) and the player records it in 语音映射 → 补录.
# ════════════════════════════════════════════════════════════════

V2_RECORD_HOW = ('请玩家打开蛋挞，在编辑工具栏点「语音辅助」，选「语音V2（推荐）」，打开「语音映射」，'
                 '选中标着「待补录」的口令点「补录」，每句录 3 遍。录完就能用。')
V2_OPTIONS = ('hold', 'long', 'repeat_ms', 'stop_s', 'click_ms')


def _v2_state(c: dict, lib: dict) -> dict:
    from core import addons
    from core import voice_library as vl
    lang = vl.current_lang(lib)
    return {"voice_mode": vl.voice_mode(c), "run_enabled": bool(c.get("voice_auto_start", True)),
            "recording_lang": lang, "module_ready": addons.status("voice-model") == "ready",
            "lang_ready": vl.lang_ready(lang)}


def _v2_notes(state: dict, pending: list) -> list:
    notes = []
    if state["voice_mode"] != "v2":
        notes.append("这个方案现在用的是「语音」（旧版），语音V2 的口令不会生效；用 set_voice_mode（mode=v2）切换。")
    if not state["run_enabled"]:
        notes.append("这个方案的「运行时启用语音」是关的；用 set_setting（key=voice_auto_start, value=true）打开。")
    if not state["module_ready"]:
        notes.append("这台电脑还没有下载语音V2 模组：玩家第一次打开语音V2 时会提示下载（约 90 MB），"
                     "也可以在 设置 → 驱动和组件 下载。")
    elif not state["lang_ready"]:
        notes.append("录音语言是英文，还需要下载英文包（设置 → 驱动和组件）。")
    if pending:
        notes.append(f"{len(pending)} 句口令还没有录音（待补录）：" + V2_RECORD_HOW)
    return notes


def voice2_overview(name: str | None = None) -> dict:
    """语音V2 of a profile: version in use, the library phrases of the recording language with what each
    does here, and the 待补录 ones (mapped, not recorded on this computer)."""
    from core import voice_library as vl
    name = ConfigTools._resolve_name(name)
    c = cfg.load_profile(name)
    lib = vl.load()
    state = _v2_state(c, lib)
    binds = vl.bindings(c)
    phrases = []
    for e in vl.entries_of(lib, state["recording_lang"]):
        b = binds.get(e["id"])
        phrases.append({"id": e["id"], "text": e["text"], "lang": e.get("lang", "zh"),
                        "mapping": b if vl.is_mapped(b) else None})
    pending = [dict(p, mapping=binds.get(p["id"])) for p in vl.pending(c, lib, state["recording_lang"])]
    other = sum(1 for eid, b in binds.items() if vl.is_mapped(b)
                and (vl.entry_for(lib, eid, vl.phrases_of(c)) or vl.phrases_of(c).get(eid) or {}).get("lang",
                    state["recording_lang"]) != state["recording_lang"])
    out = {"ok": True, "profile": name, **state, "phrases": phrases, "pending": pending,
           "mapped_count": sum(1 for p in phrases if p["mapping"]) + len(pending),
           "other_language_mapped": other, "old_voice_commands": len(c.get("voice_commands") or [])}
    notes = _v2_notes(state, pending)
    if notes:
        out["notes"] = notes
    return out


def set_voice_mode(mode: str, name: str | None = None) -> dict:
    """Which voice version the profile uses: 'v1' 语音 | 'v2' 语音V2（推荐）. Both keep their settings."""
    from core import voice_library as vl
    if mode not in ("v1", "v2"):
        return {"ok": False, "error": "mode 须为 v1（语音）或 v2（语音V2，推荐）"}
    name = ConfigTools._resolve_name(name)
    c = cfg.load_profile(name)
    before = vl.voice_mode(c)
    c["voice_mode"] = mode
    _save(name, c)
    out = {"ok": True, "profile": name, "before": before, "after": mode}
    if mode == "v2":
        lib = vl.load()
        state = _v2_state(c, lib)
        notes = _v2_notes(state, vl.pending(c, lib, state["recording_lang"]))
        if not vl.runtime_commands(c, lib) and not vl.pending(c, lib):
            notes.append("这个方案还没有语音V2 口令：用 map_voice_phrases 配置。")
        if notes:
            out["notes"] = notes
    return out


def _v2_binding(item: dict):
    """One map_voice_phrases item → (binding, error). keys: a key / combo / xmacro:Name, or
    cancel / cancel:last / cancel:all (取消操作), or recenter / recenter:<target> (回中)."""
    from core import voice_library as vl
    keys = str(item.get("keys") or "").strip()
    if not keys:
        return None, "keys 不能为空（要取消映射用 unmap_voice_phrase）"
    raw = {"keys": keys, "action": item.get("action") or "click", "mode": "key"}
    low = keys.lower()
    if low == "cancel" or low.startswith("cancel:"):
        scope = low.split(":", 1)[1] if ":" in low else "last"
        if scope not in vl.CANCEL_SCOPES:
            return None, "取消操作只能是 cancel:last（松开上一个）或 cancel:all（全部松开）"
        raw.update(keys=f"cancel:{scope}", mode="cancel", action="click")
    elif low == "recenter" or low.startswith("recenter:"):
        target = keys.split(":", 1)[1].strip() if ":" in keys else "screen"
        raw.update(keys=f"recenter:{target or 'screen'}", mode="recenter", action="click",
                   recenter_target=target or "screen")
    if raw["action"] not in ("click", "press", "release", "auto"):
        return None, "action 须为 click / press / release / auto"
    for k in V2_OPTIONS:
        if item.get(k) is not None:
            raw[k] = item[k]
    b = vl.bindings({"voice2_bindings": {"x": raw}})["x"]
    for k in ("repeat_ms", "stop_s", "click_ms"):
        if item.get(k) is not None and k not in b and (k != "click_ms" or b["action"] in ("click", "auto")) \
                and (k == "click_ms" or b["action"] == "auto"):
            lo, hi = {"repeat_ms": vl.REPEAT_MS, "stop_s": vl.STOP_S, "click_ms": vl.CLICK_MS}[k]
            return None, f"{k} 须在 {lo}～{hi} 之间"
    return b, ""


def map_voice_phrases(items: list, name: str | None = None) -> dict:
    """Give phrases keys in this profile (all or nothing). A phrase is found by id or by its words in the
    recording language; words not in the library become a 待补录 phrase the player records later."""
    from core import voice_library as vl
    name = ConfigTools._resolve_name(name)
    c = cfg.load_profile(name)
    lib = vl.load()
    lang_now = vl.current_lang(lib)
    binds = dict(c.get("voice2_bindings") or {}) if isinstance(c.get("voice2_bindings"), dict) else {}
    known = vl.phrases_of(c)
    done, created = [], 0
    for i, item in enumerate(items, 1):
        word = " ".join(str(item.get("phrase") or "").split())
        if not word:
            return {"ok": False, "error": f"第 {i} 项：phrase 不能为空。这一批都没有改。"}
        lang = item.get("lang") or lang_now
        if lang not in vl.LANGS:
            return {"ok": False, "error": f"第 {i} 项：lang 须为 zh 或 en。这一批都没有改。"}
        b, problem = _v2_binding(item)
        if problem:
            return {"ok": False, "error": f"第 {i} 项「{word}」：{problem}。这一批都没有改。"}
        e = vl.find(lib, word) or vl.find_text(lib, word, lang)
        eid = e["id"] if e else next((k for k, p in known.items() if p["text"] == word and p["lang"] == lang), None)
        if e is None:
            if len(word) > 30:
                return {"ok": False, "error": f"第 {i} 项：口令太长（最多 30 个字），口令要短。这一批都没有改。"}
            if (lang == "zh") != vl.has_cjk(word):
                return {"ok": False, "error": f"第 {i} 项「{word}」：和录音语言 {lang} 不一致"
                        f"（{'中文口令要用汉字' if lang == 'zh' else '英文口令不能有汉字'}）。这一批都没有改。"}
            if eid is None:
                eid = vl.new_entry(word, lang)["id"]
                created += 1
            known[eid] = {"text": word, "lang": lang}
        binds[eid] = b
        done.append({"id": eid, "phrase": e["text"] if e else word, "lang": e.get("lang", lang) if e else lang,
                     "recorded": e is not None, "mapping": b})
    c["voice2_bindings"] = binds
    c[vl.PHRASES_KEY] = known
    c[vl.PHRASES_KEY] = vl.phrase_texts(c, lib)
    _save(name, c)
    state = _v2_state(c, lib)
    pending = [d for d in done if not d["recorded"]]
    out = {"ok": True, "profile": name, "count": len(done), "mapped": done, "new_pending": created}
    notes = _v2_notes(state, pending)
    if notes:
        out["notes"] = notes
    return out


def unmap_voice_phrase(phrase: str, name: str | None = None) -> dict:
    """Clear a phrase's key in this profile (back to 缺指令); the phrase and its recordings stay in the library."""
    from core import voice_library as vl
    name = ConfigTools._resolve_name(name)
    c = cfg.load_profile(name)
    lib = vl.load()
    word = " ".join(str(phrase or "").split())
    binds = dict(c.get("voice2_bindings") or {}) if isinstance(c.get("voice2_bindings"), dict) else {}
    known = vl.phrases_of(c)
    e = vl.find(lib, word) or vl.find_text(lib, word, vl.current_lang(lib)) or vl.find_text(lib, word)
    eid = e["id"] if e else (word if word in binds else next((k for k, p in known.items() if p["text"] == word), None))
    if eid is None or not vl.is_mapped(binds.get(eid)):
        return {"ok": False, "error": f"这个方案没有给「{word}」配按键（用 list_voice_phrases 查看）"}
    removed = binds.pop(eid)
    c["voice2_bindings"] = binds
    c[vl.PHRASES_KEY] = vl.phrase_texts(c, lib)
    _save(name, c)
    return {"ok": True, "profile": name, "phrase": e["text"] if e else known.get(eid, {}).get("text", word),
            "removed": removed}


def recent_changes(limit: int = 10) -> dict:
    folder = history_dir()
    entries = sorted((e for e in os.listdir(folder) if e.endswith('.json')), reverse=True) if os.path.isdir(folder) else []
    out = []
    for entry in entries[:max(1, min(50, int(limit)))]:
        try:
            with open(os.path.join(folder, entry + '.meta'), encoding='utf-8') as f:
                meta = json.load(f)
        except (OSError, ValueError):
            meta = {}
        stamp = entry.split('__', 1)[0]
        out.append({'id': entry[:-5], 'profile': meta.get('profile'), 'what': meta.get('what'),
                    'time': f'{stamp[0:4]}-{stamp[4:6]}-{stamp[6:8]} {stamp[9:11]}:{stamp[11:13]}:{stamp[13:15]}'})
    return {"ok": True, "changes": out,
            "note": "按时间从新到旧。undo_last_change 只撤销第一条（最新的一次）；要撤销更早的，需要从最新的开始逐条撤销。"}


def undo_last_change() -> dict:
    """Put back the profile as it was before the most recent change made through these tools."""
    folder = history_dir()
    entries = sorted(e for e in os.listdir(folder) if e.endswith('.json')) if os.path.isdir(folder) else []
    if not entries:
        return {"ok": False, "error": "没有可以撤销的修改"}
    entry = entries[-1]
    try:
        with open(os.path.join(folder, entry + '.meta'), encoding='utf-8') as f:
            meta = json.load(f)
        profile = meta['profile']
    except (OSError, ValueError, KeyError):
        return {"ok": False, "error": "撤销记录损坏"}
    shutil.copy2(os.path.join(folder, entry), cfg._profile_path(profile))
    for suffix in ('', '.meta'):
        try:
            os.remove(os.path.join(folder, entry + suffix))
        except OSError:
            pass
    return {"ok": True, "profile": profile, "undone": meta.get('what'), "restored_from": entry[:-5]}


ACTION_SYNTAX = """动作写法（按键、语音指令、映射的目标都用这套）:
- 键盘: 单键 a / space / enter / f1 / shift；组合键用 + 连接: ctrl+c, shift+w
- 鼠标: mouse:left, mouse:right, mouse:middle, mouse:x1, mouse:x2, mouse:wheelup, mouse:wheeldown
- 手柄: gp:A, gp:B, gp:X, gp:Y, gp:LB, gp:RB, gp:LT, gp:RT, gp:Start, gp:Back, gp:Guide, gp:L3, gp:R3, gp:D-Up, gp:D-Down, gp:D-Left, gp:D-Right
- 宏: xmacro:<宏名>（先用 add_macro 建宏）
- 启动应用: app:<应用名>（先用 add_app 登记）
- 回中: recenter:<目标>
按键上的触发方式字段: hover (悬停), lclick (左键点), rclick, mclick, wheelup, wheeldown, xbutton1, xbutton2
语音指令 action: click (点一下) / press (按住) / release (松开)
坐标: 原点在屏幕中心, x<0 左 x>0 右, y<0 上 y>0 下；单位是像素，一格 = grid_size (默认 100)。"""
