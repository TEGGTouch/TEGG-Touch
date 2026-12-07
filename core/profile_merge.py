"""
TEGG Touch - core/profile_merge.py
Copying parts of one profile into another (方案管理 → 复制方案).

Categories (the same grouping the edit toolbar uses, 「你的硬件是」):
  kb      virtual keys, keyboard type (normal / center band) + the center wheel
  gp      virtual keys, gamepad type (gp_button / gp_stick / gp_wheel)
  voice   语音 commands + settings, and 语音V2: which version, phrase mapping, words of mapped phrases
  remap   键盘辅助输入: key remap switch + mode, key_remaps, key_zones
  pad     手柄辅助输入: gamepad_mapping (sticks, buttons, gyro) — always replaced as a whole
  cam     摄像头辅助: camera_assist — always replaced as a whole
  global  window / opacity / scale / sim mode / run toolbar position / appearance — always replaced

Macros (the unified xmacros pool) travel with whatever references them: every `xmacro:Name`
used by the copied parts (and by the macros they call) is brought along. A same-named macro
with different steps in the target is kept; the copied one is renamed Name_2, Name_3 … and the
copied references are rewritten to the new name.
"""

from __future__ import annotations

import copy
import json

KB, GP, VOICE, REMAP, PAD, CAM, GLOBAL = 'kb', 'gp', 'voice', 'remap', 'pad', 'cam', 'global'
ALL = (KB, GP, VOICE, REMAP, PAD, CAM, GLOBAL)
WHOLE = {PAD, CAM, GLOBAL}          # no append meaning: always replaced

GP_TYPES = {'gp_button', 'gp_stick', 'gp_wheel'}
WHEEL_FIELDS = ('wheel_visible', 'wheel_enlarged', 'wheel_mode', 'wheel_offset', 'wheel_x', 'wheel_y',
                'wheel_sectors', 'wheel_center_ring', 'wheel_inner_ring', 'wheel_outer_sectors',
                'wheel_center_ring_visible', 'wheel_middle_ring_visible')
VOICE_FIELDS = ('voice_enabled', 'voice_language', 'voice_commands', 'voice_mic_device',
                'voice_auto_start', 'voice_chunk_size')
VOICE2_FIELDS = ('voice_mode', 'voice2_bindings', 'voice2_phrases')   # recordings stay in the global library
REMAP_FIELDS = ('key_remap_enabled', 'key_remap_mode', 'key_remaps', 'key_zones')
GLOBAL_FIELDS = ('geometry', 'transparency', 'click_through', 'grid_size', 'scene_scale', 'sim_mode',
                 'run_toolbar_x', 'run_toolbar_y', 'wheel_style', 'cursor_styles', 'ball_styles',
                 'cursor_shape', 'button_colors')


def is_gp_button(button: dict) -> bool:
    return button.get('type') in GP_TYPES


# ── macro references ──────────────────────────────────────────────────────────────────────
def macro_refs(obj) -> set[str]:
    """Names in every `xmacro:Name` token anywhere inside obj (strings split on '+')."""
    found = set()
    if isinstance(obj, dict):
        for value in obj.values():
            found |= macro_refs(value)
    elif isinstance(obj, list):
        for value in obj:
            found |= macro_refs(value)
    elif isinstance(obj, str) and 'xmacro:' in obj:
        for part in obj.split('+'):
            part = part.strip()
            if part.startswith('xmacro:') and part[7:]:
                found.add(part[7:])
    return found


def rename_refs(obj, names: dict):
    """Rewrite `xmacro:Old` → `xmacro:New` everywhere inside obj (returns a new object)."""
    if not names:
        return obj
    if isinstance(obj, dict):
        return {key: rename_refs(value, names) for key, value in obj.items()}
    if isinstance(obj, list):
        return [rename_refs(value, names) for value in obj]
    if isinstance(obj, str) and 'xmacro:' in obj:
        parts = []
        for part in obj.split('+'):
            stripped = part.strip()
            if stripped.startswith('xmacro:') and stripped[7:] in names:
                part = part.replace(stripped, 'xmacro:' + names[stripped[7:]])
            parts.append(part)
        return '+'.join(parts)
    return obj


def _needed_macros(parts, pool: dict) -> list[str]:
    """Macros referenced by the copied parts, plus the macros those call (in pool order)."""
    wanted, queue = set(), list(macro_refs(parts))
    while queue:
        name = queue.pop()
        if name in wanted or name not in pool:
            continue
        wanted.add(name)
        queue.extend(macro_refs(pool[name].get('steps', [])) - wanted)
    return [name for name in pool if name in wanted]


def _same(a, b) -> bool:
    return json.dumps(a, sort_keys=True, ensure_ascii=False) == json.dumps(b, sort_keys=True, ensure_ascii=False)


def _bring_macros(copied, src: dict, merged: dict):
    """Add the macros `copied` needs to merged['xmacros']; returns `copied` with references renamed."""
    src_pool = {m.get('name'): m for m in (src.get('xmacros') or []) if m.get('name')}
    needed = _needed_macros(copied, src_pool)
    if not needed:
        return copied
    target = list(merged.get('xmacros') or [])
    by_name = {m.get('name'): m for m in target if m.get('name')}
    names = {}
    added_names = set()
    for name in needed:
        macro = src_pool[name]
        if name in by_name and _same(by_name[name], macro):
            continue
        new = name
        index = 2
        while new in by_name:
            if _same({**by_name[new], 'name': name}, macro):
                break
            new = f'{name}_{index}'
            index += 1
        if new != name:
            names[name] = new
        if new not in by_name:
            added = copy.deepcopy(macro)
            added['name'] = new
            target.append(added)
            by_name[new] = added
            added_names.add(new)
    # steps of the macros we added may call renamed macros too
    target = [rename_refs(m, names) if m.get('name') in added_names else m for m in target]
    merged['xmacros'] = target
    return rename_refs(copied, names)


# ── merge ─────────────────────────────────────────────────────────────────────────────────
def merge(src: dict, dst: dict, categories, mode: str) -> dict:
    """Copy the chosen categories of src into dst. mode: 'append' | 'overwrite'.
    pad / cam / global are always replaced; append skips the center wheel (the target keeps its own)."""
    categories = set(categories)
    merged = copy.deepcopy(dst)
    src = copy.deepcopy(src)
    buttons = list(merged.get('buttons') or [])

    if KB in categories:
        kb = _bring_macros([b for b in src.get('buttons') or [] if not is_gp_button(b)], src, merged)
        if mode == 'overwrite':
            buttons = [b for b in buttons if is_gp_button(b)] + kb
            wheel = _bring_macros({k: src[k] for k in WHEEL_FIELDS if k in src}, src, merged)
            merged.update(wheel)
        else:
            buttons = buttons + kb

    if GP in categories:
        gp = _bring_macros([b for b in src.get('buttons') or [] if is_gp_button(b)], src, merged)
        buttons = ([b for b in buttons if not is_gp_button(b)] + gp) if mode == 'overwrite' else buttons + gp
    merged['buttons'] = buttons

    if VOICE in categories:
        part = _bring_macros({k: src[k] for k in VOICE_FIELDS + VOICE2_FIELDS if k in src}, src, merged)
        if mode == 'overwrite':
            merged.update(part)
        else:
            merged['voice_commands'] = list(merged.get('voice_commands') or []) + list(part.get('voice_commands') or [])
            _append_voice2(merged, part)

    if REMAP in categories:
        part = _bring_macros({k: src[k] for k in REMAP_FIELDS if k in src}, src, merged)
        if mode == 'overwrite':
            merged.update(part)
        else:
            merged['key_remaps'] = _append_remaps(merged.get('key_remaps') or [], part.get('key_remaps') or [])
            merged['key_zones'] = _append_zones(merged.get('key_zones') or [], part.get('key_zones') or [])

    if PAD in categories and 'gamepad_mapping' in src:
        merged['gamepad_mapping'] = _bring_macros(src['gamepad_mapping'], src, merged)
    if CAM in categories and 'camera_assist' in src:
        merged['camera_assist'] = _bring_macros(src['camera_assist'], src, merged)
    if GLOBAL in categories:
        merged.update({k: src[k] for k in GLOBAL_FIELDS if k in src})
    return merged


def _append_voice2(merged: dict, part: dict):
    """语音V2 append: add the phrases the target has no key for yet (with their words); the target keeps
    its own version choice and its existing phrase settings."""
    extra = part.get('voice2_bindings')
    if not isinstance(extra, dict) or not extra:
        return
    binds = dict(merged.get('voice2_bindings') or {}) if isinstance(merged.get('voice2_bindings'), dict) else {}
    words = dict(merged.get('voice2_phrases') or {}) if isinstance(merged.get('voice2_phrases'), dict) else {}
    src_words = part.get('voice2_phrases') if isinstance(part.get('voice2_phrases'), dict) else {}
    for eid, b in extra.items():
        if isinstance(b, dict) and b.get('keys') and not (binds.get(eid) or {}).get('keys'):
            binds[eid] = b
            if eid in src_words:
                words[eid] = src_words[eid]
    merged['voice2_bindings'] = binds
    if words:
        merged['voice2_phrases'] = words


def _append_remaps(target: list, extra: list) -> list:
    """Add mappings for keys the target does not map yet (one mapping per source key)."""
    used = {str(r.get('src', '')).lower() for r in target}
    out = list(target)
    for remap in extra:
        key = str(remap.get('src', '')).lower()
        if key and key not in used:
            out.append(remap)
            used.add(key)
    return out


def _append_zones(target: list, extra: list) -> list:
    """Add zones with new ids; keys already in a target zone stay there (a key has one zone)."""
    used = {str(k).lower() for zone in target for k in zone.get('keys', [])}
    next_id = max([int(z.get('id', 0) or 0) for z in target] + [0]) + 1
    out = list(target)
    for zone in extra:
        keys = [k for k in zone.get('keys', []) if str(k).lower() not in used]
        if not keys:
            continue
        added = dict(zone, id=next_id, keys=keys)
        next_id += 1
        used |= {str(k).lower() for k in keys}
        out.append(added)
    return out
