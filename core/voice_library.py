"""语音V2: global voice library + per-profile mapping helpers (no numpy; the recogniser lives in the
voice-model add-on).

settings/voice_library.json::

    {"format": "tegg.voice-library", "version": 1,
     "entries": [{"id": "<uuid>", "text": "跳", "lang": "zh" | "en",
                  "takes": ["<id>-1.wav", "<id>-2.wav", "<id>-3.wav"], "created": "2026-12-05"}],
     "ambient": "ambient.wav" | "",
     "level": "stable" | "normal" | "sensitive",
     "mic": "" (system default) | device name,
     "lang": "" (follow the UI language) | "zh" | "en"}       # 录音语言, global

settings/voice_library/*.wav   16 kHz mono 16-bit recordings
settings/voice_library/cache/  template features (rebuilt when a take, the ambient or the model changes)

Per profile (config): voice_mode 'v1' | 'v2', voice2_bindings {entry_id: {keys, action, mode}},
voice2_phrases {entry_id: {text, lang}} (the words of every mapped phrase, without recordings).
The library is shared by every profile; bindings are per profile (same sound, different key per game).

Moving between computers: a profile carries its mapping + voice2_phrases but never recordings. On another
computer a mapped phrase is found by id, else by the same text + language (entry_for / resolve); one found
by neither is 待补录 (pending): the mapping keeps it and asks for its 3 takes, recorded under the same id.
The library moves on its own (export_zip / import_zip, and inside 打包全部配置): phrases + takes only, never
the ambient clip or the microphone (they belong to the room / computer). 'deleted' remembers ids removed
with 「从库中删除」 so their mappings in other profiles do not come back as pending.

A phrase always comes with its recordings: an entry exists only once all TAKES takes are recorded
(drafts with fewer takes are dropped on save / load). There are no pre-seeded presets; PRESETS are only
the suggestions the first-run guide offers.

Recording language (录音语言): one at a time. Each phrase keeps the language it was recorded in; mapping,
library, test, runtime and the first-run guide only use phrases of the current language (bindings of the
other language stay in the profiles, hidden). Chinese runs on the voice-model add-on, English needs the
voice-model-en pack as well. Ambient clip, level and microphone are shared.

Binding modes: 'key' (keys + click / press / release / auto — short sound = click, long sound = press, released
when the sound ends (hold 'voice') or by 取消操作 (hold 'cancel')), 'recenter' (keys 'recenter:<target>'),
'cancel' (keys 'cancel:last' | 'cancel:all': release the last / every key a voice command pressed).
"""

import logging
import os
import uuid
from datetime import date

log = logging.getLogger(__name__)

FORMAT = 'tegg.voice-library'
TAKES = 3                       # takes per phrase (a phrase exists only with all of them)
SR = 16000
LEVELS = ('stable', 'normal', 'sensitive')
# suggestions the first-run guide offers (one per line, editable); nothing is created until recorded
PRESETS = ('走', '后退', '停', '左', '右', '跳', '蹲', '打', '防', '闪', '喝药', '背包', '地图')
PRESETS_EN = ('jump', 'run', 'stop', 'left', 'right', 'up', 'down', 'fire', 'reload', 'crouch',
              'map', 'bag', 'heal', 'dodge', 'attack', 'open map')
LANGS = ('zh', 'en')
EN_ADDON = "voice-model-en"
CANCEL_SCOPES = ('last', 'all')
HOLD_MODES = ('voice', 'cancel', 'time')   # 自动 + long sound stops: when the sound ends | at 取消操作 | after stop_s
LONG_EFFECTS = ('press', 'repeat')         # 自动 + long sound: hold the key | click it again and again (连击)
# how long a click (点击, and 自动's short sound) holds the key: movement keys need a real hold or the game only
# turns the character (影之刃零), other keys a quick tap
MOVE_KEYS = frozenset({'w', 'a', 's', 'd', 'up', 'down', 'left', 'right'})
CLICK_MS = (30, 1000)
CLICK_MS_TAP, CLICK_MS_MOVE = 50, 300
REPEAT_MS = (50, 1000)
REPEAT_MS_DEFAULT = 120
STOP_S = (0.5, 10.0)
STOP_S_DEFAULT = 2.0
# 长音判定 (global): how much longer than a phrase's normal length a sound must be to count as long
LONG_LEVELS = {'fast': 1.3, 'normal': 1.6, 'stable': 2.0}
LONG_MIN_S = 0.45                          # (same as the add-on's recognizer.LONG_MIN)
PHRASES_KEY = 'voice2_phrases'             # profile: {entry id: {text, lang}} of its mapped phrases
DELETED_KEEP = 500                         # ids removed with 「从库中删除」 remembered (never pending again)
PACK_FORMAT = 'tegg.voice-library-pack/1'  # 导出语音库 zip
PACK_META = 'tegg-voice-pack.json'
TAKE_MAX_BYTES = 8 * 1024 * 1024           # one take in an imported zip (a 3 s take is ~100 KB)
PACK_MAX_BYTES = 200 * 1024 * 1024


def default_click_ms(keys: str) -> int:
    return CLICK_MS_MOVE if (keys or '').strip().lower() in MOVE_KEYS else CLICK_MS_TAP


def click_ms(binding: dict) -> int:
    """the click hold of a phrase: its own setting, else the default for its key"""
    v = (binding or {}).get('click_ms')
    return v if isinstance(v, int) else default_click_ms((binding or {}).get('keys', ''))


def long_factor(lib: dict = None) -> float:
    lib = lib if lib is not None else load()
    return LONG_LEVELS.get(lib.get('long_level'), LONG_LEVELS['normal'])


def long_threshold(normal_s: float, factor: float) -> float:
    return max(LONG_MIN_S, factor * normal_s)


def _num(v, lo, hi, kind):
    try:
        v = kind(v)
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi else None


def _settings_dir() -> str:
    from core.constants import APP_DIR
    return os.path.join(APP_DIR, 'settings')


def library_path() -> str:
    return os.path.join(_settings_dir(), 'voice_library.json')


def audio_dir() -> str:
    return os.path.join(_settings_dir(), 'voice_library')


def cache_dir() -> str:
    return os.path.join(audio_dir(), 'cache')


def _read(path):
    import json
    try:
        with open(path, encoding='utf-8') as source:
            return json.load(source)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        log.warning('语音库: 读取失败 %s', path, exc_info=True)
        return None


def _write(path, data):
    from core.config_manager import _atomic_write_json
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _atomic_write_json(path, data)


def new_entry(text: str, lang: str = 'zh') -> dict:
    """A draft: it only reaches the library file once all TAKES takes are recorded."""
    return {'id': uuid.uuid4().hex[:12], 'text': text.strip(), 'lang': lang if lang in LANGS else 'zh',
            'takes': [], 'created': date.today().isoformat()}


def default_library() -> dict:
    return {'format': FORMAT, 'version': 1, 'entries': [], 'ambient': '', 'level': 'normal', 'long_level': 'normal',
            'mic': '', 'lang': '', 'deleted': []}


# ── recording language ───────────────────────────────────────────────────

def ui_lang() -> str:
    from core.i18n import get_lang
    return 'zh' if (get_lang() or 'zh').startswith('zh') else 'en'


def current_lang(lib: dict = None) -> str:
    """the user's choice, or the UI language while they have not chosen"""
    lib = lib if lib is not None else load()
    return lib.get('lang') if lib.get('lang') in LANGS else ui_lang()


def entries_of(lib: dict, lang: str = None) -> list:
    lang = lang or current_lang(lib)
    return [e for e in lib['entries'] if e.get('lang', 'zh') == lang]


def presets(lang: str) -> tuple:
    return PRESETS_EN if lang == 'en' else PRESETS


def lang_ready(lang: str) -> bool:
    """English also needs the English pack."""
    if lang != 'en':
        return True
    try:
        from core import addons
        return addons.status(EN_ADDON) == 'ready'
    except Exception:  # noqa: BLE001
        return False


def normalize(raw) -> dict:
    if not isinstance(raw, dict) or raw.get('format') != FORMAT:
        return default_library()
    out = {'format': FORMAT, 'version': 1, 'entries': [], 'ambient': '', 'level': 'normal', 'long_level': 'normal',
           'mic': '', 'lang': '', 'deleted': []}
    seen = set()
    for e in raw.get('entries', []):
        if not isinstance(e, dict):
            continue
        text = str(e.get('text', '')).strip()
        eid = str(e.get('id', '')).strip()
        if not text or not eid or eid in seen:
            continue
        takes = [t for t in e.get('takes', []) if isinstance(t, str) and t.endswith('.wav') and os.sep not in t and '/' not in t]
        if len(takes) < TAKES:                  # text without its recordings is not a phrase
            continue
        seen.add(eid)
        lang = e.get('lang') if e.get('lang') in LANGS else ('zh' if has_cjk(text) else 'en')
        out['entries'].append({'id': eid, 'text': text, 'lang': lang, 'takes': takes,
                               'created': str(e.get('created', ''))})
    amb = raw.get('ambient', '')
    out['ambient'] = amb if isinstance(amb, str) and amb.endswith('.wav') and '/' not in amb else ''
    out['level'] = raw.get('level') if raw.get('level') in LEVELS else 'normal'
    out['long_level'] = raw.get('long_level') if raw.get('long_level') in LONG_LEVELS else 'normal'
    out['mic'] = raw.get('mic') if isinstance(raw.get('mic'), str) else ''
    out['lang'] = raw.get('lang') if raw.get('lang') in LANGS else ''
    gone = raw.get('deleted') if isinstance(raw.get('deleted'), list) else []
    out['deleted'] = [x for x in gone if isinstance(x, str) and x not in seen][-DELETED_KEEP:]
    return out


def load() -> dict:
    return normalize(_read(library_path()))


def save(lib: dict):
    _write(library_path(), normalize(lib))


def find(lib: dict, eid: str):
    return next((e for e in lib['entries'] if e['id'] == eid), None)


def find_text(lib: dict, text: str, lang: str = None):
    t = text.strip()
    return next((e for e in lib['entries'] if e['text'] == t and (lang is None or e.get('lang', 'zh') == lang)), None)


def take_paths(entry: dict) -> list:
    return [os.path.join(audio_dir(), t) for t in entry.get('takes', [])
            if os.path.exists(os.path.join(audio_dir(), t))]


def ambient_path(lib: dict) -> str:
    p = os.path.join(audio_dir(), lib['ambient']) if lib.get('ambient') else ''
    return p if p and os.path.exists(p) else ''


def has_ambient(lib: dict) -> bool:
    return bool(ambient_path(lib))


def write_wav(path: str, pcm: bytes):
    import wave
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.part'
    with wave.open(tmp, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm)
    os.replace(tmp, path)


def add_take(lib: dict, eid: str, pcm: bytes, replace_index=None) -> str:
    """Save one recording of an entry; returns the file name. Keeps at most TAKES takes."""
    e = find(lib, eid)
    if e is None:
        raise KeyError(eid)
    name = f'{eid}-{uuid.uuid4().hex[:6]}.wav'
    write_wav(os.path.join(audio_dir(), name), pcm)
    if replace_index is not None and 0 <= replace_index < len(e['takes']):
        _remove_file(e['takes'][replace_index])
        e['takes'][replace_index] = name
    else:
        e['takes'].append(name)
        while len(e['takes']) > TAKES:
            _remove_file(e['takes'].pop(0))
    return name


def clear_takes(lib: dict, eid: str):
    e = find(lib, eid)
    if e:
        for t in e['takes']:
            _remove_file(t)
        e['takes'] = []


def set_ambient(lib: dict, pcm: bytes) -> str:
    name = f'ambient-{uuid.uuid4().hex[:6]}.wav'
    write_wav(os.path.join(audio_dir(), name), pcm)
    if lib.get('ambient'):
        _remove_file(lib['ambient'])
    lib['ambient'] = name
    return name


def remove_entry(lib: dict, eid: str):
    clear_takes(lib, eid)
    lib['entries'] = [e for e in lib['entries'] if e['id'] != eid]
    lib['deleted'] = ([x for x in lib.get('deleted', []) if x != eid] + [eid])[-DELETED_KEEP:]


def add_draft(lib: dict, eid: str, text: str, lang: str) -> dict:
    """A draft with a given id (补录 of a pending phrase: the profile's mapping already points at this id)."""
    e = find(lib, eid)
    if e is None:
        e = new_entry(text, lang)
        e['id'] = eid
        lib['entries'].append(e)
    lib['deleted'] = [x for x in lib.get('deleted', []) if x != eid]
    return e


def _remove_file(name: str):
    try:
        os.remove(os.path.join(audio_dir(), name))
    except OSError:
        pass


def parse_batch(text: str, lib: dict, lang: str = None) -> tuple:
    """Textarea (one command per line) -> (new texts, duplicates already in this language's library).
    English phrases containing Chinese characters are dropped (see phrase_issues)."""
    lang = lang or current_lang(lib)
    new, dup, seen = [], [], set()
    for line in text.splitlines():
        t = ' '.join(line.split()).strip()
        if lang == 'en':
            t = t.lower()
        if not t or t in seen:
            continue
        seen.add(t)
        if lang == 'en' and has_cjk(t):
            continue
        (dup if find_text(lib, t, lang) else new).append(t)
    return new, dup


def _sound_key(text: str, lang: str) -> str:
    """rough 'sounds like' key: toneless pinyin for Chinese, a light phonetic spelling for English"""
    if lang == 'zh':
        try:
            from pypinyin import lazy_pinyin             # ships with the voice-model add-on
            return ' '.join(lazy_pinyin(text))
        except ImportError:
            return text
    import re
    t = re.sub(r'[^a-z ]', '', text.lower())
    for a, b in (('wr', 'r'), ('kn', 'n'), ('ph', 'f'), ('gh', ''), ('ck', 'k'), ('c', 'k'), ('q', 'k'),
                 ('x', 'ks'), ('z', 's'), ('ee', 'i'), ('ea', 'i'), ('y', 'i')):
        t = t.replace(a, b)
    t = re.sub(r'(?<=\w)[aeiou]+', '', t)                   # vowels after the first letter
    return re.sub(r'(.)\1+', r'\1', t)


def phrase_issues(text: str, lib: dict, lang: str = None) -> dict:
    """Problems with a phrase before it is recorded:
    'wrong_lang' (Chinese characters in English / no Chinese in Chinese), 'similar' (sounds like these)."""
    lang = lang or current_lang(lib)
    out = {}
    if lang == 'en' and has_cjk(text):
        out['wrong_lang'] = True
    elif lang == 'zh' and not has_cjk(text):
        out['wrong_lang'] = True
    key = _sound_key(text, lang)
    sim = [e['text'] for e in entries_of(lib, lang) if e['text'] != text and _sound_key(e['text'], lang) == key]
    if sim:
        out['similar'] = sim
    return out


# ── per-profile mapping ──────────────────────────────────────────────────

def bindings(config: dict) -> dict:
    raw = (config or {}).get('voice2_bindings')
    if not isinstance(raw, dict):
        return {}
    out = {}
    for eid, b in raw.items():
        if isinstance(b, dict) and isinstance(b.get('keys', ''), str):
            item = {'keys': b.get('keys', ''), 'action': b.get('action', 'click')
                    if b.get('action') in ('click', 'press', 'release', 'auto') else 'click'}
            if item['action'] == 'auto':            # short = click, long = press; released when the sound ends
                item['hold'] = b.get('hold') if b.get('hold') in HOLD_MODES else 'voice'   # or by 取消操作
                item['long'] = b.get('long') if b.get('long') in LONG_EFFECTS else 'press'
                if item['long'] == 'repeat' and _num(b.get('repeat_ms'), *REPEAT_MS, int) is not None:
                    item['repeat_ms'] = _num(b.get('repeat_ms'), *REPEAT_MS, int)
                if item['hold'] == 'time' and _num(b.get('stop_s'), *STOP_S, float) is not None:
                    item['stop_s'] = _num(b.get('stop_s'), *STOP_S, float)
            if item['action'] in ('click', 'auto') and _num(b.get('click_ms'), *CLICK_MS, int) is not None:
                item['click_ms'] = _num(b.get('click_ms'), *CLICK_MS, int)
            if b.get('mode') in ('key', 'recenter', 'cancel'):
                item['mode'] = b['mode']
            if isinstance(b.get('recenter_target'), str):
                item['recenter_target'] = b['recenter_target']
            out[str(eid)] = item
    return out


def phrases_of(config: dict) -> dict:
    """The profile's stored words of its mapped phrases: {entry id: {'text', 'lang'}} (checked)."""
    raw = (config or {}).get(PHRASES_KEY)
    out = {}
    if isinstance(raw, dict):
        for eid, p in raw.items():
            if not isinstance(p, dict):
                continue
            text = ' '.join(str(p.get('text', '')).split())[:100]
            if text:
                lang = p.get('lang') if p.get('lang') in LANGS else ('zh' if has_cjk(text) else 'en')
                out[str(eid)] = {'text': text, 'lang': lang}
    return out


def entry_for(lib: dict, eid: str, known: dict = None):
    """The library phrase a mapping means: the same id, else (moved from another computer) the same
    text + language."""
    e = find(lib, eid)
    if e is None and known and eid in known:
        e = find_text(lib, known[eid]['text'], known[eid]['lang'])
    return e


def phrase_texts(config: dict, lib: dict = None) -> dict:
    """voice2_phrases to store / export: the words of every mapped phrase (from the library, else the
    profile's own record for a phrase still pending here)."""
    lib = lib if lib is not None else load()
    known = phrases_of(config)
    out = {}
    for eid, b in bindings(config).items():
        if not is_mapped(b):
            continue
        e = find(lib, eid)
        if e is not None:
            out[eid] = {'text': e['text'], 'lang': e.get('lang', 'zh')}
        elif eid in known:
            out[eid] = known[eid]
    return out


def pending(config: dict, lib: dict = None, lang: str = None) -> list:
    """待补录: mapped phrases with no recordings on this computer (neither the id nor the same text +
    language is in the library). [{'id', 'text', 'lang'}], optionally only one language."""
    lib = lib if lib is not None else load()
    gone = set(lib.get('deleted', []))
    known = phrases_of(config)
    out = []
    for eid, b in bindings(config).items():
        if eid in known and eid not in gone and is_mapped(b) and entry_for(lib, eid, known) is None:
            if lang is None or known[eid]['lang'] == lang:
                out.append(dict(known[eid], id=eid))
    return out


def resolve(config: dict, lib: dict = None) -> int:
    """Re-point mappings of phrases missing here at this computer's phrase with the same text + language.
    Changes `config` in place (voice2_bindings, voice2_phrases); returns how many moved."""
    lib = lib if lib is not None else load()
    raw = (config or {}).get('voice2_bindings')
    if not isinstance(raw, dict):
        return 0
    known = phrases_of(config)
    moved = 0
    for eid in list(raw):
        if find(lib, eid) is not None:
            continue
        local = entry_for(lib, eid, known)
        if local is None or local['id'] in raw:
            continue
        raw[local['id']] = raw.pop(eid)
        known.pop(eid, None)
        known[local['id']] = {'text': local['text'], 'lang': local.get('lang', 'zh')}
        moved += 1
    if moved:
        config[PHRASES_KEY] = known
    return moved


def is_mapped(binding) -> bool:
    return bool(binding and binding.get('keys'))


def cancel_scope(keys: str):
    """'last' | 'all' for a 取消操作 binding ('cancel:last' / 'cancel:all'), else None."""
    keys = (keys or '').strip()
    if keys.startswith('cancel:'):
        scope = keys[len('cancel:'):]
        return scope if scope in CANCEL_SCOPES else 'last'
    return None


def has_cjk(text: str) -> bool:
    """The text path (Chinese CTC model) only understands Chinese characters."""
    return any('一' <= ch <= '鿿' for ch in text or '')


def used_by(eid: str, profiles: dict) -> list:
    """profile names whose voice2_bindings map this entry to a key."""
    return [name for name, cfg in profiles.items() if is_mapped(bindings(cfg).get(eid))]


def voice_mode(config: dict) -> str:
    return 'v2' if (config or {}).get('voice_mode') == 'v2' else 'v1'


def runtime_commands(config: dict, lib: dict = None, lang: str = None) -> list:
    """Commands the running V2 engine listens for: this profile's mapped phrases of the recording language."""
    lib = lib or load()
    lang = lang or current_lang(lib)
    known = phrases_of(config)
    out = []
    for eid, b in bindings(config).items():
        e = entry_for(lib, eid, known)
        if e and is_mapped(b) and e.get('lang', 'zh') == lang and all(c['id'] != e['id'] for c in out):
            eid = e['id']
            cmd = {'id': eid, 'phrase': e['text'], 'text': e['text'], 'keys': b['keys'],
                   'action': b['action'], 'takes': take_paths(e)}
            if b['action'] in ('click', 'auto'):
                cmd['click_ms'] = click_ms(b)
            if b['action'] == 'auto':
                cmd['hold'] = b.get('hold', 'voice')
                cmd['long'] = b.get('long', 'press')
                cmd['repeat_ms'] = b.get('repeat_ms', REPEAT_MS_DEFAULT)
                cmd['stop_s'] = b.get('stop_s', STOP_S_DEFAULT)
            out.append(cmd)
    return out


def runtime_config(config: dict, enabled: bool = True) -> dict:
    """voice_config for RunController._start_voice for either version."""
    config = config or {}
    if voice_mode(config) == 'v2':
        lib = load()
        cmds = runtime_commands(config, lib)
        lang = current_lang(lib)
        return {'voice_mode': 'v2', 'voice_enabled': bool(enabled and cmds and lang_ready(lang)),
                'voice_commands': cmds, 'voice_language': config.get('voice_language', 'zh-CN'),
                'voice_mic_device': lib.get('mic') or None, 'voice2_lang': lang,
                'voice2_ambient': ambient_path(lib), 'voice2_level': lib.get('level', 'normal'),
                'voice2_long_factor': long_factor(lib)}
    cmds = config.get('voice_commands', [])
    return {'voice_mode': 'v1', 'voice_enabled': bool(enabled and cmds), 'voice_commands': cmds,
            'voice_language': config.get('voice_language', 'zh-CN'),
            'voice_mic_device': config.get('voice_mic_device', None),
            'voice_chunk_size': config.get('voice_chunk_size', None)}


def has_commands(config: dict) -> bool:
    if voice_mode(config) == 'v2':
        return bool(runtime_commands(config))
    return bool((config or {}).get('voice_commands'))


# ── moving the library (导出 / 导入语音库, 打包全部配置) ─────────────────────

def write_into(zf, prefix: str = '') -> int:
    """Put every complete phrase (text + takes) into an open ZipFile under `prefix`. The ambient clip,
    microphone and levels stay on this computer. Returns the phrase count."""
    import json
    entries = [e for e in load()['entries'] if len(take_paths(e)) >= TAKES]
    for e in entries:
        for t in e['takes']:
            zf.write(os.path.join(audio_dir(), t), f'{prefix}voice_library/{t}')
    zf.writestr(f'{prefix}voice_library.json', json.dumps(
        {'format': FORMAT, 'version': 1, 'entries': entries}, ensure_ascii=False, indent=2))
    return len(entries)


def export_zip(dest: str) -> int:
    """导出语音库: phrases + recordings in one zip. Returns the phrase count."""
    import json
    import time
    import zipfile
    tmp = dest + '.tmp'
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as zf:
        n = write_into(zf)
        zf.writestr(PACK_META, json.dumps({'format': PACK_FORMAT, 'phrases': n,
                                           'created': time.strftime('%Y-%m-%d %H:%M:%S')}, ensure_ascii=False))
    os.replace(tmp, dest)
    log.info('语音库: 导出 %d 句口令 -> %s', n, dest)
    return n


def _wav_ok(data: bytes) -> bool:
    import io
    import wave
    try:
        with wave.open(io.BytesIO(data)) as w:
            return (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, SR) and w.getnframes() > 0
    except (wave.Error, EOFError):
        return False


def read_zip(zf, prefix: str = '') -> list:
    """The phrases an open zip carries (checked by normalize). [] when it has no library; ValueError when
    the library file is broken."""
    import json
    key = f'{prefix}voice_library.json'
    if key not in zf.namelist():
        return []
    try:
        raw = json.loads(zf.read(key).decode('utf-8'))
    except ValueError as e:
        raise ValueError(f'语音库文件损坏：{e}')
    if not isinstance(raw, dict) or raw.get('format') != FORMAT:
        raise ValueError('不是蛋挞的语音库')
    return normalize(raw)['entries']


def merge_from(zf, prefix: str = '') -> dict:
    """Add an open zip's phrases to this computer's library. A phrase already here (same id, or the same
    text + language) is kept as it is; one whose takes are missing or not 16 kHz mono wav is skipped.
    Returns {'added', 'kept', 'bad'}."""
    names = set(zf.namelist())
    lib = load()
    added = kept = bad = 0
    for e in read_zip(zf, prefix):
        if find(lib, e['id']) is not None or find_text(lib, e['text'], e['lang']) is not None:
            kept += 1
            continue
        datas = []
        for t in e['takes'][:TAKES]:
            m = f'{prefix}voice_library/{t}'
            data = zf.read(m) if m in names and zf.getinfo(m).file_size <= TAKE_MAX_BYTES else b''
            if not _wav_ok(data):
                break
            datas.append(data)
        if len(datas) < TAKES:
            bad += 1
            continue
        os.makedirs(audio_dir(), exist_ok=True)
        takes = []
        for data in datas:
            name = f"{e['id']}-{uuid.uuid4().hex[:6]}.wav"
            path = os.path.join(audio_dir(), name)
            with open(path + '.part', 'wb') as out:
                out.write(data)
            os.replace(path + '.part', path)
            takes.append(name)
        lib['entries'].append(dict(e, takes=takes))
        lib['deleted'] = [x for x in lib.get('deleted', []) if x != e['id']]
        added += 1
    if added:
        save(lib)
    log.info('语音库: 导入 新增 %d, 已有 %d, 损坏 %d', added, kept, bad)
    return {'added': added, 'kept': kept, 'bad': bad}


def import_zip(src: str) -> dict:
    """导入语音库 from a zip made by export_zip (or a 打包全部配置 pack). ValueError with a readable reason."""
    import zipfile
    try:
        zf = zipfile.ZipFile(src)
    except (OSError, zipfile.BadZipFile) as e:
        raise ValueError(f'不是有效的压缩包：{e}')
    with zf:
        if sum(i.file_size for i in zf.infolist()) > PACK_MAX_BYTES:
            raise ValueError('压缩包太大')
        names = zf.namelist()
        prefix = 'settings/' if 'settings/voice_library.json' in names else ''
        if f'{prefix}voice_library.json' not in names:
            raise ValueError('压缩包里没有语音库')
        return merge_from(zf, prefix)


# ── phrase length without the model pack (语音映射 shows it; loading the pack would lock it until restart) ──

def _frame_db(samples) -> list:
    """10 ms frame energies in dB of 16-bit samples (same scale as the add-on's segmenter)."""
    import math
    out = []
    hop = 160
    for i in range(0, len(samples) - hop + 1, hop):
        frame = samples[i:i + hop]
        mean = sum(v * v for v in frame) / (hop * 32768.0 * 32768.0)
        out.append(10 * math.log10(mean + 1e-12))
    return out


def speech_seconds(path: str) -> float:
    """Longest speech segment of a take, as the live segmenter cuts it: a pure-Python copy of
    addon_src/voice_v2 library.speech_seconds + segmenter.EnergySeg (default settings), so the mapping
    window can show phrase lengths without loading the model pack. 0.0 when the file cannot be read."""
    import array
    import wave
    try:
        with wave.open(path, 'rb') as w:
            if w.getframerate() != SR or w.getsampwidth() != 2:
                return 0.0
            channels = w.getnchannels()
            samples = array.array('h', w.readframes(w.getnframes()))
    except (OSError, EOFError, wave.Error):
        return 0.0
    if channels > 1:
        samples = samples[::channels]
    # the add-on pads 1 s before / 0.8 s after; silence sits on the -60 dB floor (its dither is below it)
    floor, start_db, stay_db, min_sil_f, min_speech_f, max_f = -60.0, 9.0, 8.0, 12, 6, 250
    alpha = 1.0 / 150
    padded = array.array('h', bytes(2 * SR)) + samples + array.array('h', bytes(2 * int(0.8 * SR)))
    energies = _frame_db(padded)
    bg, in_speech, start_f, last_loud, loud_run, peak = floor, False, 0, 0, 0, -99.0
    longest = 0.0
    for f, v in enumerate(energies):
        v = max(v, floor)
        if f < 30:
            bg = v if f == 0 else min(bg + 0.1 * (v - bg), max(bg, v))
            continue
        if not in_speech:
            if v > bg + start_db and v > -50:
                loud_run += 1
                if loud_run >= 2:
                    in_speech, start_f, last_loud, peak = True, f - 1, f, v
            else:
                loud_run = 0
                bg += alpha * (4 if v < bg else 1) * (v - bg)
        else:
            peak = max(peak, v)
            if v > bg + stay_db and v > peak - 25:
                last_loud = f
            elif f - last_loud >= min_sil_f:
                if last_loud - start_f + 1 >= min_speech_f:
                    longest = max(longest, (last_loud + 1 - start_f) / 100)
                in_speech, loud_run = False, 0
            if in_speech and f - start_f > max_f:
                in_speech, loud_run, bg = False, 0, v
    return round(longest, 2)
