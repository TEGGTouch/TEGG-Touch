"""
TEGG Touch 蛋挞 辅助软件 - 配置管理器

负责配置文件的加载、保存，以及多方案(Profile)管理。
方案存储在 profiles/ 目录，每个方案一个 JSON 文件。
"""

import json
import os
import sys
import copy
import logging

from .constants import (
    CONFIG_FILE, DEFAULT_TRANSPARENCY,
    MIN_WINDOW_SIZE, RUNTIME_FIELDS,
    BUTTON_OPTIONAL_DEFAULTS,
    PROFILES_DIR, PROFILES_INDEX, DEFAULT_PROFILE_NAME,
    PT_ON, PT_OFF,
    HOTKEYS_FILE, DEFAULT_HOTKEYS,
    default_wheel_sectors,
    default_wheel_center_ring,
)

# 默认方案模板文件路径（core/default_profile.json）
# 打包后 __file__ 指向 _internal/ 内部，需要用 EXE 所在目录
if getattr(sys, 'frozen', False):
    DEFAULT_PROFILE_TEMPLATE = os.path.abspath(os.path.join(
        os.path.dirname(sys.executable), 'core', 'default_profile.json'))
else:
    DEFAULT_PROFILE_TEMPLATE = os.path.abspath(os.path.join(
        os.path.dirname(__file__), 'default_profile.json'))

logger = logging.getLogger(__name__)


def _atomic_write_json(filepath: str, data) -> None:
    """原子写 JSON：先写同目录临时文件 + fsync，再 os.replace 覆盖目标。

    取代直接 open(path, 'w')。后者会先把目标截断成 0 字节再慢慢写回，
    一旦进程 / 系统在写一半时被中断（强杀 / 断电 / 蓝屏），就会留下
    0 字节空文件，下次加载报 "Expecting value: line 1 column 1 (char 0)"
    并丢失整份配置。
    临时文件必须与目标同目录（同卷），os.replace 在 Windows 上才是原子覆盖。
    """
    directory = os.path.dirname(filepath) or '.'
    os.makedirs(directory, exist_ok=True)
    # 临时名带 pid，避免并发写互相覆盖
    tmp = os.path.join(directory, f".{os.path.basename(filepath)}.{os.getpid()}.tmp")
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, filepath)
    except Exception:
        # 失败时清掉临时文件，别留垃圾
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


# ─── 坐标系迁移 ──────────────────────────────────────────────

def _migrate_to_scene_scale(data: dict) -> bool:
    """旧 profile 用 grid_size (60-100) 兼做缩放; 新系统拆开:
       - grid_size 固定 100 (吸附粒度)
       - scene_scale 默认 1.0 (view 层缩放, 不动按钮数据)
    按钮数据保持现状, 避免对已被旧滑块缩过的数据再做转换。"""
    if 'scene_scale' in data:
        return False
    old_gs = data.get('grid_size')
    if old_gs and old_gs != 100:
        logger.info(f"迁移 scene_scale: 旧 grid_size={old_gs} 重置 100, scene_scale=1.0")
    data['grid_size'] = 100
    data['scene_scale'] = 1.0
    return True


def _migrate_stick_names(data: dict) -> bool:
    """给未命名的摇杆补默认名 未命名NN (历史 profile 兼容)。
    多个空名摇杆会撞车导致回中按名引用无法区分, 故加载时一次性补唯一名。"""
    import re
    from core.constants import BTN_TYPE_GP_STICK
    buttons = data.get('buttons')
    if not isinstance(buttons, list):
        return False
    sticks = [b for b in buttons if isinstance(b, dict)
              and b.get('type') == BTN_TYPE_GP_STICK]
    if not sticks:
        return False
    nums = []
    for b in sticks:
        m = re.match(r'^未命名(\d+)', (b.get('name') or ''))
        if m:
            nums.append(int(m.group(1)))
    nxt = (max(nums) + 1) if nums else 1
    changed = False
    for b in sticks:
        if not (b.get('name') or '').strip():
            b['name'] = f"未命名{nxt:02d}"
            nxt += 1
            changed = True
    if changed:
        logger.info("摇杆补默认名 未命名NN (历史兼容)")
    return changed


def _migrate_to_center_coords(data: dict) -> bool:
    """将旧版左上角原点坐标迁移为中心原点坐标。
    
    旧坐标: screen_x, screen_y (左上角原点, ≥0)
    新坐标: logical_x = old_x - screen_w//2, logical_y = old_y - screen_h//2
    
    Returns True if migration was performed.
    """
    if data.get('coord_system') == 'center':
        return False  # 已迁移

    # 从 geometry 字段推断屏幕尺寸
    geo = data.get('geometry', '')
    sw, sh = 1920, 1080  # 默认值
    try:
        wh = geo.split('+')[0].split('x')
        sw, sh = int(wh[0]), int(wh[1])
    except Exception:
        pass

    offset_x = sw // 2
    offset_y = sh // 2

    buttons = data.get('buttons', [])
    for btn in buttons:
        if 'x' in btn:
            btn['x'] = btn['x'] - offset_x
        if 'y' in btn:
            btn['y'] = btn['y'] - offset_y

    data['coord_system'] = 'center'
    logger.info(f"坐标系迁移完成: {len(buttons)} 个按钮, 偏移 ({offset_x}, {offset_y})")
    return True


def _rewrite_macro_tokens(obj, gp_name_map: dict):
    """递归改写 config 中所有字符串叶子: macro:X→xmacro:X, gpmacro:Y→xmacro:Y'。

    Y' 取 gp_name_map.get(Y, Y) (处理同名冲突后的新名)。按 '+' 分割逐 token 处理,
    覆盖按钮字段 / 轮盘扇区 / 中心环 / gp_stick / gp_wheel / 以及 xmacros 步骤内嵌套引用。
    """
    if isinstance(obj, dict):
        for k, v in obj.items():
            obj[k] = _rewrite_macro_tokens(v, gp_name_map)
        return obj
    if isinstance(obj, list):
        return [_rewrite_macro_tokens(v, gp_name_map) for v in obj]
    if isinstance(obj, str) and ('macro:' in obj):
        out = []
        for part in obj.split('+'):
            ps = part.strip()
            if ps.startswith('gpmacro:'):
                out.append('xmacro:' + gp_name_map.get(ps[8:], ps[8:]))
            elif ps.startswith('macro:'):
                out.append('xmacro:' + ps[6:])
            else:
                out.append(part)
        return '+'.join(out)
    return obj


def _migrate_to_xmacros(result: dict) -> bool:
    """将旧双宏池 (macros / gp_macros) 合并进统一池 xmacros, 并改写所有 macro:/gpmacro: 引用。

    - kb 宏名优先; gp 宏与 kb 同名时加后缀 ' (手柄)' 保证唯一。
    - 改写覆盖整个 config 的字符串叶子 (按钮/轮盘/嵌套宏步骤)。
    - 迁移后清空 macros / gp_macros (运行层仍保留旧前缀解析作兼容网)。
    - 幂等: 旧池均空时直接返回。

    Returns True if migration performed.
    """
    macros = result.get('macros') or []
    gp_macros = result.get('gp_macros') or []
    if not macros and not gp_macros:
        return False

    xmacros = list(result.get('xmacros') or [])
    existing_names = {m.get('name', '') for m in xmacros}

    # kb 宏先并入
    for m in macros:
        nm = m.get('name', '')
        if nm in existing_names:
            continue
        xmacros.append(m)
        existing_names.add(nm)

    # gp 宏并入, 同名冲突加后缀
    gp_name_map = {}  # 旧 gp 宏名 → 新名
    for m in gp_macros:
        nm = m.get('name', '')
        new = nm
        if new in existing_names:
            base = f"{nm} (手柄)"
            new = base
            n = 2
            while new in existing_names:
                new = f"{base}{n}"
                n += 1
        gp_name_map[nm] = new
        mm = dict(m)
        mm['name'] = new
        xmacros.append(mm)
        existing_names.add(new)

    result['xmacros'] = xmacros
    result['macros'] = []
    result['gp_macros'] = []
    # 改写所有引用 (包括刚并入的 xmacros 步骤内的嵌套宏)
    _rewrite_macro_tokens(result, gp_name_map)
    logger.info(f"宏池迁移完成: 合并 {len(macros)} kb + {len(gp_macros)} gp → {len(xmacros)} xmacros")
    return True


# ─── 内部工具 ────────────────────────────────────────────────

def _validate_key_remaps(raw) -> list:
    """校验键盘映射列表, 返回干净的 [{src, dst, mode, enabled}]。

    src 重复时后者覆盖前者 (钩子表本来就是 dict, 这里提前去重让 UI 看到的
    条数和实际生效条数一致)。
    """
    if not isinstance(raw, list):
        return []
    out = []
    seen = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        src = str(item.get('src', '') or '').strip()
        dst = str(item.get('dst', '') or '').strip()
        if not src or not dst:
            continue
        mode = item.get('mode', 'hold')
        if mode not in ('hold', 'click', 'toggle'):
            mode = 'hold'
        entry = {
            'src': src,
            'dst': dst,
            'mode': mode,
            'enabled': bool(item.get('enabled', True)),
        }
        if src in seen:
            out[seen[src]] = entry
        else:
            seen[src] = len(out)
            out.append(entry)
    return out


def _validate_geometry(geo: str) -> str:
    try:
        wh = geo.split('+')[0].split('x')
        w, h = int(wh[0]), int(wh[1])
        if w < MIN_WINDOW_SIZE or h < MIN_WINDOW_SIZE:
            logger.debug(f"geometry 尺寸过小: {geo} ({w}x{h} < {MIN_WINDOW_SIZE})")
            return None
        return geo
    except (ValueError, IndexError, AttributeError) as e:
        logger.debug(f"geometry 格式无效: {geo!r}: {e}")
        return None


def _ensure_button_fields(btn: dict) -> dict:
    for field, default in BUTTON_OPTIONAL_DEFAULTS.items():
        if field not in btn:
            btn[field] = default
    return btn


def _clean_button_for_save(btn: dict) -> dict:
    return {k: v for k, v in btn.items()
            if k not in RUNTIME_FIELDS and k != 'deleted'}


def _profiles_dir():
    return PROFILES_DIR


def _index_path():
    return os.path.join(_profiles_dir(), PROFILES_INDEX)


def _profile_path(name: str):
    return os.path.join(_profiles_dir(), f"{name}.json")


# ─── 方案索引管理 ─────────────────────────────────────────────

def _load_index() -> dict:
    """加载方案索引。返回 {"active": str, "profiles": [str]}"""
    path = _index_path()
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            return data
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            logger.error(f"索引文件格式错误: {e}")
        except (FileNotFoundError, PermissionError, OSError) as e:
            logger.error(f"索引文件读取失败: {e}")
        except Exception as e:
            logger.warning(f"索引加载未知错误: {e}")
    return {"active": DEFAULT_PROFILE_NAME, "profiles": [DEFAULT_PROFILE_NAME]}


def _save_index(index: dict):
    os.makedirs(_profiles_dir(), exist_ok=True)
    try:
        _atomic_write_json(_index_path(), index)
    except Exception as e:
        logger.error(f"索引保存失败: {e}")


# ─── 初始化 / 迁移 ───────────────────────────────────────────

def _strip_pad_ids(data, remember: bool = False) -> bool:
    """Profile dict: move gamepad settings saved under a device id (older builds keyed them by
    the controller's serial, i.e. its Bluetooth address) onto card positions. True if changed.
    remember=True (this PC's own profiles): the controller is bound to its card."""
    mapping = data.get('gamepad_mapping') if isinstance(data, dict) else None
    controllers = mapping.get('controllers') if isinstance(mapping, dict) else None
    if not isinstance(controllers, dict):
        return False
    from core.pad_bindings import POSITIONS, to_positions
    if all(str(k) in POSITIONS for k in controllers):
        return False
    from engine.gamepad_mapper import valid_controller_key
    mapping['controllers'] = to_positions({str(k): v for k, v in controllers.items()
                                           if valid_controller_key(k)}, remember=remember)
    return True


def _strip_pad_ids_on_disk():
    """Once per start: rewrite profiles that still hold device ids (see _strip_pad_ids)."""
    if not os.path.isdir(PROFILES_DIR):
        return
    changed = 0
    for name in sorted(os.listdir(PROFILES_DIR)):
        path = os.path.join(PROFILES_DIR, name)
        if not name.endswith('.json') or name.startswith('_') or not os.path.isfile(path):
            continue
        try:
            with open(path, 'r', encoding='utf-8-sig') as f:
                data = json.load(f)
            if _strip_pad_ids(data, remember=True):
                _atomic_write_json(path, data)
                changed += 1
        except Exception as e:
            logger.warning("手柄设置迁移失败 (%s): %s", name, e)
    if changed:
        logger.info("手柄设置改为按「手柄 1~6」保存: 迁移了 %d 个方案", changed)


def _profile_bytes(path: str) -> bytes:
    """A profile file's content for export, without device ids, with the words of its voice phrases."""
    with open(path, 'rb') as f:
        raw = f.read()
    try:
        data = json.loads(raw.decode('utf-8-sig'))
    except ValueError:
        return raw
    changed = _strip_pad_ids(data) if isinstance(data, dict) else False
    if isinstance(data, dict) and _add_voice_phrases(data):
        changed = True
    if not changed:
        return raw
    return (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def _add_voice_phrases(data: dict) -> bool:
    """Write voice2_phrases (the words of every mapped 语音V2 phrase, no recordings) into an exported
    profile, so another computer knows what to re-record (core/voice_library.py)."""
    from core import voice_library as vl
    if not vl.bindings(data):
        return False
    try:
        phrases = vl.phrase_texts(data)
    except Exception:  # noqa: BLE001 - a broken voice library never blocks an export
        logger.warning('导出方案: 读取语音库失败', exc_info=True)
        return False
    if not phrases or phrases == data.get(vl.PHRASES_KEY):
        return False
    data[vl.PHRASES_KEY] = phrases
    return True


def init_profiles():
    """初始化方案系统。如果 profiles/ 不存在，从 config.json 迁移。

    Returns:
        (active_name, config_dict)
    """
    os.makedirs(_profiles_dir(), exist_ok=True)

    index_path = _index_path()
    if os.path.exists(index_path):
        _strip_pad_ids_on_disk()
        index = _load_index()
        name = index.get("active", DEFAULT_PROFILE_NAME)
        cfg = load_profile(name)
        return name, cfg

    # 首次初始化：使用 default_profile.json 模板（必须存在）
    logger.info("首次初始化方案系统，使用默认模板")
    template = _load_default_template()
    buttons = [_ensure_button_fields(b) for b in template.get('buttons', [])]
    save_config_to_file(
        _profile_path(DEFAULT_PROFILE_NAME),
        geometry=template.get('geometry', '2560x1440+0+0'),
        transparency=template.get('transparency', DEFAULT_TRANSPARENCY),
        buttons=buttons,
        click_through=template.get('click_through', PT_ON),
        wheel_visible=template.get('wheel_visible', False),
        wheel_sectors=template.get('wheel_sectors', default_wheel_sectors()),
        wheel_enlarged=template.get('wheel_enlarged', True),
        wheel_mode=template.get('wheel_mode', 'large'),
        wheel_center_ring=template.get('wheel_center_ring', default_wheel_center_ring()),
        wheel_center_ring_visible=template.get('wheel_center_ring_visible', True),
        wheel_middle_ring_visible=template.get('wheel_middle_ring_visible', True),
    )
    _save_index({"active": DEFAULT_PROFILE_NAME, "profiles": [DEFAULT_PROFILE_NAME]})
    cfg = load_profile(DEFAULT_PROFILE_NAME)
    return DEFAULT_PROFILE_NAME, cfg


def _load_legacy_config() -> dict:
    """从旧版 config.json 加载配置。"""
    return load_config_from_file(CONFIG_FILE)


# ─── 单文件加载/保存 ─────────────────────────────────────────

def load_config_from_file(filepath: str) -> dict:
    """从指定文件加载配置。"""
    result = {
        'geometry': None,
        'transparency': DEFAULT_TRANSPARENCY,
        'buttons': [],
        'ball_x': None,
        'ball_y': None,
        'click_through': PT_ON,
        'wheel_visible': False,
        'wheel_sectors': default_wheel_sectors(),
        'wheel_enlarged': False,
        'wheel_center_ring': default_wheel_center_ring(),
        'wheel_center_ring_visible': True,
        'wheel_middle_ring_visible': True,
        'run_toolbar_x': None,
        'run_toolbar_y': None,
        'grid_size': None,
        # 语音识别
        'voice_enabled': False,
        'voice_language': 'zh-CN',
        'voice_commands': [],
        'voice_mic_device': None,
        'voice_auto_start': True,
        'voice_chunk_size': None,   # None = 用引擎默认 VOICE_CHUNK_SIZE
        'voice_mode': 'v1',         # 'v1' 语音 | 'v2' 语音V2（推荐）
        'voice2_bindings': {},      # 语音V2: {语音库口令 id: {keys, action, ...}} (core/voice_library.py)
        'voice2_phrases': {},       # 语音V2: {口令 id: {text, lang}} 映射到的口令文字 (换电脑后补录用, 不含录音)
        # 运行时界面状态 (per-profile, 进运行模式时恢复)
        'bubble_x': None,
        'bubble_y': None,
        'bubble_collapsed': False,      # 是否呼出悬浮球
        'run_toolbar_hidden': False,    # 运行工具栏是否隐藏 (球左键)
        'buttons_hidden': False,        # UI 按键是否隐藏 (球右键 / F7)
        'cursor_visible': True,         # 自绘光标是否显示 (F3, 默认显示)
        # 自定义宏: 统一混合池 xmacros (新); macros/gp_macros 仅兼容旧数据 (加载时迁入 xmacros)
        'macros': [],
        'gp_macros': [],
        'xmacros': [],
        # 可启动应用池 (per-profile): [{name, path}]; 加载/导入/复制时丢弃 path 失效项
        'apps': [],
        # 键盘映射 (per-profile): [{src, dst, mode, enabled}]
        # src=物理键名; dst=动作字符串 (同 _smart_trigger 语法); mode=hold|click|toggle
        'key_remaps': [],
        'key_remap_enabled': True,
        # 键盘映射模式 (per-profile): 'single' 单键映射 (key_remaps) | 'zone' 区域映射 (key_zones)
        'key_remap_mode': 'single',
        'key_zones': [],
        # 手柄辅助输入 (per-profile): 真手柄摇杆/按键 → 虚拟手柄按键或动作, 见 engine/gamepad_mapper.py
        'gamepad_mapping': {'enabled': False, 'controllers': {}},
        # 摄像头辅助 (per-profile): 俯拍摄像头 → 每只手的用途, 见 engine/camera_mapper.py
        'camera_assist': None,
        # 模拟模式 (per-profile): 'keyboard' | 'gamepad'; None 表示该 profile 未设置, 调用方回退
        'sim_mode': None,
        # 外观 (per-profile, None 表示该 profile 未设置, 调用方回退全局 hotkeys 做一次性迁移)
        'wheel_style': None,
        'cursor_styles': None,
        'ball_styles': None,
        'cursor_shape': None,   # None=回退全局; 'arrow'|'ball'
        'button_colors': None,  # {keyboard/gamepad/center_band/profile_switch: 基色}; None=默认
        # 方案切换按钮在本方案的位置大小 {switch_id: {x, y, w, h}}; 按钮定义在 settings/profile_switches.json
        'switch_layouts': {},
    }
    if not os.path.exists(filepath):
        return result
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            data = json.load(f)
        
        # 自动迁移: grid_size 旧缩放语义 → scene_scale + 固定网格 100
        migrated_scale = _migrate_to_scene_scale(data)
        # 自动迁移: 给历史未命名摇杆补默认名 未命名NN
        migrated_names = _migrate_stick_names(data)
        # 自动迁移旧坐标系（左上角原点 → 中心原点）
        if _migrate_to_center_coords(data) or migrated_scale or migrated_names:
            # 迁移后立即回写文件，避免重复迁移
            try:
                _atomic_write_json(filepath, data)
                logger.info(f"坐标系迁移已回写: {filepath}")
            except Exception as we:
                logger.warning(f"坐标系迁移回写失败: {we}")
        
        result['geometry'] = _validate_geometry(data.get('geometry', ''))
        result['transparency'] = data.get('transparency', DEFAULT_TRANSPARENCY)
        result['ball_x'] = data.get('ball_x', None)
        result['ball_y'] = data.get('ball_y', None)
        # 兼容旧版布尔值；已移除的 pt_block 回退完全穿透。
        raw_ct = data.get('click_through', True)
        if isinstance(raw_ct, bool):
            result['click_through'] = PT_ON if raw_ct else PT_OFF
        elif raw_ct in (PT_ON, PT_OFF):
            result['click_through'] = raw_ct
        else:
            result['click_through'] = PT_ON
        buttons = data.get('buttons', None)
        if buttons is not None:
            if not isinstance(buttons, list):
                logger.warning(f"buttons 字段类型错误 (expected list, got {type(buttons).__name__})，使用默认空列表")
                buttons = []
            result['buttons'] = [_ensure_button_fields(b) for b in buttons if isinstance(b, dict)]
        # 中心轮盘
        result['wheel_visible'] = data.get('wheel_visible', False)
        result['wheel_enlarged'] = data.get('wheel_enlarged', False)
        raw_sectors = data.get('wheel_sectors', None)
        if raw_sectors and isinstance(raw_sectors, list) and len(raw_sectors) == 8:
            result['wheel_sectors'] = raw_sectors
        elif raw_sectors is not None:
            logger.warning(f"wheel_sectors 无效 (type={type(raw_sectors).__name__}, "
                          f"len={len(raw_sectors) if isinstance(raw_sectors, list) else 'N/A'})，使用默认值")
        # 中心圆环按钮
        raw_ring = data.get('wheel_center_ring', None)
        if raw_ring and isinstance(raw_ring, dict):
            # 校验必要字段存在
            if 'type' not in raw_ring:
                raw_ring['type'] = 'wheel_center_ring'
            result['wheel_center_ring'] = raw_ring
        elif raw_ring is not None:
            logger.warning(f"wheel_center_ring 类型无效 (type={type(raw_ring).__name__})，使用默认值")
        result['wheel_center_ring_visible'] = data.get('wheel_center_ring_visible', True)
        result['wheel_middle_ring_visible'] = data.get('wheel_middle_ring_visible', True)
        # 轮盘模式与缩放
        result['wheel_mode'] = data.get('wheel_mode', None)
        result['wheel_offset'] = data.get('wheel_offset', 0)
        result['wheel_x'] = data.get('wheel_x', 0)
        result['wheel_y'] = data.get('wheel_y', 0)
        # 内环按钮
        raw_inner = data.get('wheel_inner_ring', None)
        if raw_inner and isinstance(raw_inner, dict):
            result['wheel_inner_ring'] = raw_inner
        # 外八向扇面 (dual 模式)
        raw_outer = data.get('wheel_outer_sectors', None)
        if raw_outer and isinstance(raw_outer, list):
            result['wheel_outer_sectors'] = raw_outer
        # 运行工具栏位置（按方案记忆）
        result['run_toolbar_x'] = data.get('run_toolbar_x', None)
        result['run_toolbar_y'] = data.get('run_toolbar_y', None)
        # 网格大小 (吸附粒度) + 场景缩放 (view transform)
        result['grid_size'] = data.get('grid_size', None)
        result['scene_scale'] = data.get('scene_scale', None)
        # 坐标格式标记（cells=格子数，无=旧像素格式）
        result['coord_format'] = data.get('coord_format', None)
        # 语音识别
        result['voice_enabled'] = data.get('voice_enabled', False)
        result['voice_language'] = data.get('voice_language', 'zh-CN')
        raw_vc = data.get('voice_commands', [])
        if isinstance(raw_vc, list):
            result['voice_commands'] = raw_vc
        result['voice_mic_device'] = data.get('voice_mic_device', None)
        result['voice_auto_start'] = data.get('voice_auto_start', True)
        result['voice_chunk_size'] = data.get('voice_chunk_size', None)
        result['voice_mode'] = 'v2' if data.get('voice_mode') == 'v2' else 'v1'
        raw_v2 = data.get('voice2_bindings', {})
        result['voice2_bindings'] = raw_v2 if isinstance(raw_v2, dict) else {}
        raw_ph = data.get('voice2_phrases', {})
        result['voice2_phrases'] = raw_ph if isinstance(raw_ph, dict) else {}
        # 运行时界面状态
        result['bubble_x'] = data.get('bubble_x', None)
        result['bubble_y'] = data.get('bubble_y', None)
        result['bubble_collapsed'] = data.get('bubble_collapsed', False)
        result['run_toolbar_hidden'] = data.get('run_toolbar_hidden', False)
        result['buttons_hidden'] = data.get('buttons_hidden', False)
        result['cursor_visible'] = data.get('cursor_visible', True)
        # 自定义宏 (kb / gp 两池)
        raw_macros = data.get('macros', [])
        if isinstance(raw_macros, list):
            result['macros'] = raw_macros
        raw_gp_macros = data.get('gp_macros', [])
        if isinstance(raw_gp_macros, list):
            result['gp_macros'] = raw_gp_macros
        raw_xmacros = data.get('xmacros', [])
        if isinstance(raw_xmacros, list):
            result['xmacros'] = raw_xmacros
        # 应用池: 加载即校验, 丢弃本机 path 失效的条目 (导入/复制 同理)
        from core.app_scanner import validate_apps
        result['apps'] = validate_apps(data.get('apps', []))
        # 键盘映射: 逐条校验, 丢弃缺 src/dst 的脏数据 (钩子拿到空 src 会静默失效)
        result['key_remaps'] = _validate_key_remaps(data.get('key_remaps', []))
        kre = data.get('key_remap_enabled', True)
        result['key_remap_enabled'] = bool(kre) if isinstance(kre, bool) else True
        # 键盘区域映射 (per-profile)
        from core.key_zones import normalize_zones
        result['key_remap_mode'] = 'zone' if data.get('key_remap_mode') == 'zone' else 'single'
        # 从没设置过区域的方案给一套默认「大板」; 用户删光后保留空列表
        if 'key_zones' in data:
            result['key_zones'] = normalize_zones(data.get('key_zones'))
        else:
            from core.key_zones import default_zones
            result['key_zones'] = default_zones()
        # 手柄辅助输入 (per-profile)
        from engine.gamepad_mapper import normalize_config
        result['gamepad_mapping'] = normalize_config(data.get('gamepad_mapping'))
        # 摄像头辅助 (per-profile)
        from engine.camera_mapper import normalize_config as normalize_camera
        result['camera_assist'] = normalize_camera(data.get('camera_assist'))
        # 模拟模式 (per-profile)
        raw_sim = data.get('sim_mode')
        if raw_sim in ('keyboard', 'gamepad'):
            result['sim_mode'] = raw_sim
        # 外观 (per-profile)
        raw_ws = data.get('wheel_style')
        if isinstance(raw_ws, dict):
            result['wheel_style'] = raw_ws
        raw_cs = data.get('cursor_styles')
        if isinstance(raw_cs, dict):
            result['cursor_styles'] = raw_cs
        raw_bs = data.get('ball_styles')
        if isinstance(raw_bs, dict):
            result['ball_styles'] = raw_bs
        if data.get('cursor_shape') in ('arrow', 'ball'):
            result['cursor_shape'] = data.get('cursor_shape')
        raw_bc = data.get('button_colors')
        if isinstance(raw_bc, dict):
            result['button_colors'] = raw_bc
        raw_sl = data.get('switch_layouts')
        if isinstance(raw_sl, dict):
            result['switch_layouts'] = {k: v for k, v in raw_sl.items() if isinstance(v, dict)}
        # 宏池统一迁移: macros/gp_macros → xmacros (含按钮/轮盘绑定改写)
        _migrate_to_xmacros(result)
        logger.info(f"配置加载成功: {filepath}")
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        logger.error(f"配置文件格式错误: {filepath}: {e}")
    except (FileNotFoundError, PermissionError, OSError) as e:
        logger.error(f"配置文件读取失败: {filepath}: {e}")
    except (ValueError, KeyError, IndexError) as e:
        logger.error(f"配置数据解析错误: {filepath}: {e}")
    except Exception as e:
        logger.warning(f"配置加载未知错误: {filepath}: {e}")
    return result


def _clean_sector_for_save(sec: dict) -> dict:
    """清理轮盘扇区的运行时字段。"""
    return {k: v for k, v in sec.items()
            if k not in RUNTIME_FIELDS and k != 'deleted'}


def save_config_to_file(filepath: str, *, geometry, transparency, buttons,
                        ball_x=None, ball_y=None, click_through=False,
                        wheel_visible=False, wheel_sectors=None,
                        wheel_enlarged=False,
                        wheel_mode=None,
                        wheel_offset=0,
                        wheel_x=0,
                        wheel_y=0,
                        wheel_center_ring=None,
                        wheel_inner_ring=None,
                         wheel_center_ring_visible=True,
                        wheel_middle_ring_visible=True,
                         wheel_outer_sectors=None,
                         run_toolbar_x=None,
                         run_toolbar_y=None,
                         grid_size=None,
                         scene_scale=None,
                         coord_format=None,
                         coord_system=None,
                         voice_enabled=None,
                         voice_language=None,
                         voice_commands=None,
                         voice_mic_device=None,
                         voice_auto_start=None,
                         voice_chunk_size=None,
                         voice_mode=None,
                         voice2_bindings=None,
                         voice2_phrases=None,
                         bubble_x=None,
                         bubble_y=None,
                         bubble_collapsed=False,
                         run_toolbar_hidden=False,
                         buttons_hidden=False,
                         cursor_visible=True,
                         macros=None,
                         gp_macros=None,
                         xmacros=None,
                         apps=None,
                         key_remaps=None,
                         key_remap_enabled=None,
                         gamepad_mapping=None,
                         camera_assist=None,
                         key_remap_mode=None,
                         key_zones=None,
                         sim_mode=None,
                         wheel_style=None,
                         cursor_styles=None,
                         ball_styles=None,
                         cursor_shape=None,
                         button_colors=None,
                         switch_layouts=None) -> bool:
    """保存配置到指定文件。"""
    # Bug 5 fix: geometry 为 None 时使用当前屏幕尺寸作为 fallback
    if geometry is None:
        try:
            from PyQt6.QtWidgets import QApplication
            _ps = QApplication.primaryScreen()
            if _ps:
                _geo = _ps.geometry()
                sw, sh = _geo.width(), _geo.height()
            else:
                raise RuntimeError("no primary screen")
            geometry = f"{sw}x{sh}+0+0"
        except Exception:
            geometry = "1920x1080+0+0"
        logger.warning(f"geometry 为空，使用 fallback: {geometry}")

    geo_to_save = geometry
    try:
        wh = geometry.split('+')[0].split('x')
        w, h = int(wh[0]), int(wh[1])
        if w >= MIN_WINDOW_SIZE and h >= MIN_WINDOW_SIZE:
            geo_to_save = geometry
    except Exception:
        pass

    clean_btns = [_clean_button_for_save(b) for b in buttons if not b.get('deleted')]

    # 清理轮盘扇区运行时字段
    clean_sectors = None
    if wheel_sectors:
        clean_sectors = [_clean_sector_for_save(s) for s in wheel_sectors]

    data = {
        'coord_system': 'center',
        'geometry': geo_to_save,
        'transparency': transparency,
        'buttons': clean_btns,
        'ball_x': ball_x,
        'ball_y': ball_y,
        'click_through': PT_ON if click_through == 'pt_block' else click_through,
        'wheel_visible': wheel_visible,
        'wheel_enlarged': wheel_enlarged,
        'wheel_center_ring_visible': wheel_center_ring_visible,
        'wheel_middle_ring_visible': wheel_middle_ring_visible,
        'run_toolbar_x': run_toolbar_x,
        'run_toolbar_y': run_toolbar_y,
        'bubble_x': bubble_x,
        'bubble_y': bubble_y,
        'bubble_collapsed': bubble_collapsed,
        'run_toolbar_hidden': run_toolbar_hidden,
        'buttons_hidden': buttons_hidden,
        'cursor_visible': cursor_visible,
    }
    if grid_size is not None:
        data['grid_size'] = grid_size
    if scene_scale is not None:
        data['scene_scale'] = scene_scale
    if coord_format:
        data['coord_format'] = coord_format
    if clean_sectors:
        data['wheel_sectors'] = clean_sectors

    # 轮盘模式与缩放
    if wheel_mode is not None:
        data['wheel_mode'] = wheel_mode
    if wheel_offset:
        data['wheel_offset'] = wheel_offset
    if wheel_x:
        data['wheel_x'] = wheel_x
    if wheel_y:
        data['wheel_y'] = wheel_y

    # 中心圆环按钮
    if wheel_center_ring:
        clean_ring = {k: v for k, v in wheel_center_ring.items()
                      if k not in RUNTIME_FIELDS and k != 'deleted'}
        data['wheel_center_ring'] = clean_ring

    # 内环按钮
    if wheel_inner_ring:
        clean_inner = {k: v for k, v in wheel_inner_ring.items()
                       if k not in RUNTIME_FIELDS and k != 'deleted'}
        data['wheel_inner_ring'] = clean_inner

    # 外八向扇面 (dual 模式)
    if wheel_outer_sectors:
        data['wheel_outer_sectors'] = [_clean_sector_for_save(s) for s in wheel_outer_sectors]

    # 语音识别
    if voice_enabled is not None:
        data['voice_enabled'] = voice_enabled
    if voice_language is not None:
        data['voice_language'] = voice_language
    if voice_commands is not None:
        data['voice_commands'] = voice_commands
    if voice_mic_device is not None:
        data['voice_mic_device'] = voice_mic_device
    if voice_auto_start is not None:
        data['voice_auto_start'] = voice_auto_start
    if voice_chunk_size is not None:
        data['voice_chunk_size'] = voice_chunk_size
    if voice_mode in ('v1', 'v2'):
        data['voice_mode'] = voice_mode
    if isinstance(voice2_bindings, dict):
        data['voice2_bindings'] = voice2_bindings
    if isinstance(voice2_phrases, dict) and voice2_phrases:
        data['voice2_phrases'] = voice2_phrases

    # 自定义宏: 统一池 xmacros + 兼容旧双池 (迁移后旧池为空)
    if macros is not None:
        data['macros'] = macros
    if gp_macros is not None:
        data['gp_macros'] = gp_macros
    if xmacros is not None:
        data['xmacros'] = xmacros
    if apps is not None:
        data['apps'] = apps

    # 键盘映射 (per-profile)
    if key_remaps is not None:
        data['key_remaps'] = _validate_key_remaps(key_remaps)
    if key_remap_enabled is not None:
        data['key_remap_enabled'] = bool(key_remap_enabled)

    # 键盘区域映射 (per-profile)
    if key_remap_mode in ('single', 'zone'):
        data['key_remap_mode'] = key_remap_mode
    if key_zones is not None:
        from core.key_zones import normalize_zones
        data['key_zones'] = normalize_zones(key_zones)

    # 手柄辅助输入 (per-profile)
    if gamepad_mapping is not None:
        from engine.gamepad_mapper import normalize_config
        data['gamepad_mapping'] = normalize_config(gamepad_mapping)

    # 摄像头辅助 (per-profile)
    if camera_assist is not None:
        from engine.camera_mapper import normalize_config as normalize_camera
        data['camera_assist'] = normalize_camera(camera_assist)

    # 模拟模式 (per-profile)
    if sim_mode in ('keyboard', 'gamepad'):
        data['sim_mode'] = sim_mode

    # 外观 (per-profile)
    if isinstance(wheel_style, dict):
        data['wheel_style'] = wheel_style
    if isinstance(cursor_styles, dict):
        data['cursor_styles'] = cursor_styles
    if isinstance(ball_styles, dict):
        data['ball_styles'] = ball_styles
    if cursor_shape in ('arrow', 'ball'):
        data['cursor_shape'] = cursor_shape
    if isinstance(button_colors, dict):
        data['button_colors'] = button_colors
    if isinstance(switch_layouts, dict):
        data['switch_layouts'] = switch_layouts

    try:
        _atomic_write_json(filepath, data)
        logger.info(f"配置保存成功: {filepath}")
        return True
    except (PermissionError, OSError) as e:
        logger.error(f"配置文件写入失败: {filepath}: {e}")
        return False
    except (TypeError, ValueError) as e:
        logger.error(f"配置数据序列化失败: {filepath}: {e}")
        return False
    except Exception as e:
        logger.warning(f"配置保存未知错误: {filepath}: {e}")
        return False


# ─── 方案 CRUD ────────────────────────────────────────────────

def list_profiles() -> list:
    """返回所有方案名称列表。"""
    index = _load_index()
    return index.get("profiles", [DEFAULT_PROFILE_NAME])


def get_active_profile_name() -> str:
    """返回当前活跃方案名。"""
    index = _load_index()
    return index.get("active", DEFAULT_PROFILE_NAME)


def load_profile(name: str) -> dict:
    """加载指定方案。"""
    path = _profile_path(name)
    return load_config_from_file(path)


def save_profile(name: str, cfg_kwargs: dict = None, **kwargs) -> bool:
    """保存方案到文件。

    可以传 cfg_kwargs dict 或 **kwargs。
    """
    path = _profile_path(name)
    if cfg_kwargs:
        kwargs.update(cfg_kwargs)
    return save_config_to_file(path, **kwargs)


def set_active_profile(name: str):
    """设置活跃方案。"""
    index = _load_index()
    if name in index.get("profiles", []):
        index["active"] = name
        _save_index(index)


def _load_default_template() -> dict:
    """从 core/default_profile.json 加载默认方案模板（必须存在）。"""
    if not os.path.exists(DEFAULT_PROFILE_TEMPLATE):
        raise FileNotFoundError(
            f"默认方案模板不存在: {DEFAULT_PROFILE_TEMPLATE}\n"
            "请确保 core/default_profile.json 已包含在打包中。")
    try:
        with open(DEFAULT_PROFILE_TEMPLATE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        logger.info(f"默认方案模板加载成功: {DEFAULT_PROFILE_TEMPLATE}")
        return data
    except json.JSONDecodeError as e:
        raise RuntimeError(f"默认方案模板 JSON 格式错误: {e}")
    except (PermissionError, OSError) as e:
        raise RuntimeError(f"默认方案模板读取失败: {e}")


def create_profile(name: str, from_template: bool = True) -> bool:
    """创建新方案。

    Args:
        name: 方案名称
        from_template: True=从默认模板创建（完整默认布局），
                       False=空白方案（无按钮/轮盘）

    Returns:
        True if created, False if name already exists
    """
    index = _load_index()
    if name in index.get("profiles", []):
        return False

    if from_template:
        # Bug 6 fix: from_template=True → 从默认模板加载完整布局
        template = _load_default_template()
        buttons = [_ensure_button_fields(b) for b in template.get('buttons', [])]
        save_config_to_file(
            _profile_path(name),
            geometry=template.get('geometry', '2560x1440+0+0'),
            transparency=template.get('transparency', DEFAULT_TRANSPARENCY),
            buttons=buttons,
            click_through=template.get('click_through', PT_ON),
            wheel_visible=template.get('wheel_visible', False),
            wheel_sectors=template.get('wheel_sectors', default_wheel_sectors()),
            wheel_enlarged=template.get('wheel_enlarged', True),
            wheel_mode=template.get('wheel_mode', 'large'),
            wheel_center_ring=template.get('wheel_center_ring', default_wheel_center_ring()),
            wheel_center_ring_visible=template.get('wheel_center_ring_visible', True),
            wheel_middle_ring_visible=template.get('wheel_middle_ring_visible', True),
        )
    else:
        # from_template=False → 空白方案（无按钮，仅默认轮盘）
        save_config_to_file(
            _profile_path(name),
            geometry='2560x1440+0+0',
            transparency=DEFAULT_TRANSPARENCY,
            buttons=[],
            click_through=PT_ON,
            wheel_visible=False,
            wheel_sectors=default_wheel_sectors(),
            wheel_enlarged=False,
            wheel_center_ring=default_wheel_center_ring(),
            wheel_center_ring_visible=True,
        )

    index.setdefault("profiles", []).append(name)
    _save_index(index)
    return True


def delete_profile(name: str) -> bool:
    """删除方案。不允许删除当前活跃方案。"""
    index = _load_index()
    if name == index.get("active"):
        return False
    if name not in index.get("profiles", []):
        return False

    index["profiles"].remove(name)
    _save_index(index)

    path = _profile_path(name)
    if os.path.exists(path):
        try:
            os.remove(path)
        except Exception as e:
            logger.error(f"删除方案文件失败: {e}")

    return True


def rename_profile(old_name: str, new_name: str) -> bool:
    """重命名方案。"""
    index = _load_index()
    if old_name not in index.get("profiles", []):
        return False
    if new_name in index.get("profiles", []):
        return False

    # 重命名文件
    old_path = _profile_path(old_name)
    new_path = _profile_path(new_name)
    if os.path.exists(old_path):
        try:
            os.rename(old_path, new_path)
        except Exception as e:
            logger.error(f"重命名方案文件失败: {e}")
            return False

    # 更新索引
    idx = index["profiles"].index(old_name)
    index["profiles"][idx] = new_name
    if index.get("active") == old_name:
        index["active"] = new_name
    _save_index(index)
    # 方案切换按钮里的目标方案 / 放置方案跟着改名, 否则切换会找不到目标
    try:
        from core.profile_switch import rename_profile_refs
        rename_profile_refs(old_name, new_name)
    except Exception as e:
        logger.error(f"更新方案切换按钮的方案名失败: {e}")
    return True


# ─── 导入导出 ─────────────────────────────────────────────────

CAMERA_GESTURES_KEY = '_camera_gestures'      # custom camera gestures carried by an exported profile


def _used_custom_gestures(data: dict) -> dict:
    """slot -> [gesture] from the global gesture library that this profile's camera assist uses."""
    from core import camera_profile
    hands = ((data.get('camera_assist') or {}).get('hands') or {})
    lib = camera_profile.load_library()
    out = {}
    for slot, hand in hands.items():
        if not isinstance(hand, dict) or slot not in lib['hands']:
            continue
        ids = {k[len('custom:'):] for k in list((hand.get('gestures') or {}).keys()) + list(hand.get('disabled') or [])
               if isinstance(k, str) and k.startswith('custom:')}
        found = [g for g in lib['hands'][slot]['gestures'] if g['id'] in ids]
        if found:
            out[slot] = found
    return out


def export_profile(name: str, dest_path: str) -> bool:
    """导出指定方案的 JSON 文件到目标路径。用到的自定义摄像头手势 (全局手势库里的) 一起写进文件,
    换一台电脑导入时也能用 (CAMERA_GESTURES_KEY)。"""
    src = _profile_path(name)
    if not os.path.exists(src):
        logger.error(f"导出失败: 方案文件不存在 {src}")
        return False
    try:
        with open(src, 'r', encoding='utf-8') as f:
            data = json.load(f)
        _strip_pad_ids(data)
        gestures = _used_custom_gestures(data)
        if gestures:
            data[CAMERA_GESTURES_KEY] = gestures
        _add_voice_phrases(data)        # 语音V2 口令文字 (录音不带: 语音库单独导出)
        _atomic_write_json(dest_path, data)
        logger.info(f"方案导出成功: {name} -> {dest_path}（自定义手势 {sum(len(v) for v in gestures.values())} 个）")
        return True
    except Exception as e:
        logger.error(f"方案导出失败: {e}")
        return False


def _merge_custom_gestures(carried) -> int:
    """Add carried custom gestures to the local library (an id already there is kept as it is)."""
    from core import camera_profile
    if not isinstance(carried, dict):
        return 0
    lib = camera_profile.load_library()
    added = 0
    for slot, gestures in carried.items():
        if slot not in lib['hands'] or not isinstance(gestures, list):
            continue
        have = {g['id'] for g in lib['hands'][slot]['gestures']}
        for g in gestures:
            if isinstance(g, dict) and g.get('id') not in have:
                lib['hands'][slot]['gestures'].append(g)
                have.add(g.get('id'))
                added += 1
    if added:
        camera_profile.save_library(lib)
    return added


def _resolve_voice_phrases(data: dict) -> int:
    """Imported profile: 语音V2 mappings whose phrase is here under another id (same text + language)
    are pointed at this computer's phrase; the rest stay 待补录 (see pending_voice_phrases)."""
    from core import voice_library as vl
    try:
        return vl.resolve(data)
    except Exception:  # noqa: BLE001 - a broken voice library never blocks an import
        logger.warning('导入方案: 匹配语音口令失败', exc_info=True)
        return 0


def pending_voice_phrases(name: str) -> list:
    """语音V2 phrases this profile maps that have no recordings on this computer (待补录)."""
    from core import voice_library as vl
    try:
        return vl.pending(load_profile(name))
    except Exception:  # noqa: BLE001
        logger.warning('读取待补录口令失败', exc_info=True)
        return []


def import_profile(src_path: str) -> str | None:
    """从外部 JSON 文件导入方案。

    自动以文件名（去扩展名）作为方案名，若重名则添加后缀。
    Returns: 新方案名，失败返回 None。
    """
    if not os.path.exists(src_path):
        logger.error(f"导入失败: 文件不存在 {src_path}")
        return None

    # 读取并验证 JSON
    try:
        with open(src_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, dict) or 'buttons' not in data:
            logger.error("导入失败: JSON 格式无效（缺少 buttons 字段）")
            return None
    except Exception as e:
        logger.error(f"导入失败: {e}")
        return None

    # 确定方案名
    base_name = os.path.splitext(os.path.basename(src_path))[0]
    name = base_name
    index = _load_index()
    profiles = index.get("profiles", [])
    counter = 1
    while name in profiles:
        name = f"{base_name}_{counter}"
        counter += 1

    # 写入 profiles 目录 (带来的自定义摄像头手势并入本机手势库, 不留在方案文件里)
    dest = _profile_path(name)
    try:
        carried = data.pop(CAMERA_GESTURES_KEY, None)
        _strip_pad_ids(data)            # someone else's controller ids never land on this PC
        _resolve_voice_phrases(data)
        _atomic_write_json(dest, data)
        if carried:
            logger.info('导入方案带来的自定义手势: 新增 %d 个', _merge_custom_gestures(carried))
    except Exception as e:
        logger.error(f"导入复制文件失败: {e}")
        return None

    # 更新索引
    profiles.append(name)
    index["profiles"] = profiles
    _save_index(index)
    logger.info(f"方案导入成功: {src_path} -> {name}")
    return name


# ─── 兼容接口 (旧 API) ───────────────────────────────────────

def load_config(filepath: str = None) -> dict:
    """兼容旧接口。"""
    return load_config_from_file(filepath or CONFIG_FILE)


def save_config(filepath: str = None, **kwargs) -> bool:
    """兼容旧接口。"""
    return save_config_to_file(filepath or CONFIG_FILE, **kwargs)


# ─── 全局快捷键配置 ──────────────────────────────────────────

def load_hotkeys() -> dict:
    """加载全局快捷键配置。不存在则返回默认值。"""
    result = copy.deepcopy(DEFAULT_HOTKEYS)
    if not os.path.exists(HOTKEYS_FILE):
        return result
    try:
        with open(HOTKEYS_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        for k in DEFAULT_HOTKEYS:
            if k in data:
                result[k] = data[k]
        # 保留 language 字段（不在 DEFAULT_HOTKEYS 中）
        if 'language' in data:
            result['language'] = data['language']
        # 保留 cursor_styles / ball_styles / cursor_shape 字段 (全局光标配置)
        if 'cursor_styles' in data:
            result['cursor_styles'] = data['cursor_styles']
        if 'ball_styles' in data:
            result['ball_styles'] = data['ball_styles']
        if data.get('cursor_shape') in ('arrow', 'ball'):
            result['cursor_shape'] = data['cursor_shape']
        if 'button_colors' in data:
            result['button_colors'] = data['button_colors']
        # 保留 sim_mode (作为 per-profile sim_mode 缺失时的全局回退) 与 gamepad_install_seen (全局)
        if 'sim_mode' in data:
            result['sim_mode'] = data['sim_mode']
        if 'gamepad_install_seen' in data:
            result['gamepad_install_seen'] = data['gamepad_install_seen']
        # 编辑工具栏上次选择的输入形态标签 (全局)
        if data.get('toolbar_input_tab') in ('mouse', 'voice', 'keyboard', 'gamepad', 'camera'):
            result['toolbar_input_tab'] = data['toolbar_input_tab']
        # 保留 wheel_style (方向盘样式: variant + color, 全局)
        if 'wheel_style' in data:
            result['wheel_style'] = data['wheel_style']
        logger.info(f"快捷键配置加载成功: {HOTKEYS_FILE}")
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        logger.error(f"快捷键配置格式错误: {e}")
    except (FileNotFoundError, PermissionError, OSError) as e:
        logger.error(f"快捷键配置读取失败: {e}")
    except Exception as e:
        logger.warning(f"快捷键配置加载未知错误: {e}")
    return result


def save_hotkeys(hotkeys: dict) -> bool:
    """保存全局快捷键配置（合并写入，保留 language 等额外字段）。"""
    try:
        # 先读取现有文件，合并保存（避免丢失 language 等字段）
        existing = {}
        if os.path.exists(HOTKEYS_FILE):
            try:
                with open(HOTKEYS_FILE, 'r', encoding='utf-8') as f:
                    existing = json.load(f)
            except Exception:
                pass
        existing.update(hotkeys)
        existing.pop('pt_block', None)
        _atomic_write_json(HOTKEYS_FILE, existing)
        logger.info(f"快捷键配置保存成功: {HOTKEYS_FILE}")
        return True
    except Exception as e:
        logger.error(f"快捷键配置保存失败: {e}")
        return False


# ─── 打包全部配置 (方案管理 → 打包全部配置) ─────────────────────────────

# 全局设置里和方案一起才完整的部分; 缓存、更新检查记录、问题反馈的本机密钥 (cloud.json) 不打包
PACK_SETTINGS = ('hotkeys.json', 'profile_switches.json', 'camera_calibration.json', 'camera_gestures.json',
                 'camera_motion/fingers-left.json', 'camera_motion/fingers-right.json',   # 手指动作的原始录制
                 'camera_motion/move-left.json', 'camera_motion/move-right.json')         # 移动姿态的原始录制
PACK_FORMAT = 'teggtouch.pack/1'
PACK_MAX_BYTES = 200 * 1024 * 1024


def export_all(dest_zip: str) -> int:
    """把 profiles/ 下所有方案、PACK_SETTINGS 和语音V2 语音库 (口令 + 录音, 不含环境音/麦克风)
    打成一个 zip; 返回打包的方案数。"""
    import json as _json
    import time as _time
    import zipfile
    from core.constants import APP_VERSION
    settings_dir = os.path.dirname(HOTKEYS_FILE)
    profiles = 0
    tmp = dest_zip + '.tmp'
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as zf:
        if os.path.isdir(PROFILES_DIR):
            for name in sorted(os.listdir(PROFILES_DIR)):
                path = os.path.join(PROFILES_DIR, name)
                if name.endswith('.json') and os.path.isfile(path):
                    zf.writestr(f'profiles/{name}', _profile_bytes(path))
                    if not name.startswith('_'):
                        profiles += 1
        for name in PACK_SETTINGS:
            path = os.path.join(settings_dir, name)
            if os.path.isfile(path):
                zf.write(path, f'settings/{name}')
        voice = _pack_voice_library(zf)
        zf.writestr('teggtouch-pack.json', _json.dumps({
            'format': PACK_FORMAT, 'app': APP_VERSION,
            'created': _time.strftime('%Y-%m-%d %H:%M:%S'), 'profiles': profiles, 'voice_phrases': voice},
            ensure_ascii=False, indent=2))
    os.replace(tmp, dest_zip)
    logger.info('打包全部配置: %d 个方案, %d 句语音口令 → %s', profiles, voice, dest_zip)
    return profiles


def _pack_voice_library(zf) -> int:
    from core import voice_library as vl
    try:
        return vl.write_into(zf, 'settings/')
    except Exception:  # noqa: BLE001 - a broken voice library never blocks the pack
        logger.warning('打包全部配置: 语音库打包失败', exc_info=True)
        return 0


def read_pack(src_zip: str) -> dict:
    """Check a pack made by export_all: {'profiles': [names], 'settings': [names], 'app': version,
    'voice_phrases': n}.
    Raises ValueError with a readable reason. Only the known files are looked at (no other paths)."""
    import json as _json
    import zipfile
    try:
        zf = zipfile.ZipFile(src_zip)
    except (OSError, zipfile.BadZipFile) as e:
        raise ValueError(f'不是有效的压缩包：{e}')
    with zf:
        names = set(zf.namelist())
        if 'teggtouch-pack.json' not in names:
            raise ValueError('不是蛋挞的配置包（缺少 teggtouch-pack.json）')
        meta = _json.loads(zf.read('teggtouch-pack.json').decode('utf-8'))
        if meta.get('format') != PACK_FORMAT:
            raise ValueError('配置包格式不对')
        if sum(i.file_size for i in zf.infolist()) > PACK_MAX_BYTES:
            raise ValueError('配置包太大')
        profiles = sorted(n[len('profiles/'):-len('.json')] for n in names
                          if n.startswith('profiles/') and n.endswith('.json') and n.count('/') == 1
                          and not n[len('profiles/'):].startswith('_') and '..' not in n and '\\' not in n)
        settings = [s for s in PACK_SETTINGS if f'settings/{s}' in names]
        from core import voice_library as vl
        try:
            voice = len(vl.read_zip(zf, 'settings/'))
        except ValueError:
            voice = 0
    return {'profiles': profiles, 'settings': settings, 'app': meta.get('app', ''), 'voice_phrases': voice}


def import_all(src_zip: str) -> dict:
    """导入配置包: back up the current settings first (settings/backups/), then write the pack's
    profiles (same names are replaced, other local profiles stay, new ones join the list) and its
    global settings. The voice library is merged (phrases already here stay), before the profiles so
    their mappings find it. Returns {'profiles': n, 'settings': [...], 'voice': {...}, 'backup': path}."""
    import json as _json
    import time as _time
    import zipfile
    info = read_pack(src_zip)
    settings_dir = os.path.dirname(HOTKEYS_FILE)
    backup_dir = os.path.join(settings_dir, 'backups')
    os.makedirs(backup_dir, exist_ok=True)
    backup = os.path.join(backup_dir, 'before-import-' + _time.strftime('%Y%m%d-%H%M%S') + '.zip')
    export_all(backup)
    index = _load_index()
    names = list(index.get('profiles', []))
    imported = 0
    with zipfile.ZipFile(src_zip) as zf:
        voice = {'added': 0, 'kept': 0, 'bad': 0}
        if info.get('voice_phrases'):
            from core import voice_library as vl
            try:
                voice = vl.merge_from(zf, 'settings/')
            except Exception:  # noqa: BLE001
                logger.warning('导入配置包: 语音库导入失败', exc_info=True)
        for name in info['profiles']:
            data = _json.loads(zf.read(f'profiles/{name}.json').decode('utf-8'))
            if not isinstance(data, dict) or 'buttons' not in data:
                logger.warning('导入配置包: 跳过无效方案 %s', name)
                continue
            _strip_pad_ids(data)
            _resolve_voice_phrases(data)
            _atomic_write_json(_profile_path(name), data)
            if name not in names:
                names.append(name)
            imported += 1
        for name in info['settings']:
            dest = os.path.join(settings_dir, *name.split('/'))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest + '.tmp', 'wb') as out:
                out.write(zf.read(f'settings/{name}'))
            os.replace(dest + '.tmp', dest)
    index['profiles'] = names
    if index.get('active') not in names and names:
        index['active'] = names[0]
    _save_index(index)
    logger.info('导入配置包: %d 个方案, 设置 %s, 之前的配置备份在 %s', imported, info['settings'], backup)
    return {'profiles': imported, 'settings': info['settings'], 'voice': voice, 'backup': backup}
