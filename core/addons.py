"""
TEGG Touch - core/addons.py
Downloadable add-ons (补充包): heavy optional components that are not in the installer.

The first add-on is 'video-assist' (摄像头辅助): MediaPipe + numpy + the hand model
+ our recognition code, about 42 MB zipped / 111 MB on disk. The host keeps the UI,
mapping and camera capture; the add-on only turns camera frames into hand data
(ADDON_API, see addon_src/video_assist/__init__.py).

Layout of an installed add-on (``<APP_DIR>/addons/<id>/``, kept by the updater)::

    addon.json        {"id", "version", "addonApi", "python": "cp314", "module", "site", "model"}
    site/             Python packages put on sys.path (mediapipe, numpy, ..., video_assist)
    models/           model files
    licenses/         third-party licences

Server side (same public OSS prefix as app updates)::

    addons/<id>/latest-<python tag>.json   manifest, see parse_manifest()
    addons/<id>/<id>-<version>-<python tag>.zip

The add-on contains compiled numpy for one Python version, so manifests are per
Python tag; an app built on another Python never sees an incompatible package.
Add-ons without compiled code (the AI skill 'teggtouch-skill': one SKILL.md) use the
tag 'any' instead, and list their own required paths in REGISTRY['paths'].

Development: when running from source, ``<repo>/.addons-dev/<id>/`` (same layout,
not in git) is used if present, and ``<repo>/addon_src`` is put first on sys.path so
edits to the recognition code apply without rebuilding. ``TEGG_ADDON_DIR_<ID>``
(e.g. TEGG_ADDON_DIR_VIDEO_ASSIST) points at any other directory.

Install flow (worker thread): manifest -> download .part with size + SHA256 check ->
validate archive paths -> extract to a staging folder -> check addon.json -> swap
into place. A half-installed add-on is never visible. Uninstalling an add-on that is
loaded in this process only marks it; it is removed at the next start. Updating one that is
loaded (its native DLLs cannot be unloaded) downloads and verifies the new version into
``addons/.update-<id>/``; main.py puts it in place at the next start before anything loads it
(apply_staged), so the user only has to restart — the UI offers 「立即重启」.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import zipfile
from dataclasses import dataclass

from core.update_manifest import MAX_MANIFEST_BYTES, OSS_BASE, is_newer, open_update_url

log = logging.getLogger(__name__)

PYTHON_TAG = f'cp{sys.version_info.major}{sys.version_info.minor}'
MAX_ADDON_BYTES = 512 * 1024 * 1024
MAX_EXPANDED_BYTES = 1536 * 1024 * 1024
_VERSION = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')
_CHUNK = 256 * 1024

REGISTRY = {
    'video-assist': {
        'api': 1,
        'module': 'video_assist',
        'name': ('摄像头辅助组件', 'Camera Assist component'),
        'approx_mb': 42,
        'paths': ('site', 'model'),
    },
    # 语音V2: CTC acoustic model + numpy / onnxruntime / fbank / sentencepiece / pypinyin
    # (the app build excludes these; scripts/build_voice_addon.py)
    'voice-model': {
        'api': 1,
        'module': 'voice_v2',
        'name': ('语音V2 模组（含中文）', 'Voice V2 module (with Chinese)'),
        'approx_mb': 90,
        'paths': ('site', 'model'),
        # oldest version this app works with: 1.0.3 loads its model from non-ASCII install paths (D:\蛋挞)
        'min_version': '1.0.3',
    },
    # 语音V2 English: SenseVoice model (+ embedding output) and an English 'should not fire' pack.
    # Data only — the code is in voice-model (voice_v2.en), which must be installed too.
    # (scripts/build_voice_en_addon.py)
    'voice-model-en': {
        'api': 1,
        'module': None,
        'name': ('语音V2 英文包', 'Voice V2 English pack'),
        'approx_mb': 168,
        'paths': ('model',),
        'any_python': True,
    },
    # 「蛋挞配置助手」 AI skill: text only, updated without a new app version (core/mcp_skills.py)
    'teggtouch-skill': {
        'api': 1,
        'module': None,
        'name': ('AI 技能：蛋挞配置助手', 'AI skill: TEGG Touch setup'),
        'approx_mb': 0.1,
        'paths': ('skill',),
        'any_python': True,
    },
}


def tag(addon_id: str) -> str:
    """'any' for add-ons without compiled code, else this Python's tag (cp314)."""
    return 'any' if REGISTRY.get(addon_id, {}).get('any_python') else PYTHON_TAG


class AddonError(Exception):
    pass


# ── locations ────────────────────────────────────────────────────────────

def _app_dir() -> str:
    from core.constants import APP_DIR
    return APP_DIR


def addons_root() -> str:
    return os.path.join(_app_dir(), 'addons')


def install_dir(addon_id: str) -> str:
    return os.path.join(addons_root(), addon_id)


def _env_dir(addon_id: str) -> str | None:
    value = os.environ.get('TEGG_ADDON_DIR_' + addon_id.upper().replace('-', '_'), '').strip()
    return value or None


def _dev_dir(addon_id: str) -> str | None:
    if getattr(sys, 'frozen', False):
        return None
    path = os.path.join(_app_dir(), '.addons-dev', addon_id)
    return path if os.path.isfile(os.path.join(path, 'addon.json')) else None


def active_dir(addon_id: str) -> str | None:
    """Directory the add-on would be loaded from, or None when not installed."""
    for path in (_env_dir(addon_id), _dev_dir(addon_id), install_dir(addon_id)):
        if path and os.path.isfile(os.path.join(path, 'addon.json')):
            return path
    return None


def manifest_url(addon_id: str) -> str:
    return f'{OSS_BASE}addons/{addon_id}/latest-{tag(addon_id)}.json'


def package_url(addon_id: str, version: str) -> str:
    return f'{OSS_BASE}addons/{addon_id}/{addon_id}-{version}-{tag(addon_id)}.zip'


# ── local state ──────────────────────────────────────────────────────────

def read_info(path: str) -> dict:
    with open(os.path.join(path, 'addon.json'), encoding='utf-8') as source:
        info = json.load(source)
    if not isinstance(info, dict):
        raise AddonError('addon.json 格式无效')
    return info


def check_info(addon_id: str, info: dict) -> str:
    """'' when compatible, otherwise the reason."""
    spec = REGISTRY.get(addon_id)
    if spec is None:
        return 'unknown add-on'
    if info.get('id') != addon_id:
        return 'id mismatch'
    if info.get('addonApi') != spec['api']:
        return 'api'
    if info.get('python') != tag(addon_id):
        return 'python'
    if not isinstance(info.get('version'), str) or not _VERSION.fullmatch(info['version']):
        return 'version'
    for key in spec['paths']:
        value = info.get(key)
        if not isinstance(value, str) or not _safe_relpath(value):
            return key
    return ''


def _safe_relpath(value: str) -> bool:
    parts = value.replace('\\', '/').split('/')
    return bool(value) and not value.startswith(('/', '\\')) and all(
        p not in ('', '.', '..') and ':' not in p for p in parts)


def status(addon_id: str) -> str:
    """'ready' | 'missing' | 'incompatible' (installed for another app / Python version)."""
    path = active_dir(addon_id)
    if path is None or _pending_removal(addon_id):
        return 'missing'
    try:
        return 'ready' if not check_info(addon_id, read_info(path)) else 'incompatible'
    except (OSError, ValueError, AddonError):
        return 'incompatible'


def installed_version(addon_id: str) -> str | None:
    path = active_dir(addon_id)
    try:
        return read_info(path).get('version') if path else None
    except (OSError, ValueError, AddonError):
        return None


def is_dev(addon_id: str) -> bool:
    path = active_dir(addon_id)
    return bool(path) and path != install_dir(addon_id)


def below_minimum(addon_id: str) -> bool:
    """The installed copy is older than REGISTRY['min_version'] (this app needs an update of it).
    Development copies (.addons-dev) never count: they run addon_src directly."""
    minimum = REGISTRY.get(addon_id, {}).get('min_version')
    if not minimum or status(addon_id) != 'ready' or is_dev(addon_id):
        return False
    installed = installed_version(addon_id)
    return bool(installed) and is_newer(minimum, installed)


def model_path(addon_id: str) -> str:
    path = active_dir(addon_id)
    if path is None:
        raise AddonError('add-on not installed')
    return os.path.normpath(os.path.join(path, read_info(path)['model']))


# ── loading ──────────────────────────────────────────────────────────────

_loaded = {}


def is_loaded(addon_id: str) -> bool:
    return addon_id in _loaded


def load(addon_id: str):
    """Import the add-on's module (once per process) and check its API version."""
    if addon_id in _loaded:
        return _loaded[addon_id]
    spec = REGISTRY[addon_id]
    path = active_dir(addon_id)
    if path is None:
        raise AddonError('add-on not installed')
    info = read_info(path)
    problem = check_info(addon_id, info)
    if problem:
        raise AddonError(f'add-on incompatible ({problem})')
    site = os.path.join(path, info['site'])
    entries = [site]
    if path == _dev_dir(addon_id):
        entries.insert(0, os.path.join(_app_dir(), 'addon_src'))
    for entry in reversed(entries):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    os.environ.setdefault('GLOG_minloglevel', '2')       # MediaPipe 的 C++ 日志只留错误
    import importlib
    module = importlib.import_module(spec['module'])
    if getattr(module, 'ADDON_API', None) != spec['api']:
        raise AddonError('add-on API mismatch')
    _loaded[addon_id] = module
    log.info('补充包已加载: %s %s (%s)', addon_id, info.get('version'), path)
    return module


# ── server manifest ──────────────────────────────────────────────────────

@dataclass(frozen=True)
class AddonRelease:
    addon_id: str
    version: str
    url: str
    size: int
    sha256: str
    min_app: str = ''
    notes: str = ''

    def validate(self):
        if self.addon_id not in REGISTRY:
            raise AddonError('unknown add-on')
        if not isinstance(self.version, str) or not _VERSION.fullmatch(self.version):
            raise AddonError('补充包版本无效')
        if self.url != package_url(self.addon_id, self.version):
            raise AddonError('补充包地址不是官方直链')
        if type(self.size) is not int or not 0 < self.size <= MAX_ADDON_BYTES:
            raise AddonError('补充包大小无效')
        if not isinstance(self.sha256, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', self.sha256):
            raise AddonError('补充包缺少有效的 SHA256')
        return self


def parse_manifest(addon_id: str, data) -> AddonRelease:
    if not isinstance(data, dict) or data.get('product') != 'TEGGTouch-addon':
        raise AddonError('不是蛋挞补充包清单')
    if data.get('schema') != 1 or data.get('id') != addon_id:
        raise AddonError('补充包清单格式不对')
    if data.get('addonApi') != REGISTRY[addon_id]['api'] or data.get('python') != tag(addon_id):
        raise AddonError('补充包和这个版本的蛋挞不兼容')
    package = data.get('package')
    if not isinstance(package, dict):
        raise AddonError('补充包清单缺少下载信息')
    release = AddonRelease(addon_id, data.get('version'), package.get('url'), package.get('size'),
                           package.get('sha256'), str(data.get('minAppVersion') or ''),
                           str(data.get('notes') or ''))
    release.validate()
    if package.get('name') != f'{addon_id}-{release.version}-{tag(addon_id)}.zip':
        raise AddonError('补充包文件名和版本不一致')
    return release


def app_too_old(release: AddonRelease) -> bool:
    from core.constants import APP_VERSION
    return bool(release.min_app) and is_newer(release.min_app, APP_VERSION)


def fetch_release(addon_id: str, timeout: float = 15) -> AddonRelease:
    with open_update_url(manifest_url(addon_id), timeout=timeout) as response:
        raw = response.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise AddonError('补充包清单过大')
    try:
        data = json.loads(raw.decode('utf-8'))
    except ValueError as e:
        raise AddonError('补充包清单无法解析') from e
    return parse_manifest(addon_id, data)


# ── install / uninstall ──────────────────────────────────────────────────

def validate_archive(path: str, addon_id: str) -> dict:
    """Reject unsafe paths, symlinks, encryption and oversize content; return addon.json."""
    with zipfile.ZipFile(path) as archive:
        names, expanded = set(), 0
        for item in archive.infolist():
            name = item.filename.replace('\\', '/')
            parts = name.rstrip('/').split('/')
            if (name.startswith('/') or any(p in ('', '.', '..') or ':' in p
                                             or p.endswith(('.', ' ')) for p in parts)
                    or (item.external_attr >> 16) & 0o170000 == 0o120000):
                raise AddonError('补充包包含不安全的文件路径')
            key = name.rstrip('/').casefold()
            if key in names:
                raise AddonError('补充包包含重复文件路径')
            names.add(key)
            expanded += item.file_size
            if expanded > MAX_EXPANDED_BYTES or item.flag_bits & 1:
                raise AddonError('补充包过大或包含加密文件')
        if 'addon.json' not in names:
            raise AddonError('补充包缺少 addon.json')
        info = json.loads(archive.read('addon.json').decode('utf-8'))
        problem = check_info(addon_id, info if isinstance(info, dict) else {})
        if problem:
            raise AddonError(f'补充包和这个版本的蛋挞不兼容 ({problem})')
        for key in REGISTRY[addon_id]['paths']:
            target = info[key].replace('\\', '/').rstrip('/').casefold()
            if not any(n == target or n.startswith(target + '/') for n in names):
                raise AddonError(f'补充包缺少 {info[key]}')
        if archive.testzip():
            raise AddonError('补充包文件损坏')
        return info


def download(release: AddonRelease, dest: str, progress=None, cancelled=None, opener=None) -> str:
    release.validate()
    part = dest + '.part'
    digest, done = hashlib.sha256(), 0
    opener = opener or (lambda url: open_update_url(url, timeout=30))
    try:
        with opener(release.url) as response:
            length = response.headers.get('Content-Length') if hasattr(response, 'headers') else None
            if length is not None and int(length) != release.size:
                raise AddonError('补充包大小和清单不一致')
            # read1: whatever has arrived (up to _CHUNK), so a cancel is seen at once even on a slow line
            read = getattr(response, 'read1', None) or response.read
            with open(part, 'wb') as output:
                while True:
                    if cancelled and cancelled():
                        raise AddonError('cancelled')
                    chunk = read(_CHUNK)
                    if not chunk:
                        break
                    done += len(chunk)
                    if done > release.size:
                        raise AddonError('补充包比清单写的大')
                    output.write(chunk)
                    digest.update(chunk)
                    if progress:
                        progress(done, release.size)
        if done != release.size:
            raise AddonError('补充包没有下载完整')
        if digest.hexdigest() != release.sha256.lower():
            raise AddonError('补充包 SHA256 校验失败')
        os.replace(part, dest)
        return dest
    except BaseException:
        try:
            if os.path.isfile(part):
                os.remove(part)
        except OSError:
            log.warning('清理未下载完的补充包失败: %s', part)
        raise


UPDATE_PREFIX = '.update-'      # addons/.update-<id>/: a verified new version waiting for the next start


def update_dir(addon_id: str, root: str = None) -> str:
    return os.path.join(root or addons_root(), UPDATE_PREFIX + addon_id)


def staged_version(addon_id: str) -> str | None:
    """Version of a downloaded update that is put in place at the next start (the add-on was in use)."""
    path = update_dir(addon_id)
    try:
        return read_info(path).get('version') if os.path.isfile(os.path.join(path, 'addon.json')) else None
    except (OSError, ValueError, AddonError):
        return None


def _new_dir(prefix: str, root: str, create: bool = True) -> str:
    """A fresh folder name inside root (created unless create=False). Not tempfile.mkdtemp: since Python 3.13
    its folders get an owner-only ACL on Windows with inheritance off, and the swap keeps that ACL — an add-on
    installed by the elevated app could then not be read or deleted by the player's normal processes
    (Explorer, the non-admin MCP helper). A plain mkdir inherits the install folder's permissions."""
    import secrets
    for _ in range(100):
        path = os.path.join(root, prefix + secrets.token_hex(4))
        if not os.path.exists(path):
            if create:
                os.mkdir(path)
            return path
    raise AddonError('no free folder name')


def install_archive(addon_id: str, archive_path: str) -> str:
    """Extract a verified archive into place (staging folder + rename). When the add-on is loaded in this
    process (its DLLs cannot be swapped while in use), the new version is kept in update_dir() and put in
    place at the next start (apply_staged); the return value is then that folder (see staged_version)."""
    validate_archive(archive_path, addon_id)
    root = addons_root()
    os.makedirs(root, exist_ok=True)
    staging = _new_dir(f'.staging-{addon_id}-', root)
    try:
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(staging)
        if check_info(addon_id, read_info(staging)):
            raise AddonError('补充包内容和清单不一致')
        target = install_dir(addon_id)
        old = None
        if os.path.exists(target) and is_loaded(addon_id):
            waiting = update_dir(addon_id)
            if os.path.isdir(waiting):
                shutil.rmtree(waiting)
            os.replace(staging, waiting)
            staging = None
            _clear_pending_removal(addon_id)
            log.info('补充包正在使用, 新版本已下载, 下次启动时换上: %s -> %s', addon_id, waiting)
            return waiting
        _drop_staged(addon_id)
        if os.path.exists(target):
            old = _new_dir(f'.old-{addon_id}-', root, create=False)
            os.replace(target, old)
        os.replace(staging, target)
        staging = None
        _clear_pending_removal(addon_id)
        if old:
            shutil.rmtree(old, ignore_errors=True)
        log.info('补充包已安装: %s -> %s', addon_id, target)
        return target
    finally:
        if staging and os.path.isdir(staging):
            shutil.rmtree(staging, ignore_errors=True)


def install(addon_id: str, progress=None, cancelled=None) -> dict:
    """Blocking: fetch manifest, download, verify, install. Call from a worker thread.
    progress(stage, done, total): stages 'manifest', 'download', 'install'."""
    progress = progress or (lambda stage, done, total: None)
    progress('manifest', 0, 0)
    release = fetch_release(addon_id)
    if app_too_old(release):
        raise AddonError(f'app too old (needs {release.min_app})')
    work = tempfile.mkdtemp(prefix='tegg-addon-')
    try:
        archive = os.path.join(work, f'{addon_id}.zip')
        download(release, archive, lambda done, total: progress('download', done, total), cancelled)
        if cancelled and cancelled():
            raise AddonError('cancelled')
        progress('install', 0, 0)
        path = install_archive(addon_id, archive)
        return {'version': release.version, 'path': path, 'size': release.size,
                'staged': path == update_dir(addon_id)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _marker(addon_id: str) -> str:
    return os.path.join(addons_root(), f'{addon_id}.remove')


def _pending_removal(addon_id: str) -> bool:
    return os.path.isfile(_marker(addon_id))


def _clear_pending_removal(addon_id: str):
    try:
        os.remove(_marker(addon_id))
    except OSError:
        pass


def _drop_staged(addon_id: str):
    path = update_dir(addon_id)
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)


def uninstall(addon_id: str) -> str:
    """'removed' | 'pending' (loaded now; removed at next start) | 'missing'."""
    _drop_staged(addon_id)                  # a downloaded update never brings it back
    target = install_dir(addon_id)
    if not os.path.isdir(target):
        return 'missing'
    if is_loaded(addon_id):
        os.makedirs(addons_root(), exist_ok=True)
        with open(_marker(addon_id), 'w', encoding='utf-8') as marker:
            marker.write('remove at next start\n')
        return 'pending'
    shutil.rmtree(target)
    return 'removed'


def apply_staged(root: str) -> list:
    """At startup, before anything loads an add-on (main.py calls it before the MSVC runtime preload,
    which loads DLLs from the voice-model folder): put downloaded updates in place. Logging is not set up
    yet, so it returns [(addon_id, version or error text)] for main to log. Never raises."""
    done = []
    for addon_id in REGISTRY:
        waiting = update_dir(addon_id, root)
        if not os.path.isdir(waiting):
            continue
        try:
            info = read_info(waiting)
            if check_info(addon_id, info):
                shutil.rmtree(waiting, ignore_errors=True)          # not for this app / Python: drop it
                done.append((addon_id, 'incompatible, dropped'))
                continue
            target = os.path.join(root, addon_id)
            old = None
            if os.path.exists(target):
                old = _new_dir(f'.old-{addon_id}-', root, create=False)
                os.replace(target, old)
            try:
                os.replace(waiting, target)
            except OSError:
                if old:
                    os.replace(old, target)                     # put the old version back
                raise
            try:
                os.remove(os.path.join(root, f'{addon_id}.remove'))
            except OSError:
                pass
            if old:
                shutil.rmtree(old, ignore_errors=True)          # leftovers go in cleanup_pending()
            done.append((addon_id, info.get('version', '?')))
        except Exception as e:  # noqa: BLE001 - the old version stays usable
            done.append((addon_id, f'failed: {e}'))
    return done


def cleanup_pending():
    """At startup: finish pending removals and drop leftovers of interrupted installs."""
    root = addons_root()
    if not os.path.isdir(root):
        return
    for name in os.listdir(root):
        path = os.path.join(root, name)
        try:
            if name.endswith('.remove'):
                addon_id = name[:-len('.remove')]
                if addon_id in REGISTRY and os.path.isdir(install_dir(addon_id)):
                    shutil.rmtree(install_dir(addon_id))
                os.remove(path)
            elif name.startswith(('.staging-', '.old-')) and os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            log.warning('清理补充包残留失败: %s', path)


def _tracked(fn, action):
    """Usage statistics: the result of downloads / removals (core/telemetry.py; no-op when off)."""
    import functools

    @functools.wraps(fn)
    def wrapper(addon_id, *args, **kwargs):
        from core import telemetry
        try:
            result = fn(addon_id, *args, **kwargs)
        except Exception as e:
            telemetry.track('component', id=addon_id, action=action, result='error', code=type(e).__name__)
            raise
        telemetry.track('component', id=addon_id, action=action, result=result if isinstance(result, str) else 'ok')
        return result
    return wrapper


install = _tracked(install, 'install')
uninstall = _tracked(uninstall, 'uninstall')
