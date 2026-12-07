"""语音V2 sample sharing (opt-in, separate from usage statistics).

settings/cloud.json key `voice_share`: None = never asked, True = agreed, False = declined.
Only two kinds of data ever leave the computer, and only when voice_share is True:
  library : the user's voice-library takes + the ambient clip (after recording changes)
  test    : clips from the 语音V2 test window with the results and the user's right / wrong marks
In-game audio is never captured for sharing (the running engine does not keep audio).

Upload = one zip per batch (manifest.json + wav files) to the online service endpoint
POST /voice/samples?kind=library|test, device auth like 问题反馈. Batches wait in
settings/voice_share_queue/ and are retried in a background thread; the open-source build has no
server address (core.cloud raises), so nothing is sent there.
"""

import io
import json
import logging
import os
import threading
import time
import uuid
import wave
import zipfile

from core import cloud

log = logging.getLogger(__name__)
SCHEMA = 'teggtouch.voice/1'
MAX_ZIP = 18 << 20
_lock = threading.Lock()
_worker = None


def consent():
    """None (never asked) | True | False."""
    v = cloud.get('voice_share')
    return v if v in (True, False) else None


def set_consent(value: bool):
    cloud.update(voice_share=bool(value))
    if value:
        kick()


def enabled() -> bool:
    return consent() is True


def queue_dir() -> str:
    from core.constants import APP_DIR
    return os.path.join(APP_DIR, 'settings', 'voice_share_queue')


def _meta(kind, lib):
    from core.constants import APP_VERSION
    from core import addons
    return {'schema': SCHEMA, 'kind': kind, 'app_version': APP_VERSION,
            'model_version': addons.installed_version('voice-model') or '',
            'level': (lib or {}).get('level', ''), 'mic': (lib or {}).get('mic', '') or 'default',
            'install': cloud.install_id(), 'created': time.strftime('%Y-%m-%dT%H:%M:%S'), 'items': []}


def _pcm_wav(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm)
    return buf.getvalue()


def _write_zip(kind, manifest, files):
    """files: {name: bytes}. Splits nothing; callers keep batches small."""
    os.makedirs(queue_dir(), exist_ok=True)
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=1))
        for name, content in files.items():
            z.writestr(name, content)
    blob = data.getvalue()
    if len(blob) > MAX_ZIP:
        log.warning('语音共享: 批次过大 (%d bytes)，丢弃', len(blob))
        return None
    path = os.path.join(queue_dir(), f'{kind}-{int(time.time())}-{uuid.uuid4().hex[:6]}.zip')
    with open(path + '.part', 'wb') as f:
        f.write(blob)
    os.replace(path + '.part', path)
    return path


def queue_library(lib, entry_ids=None):
    """Takes of the given entries (all when None) + the ambient clip."""
    if not enabled():
        return None
    from core import voice_library as vl
    manifest = _meta('library', lib)
    files = {}
    for e in lib['entries']:
        if entry_ids is not None and e['id'] not in entry_ids:
            continue
        for k, path in enumerate(vl.take_paths(e)):
            name = f"{e['id']}-{k + 1}.wav"
            with open(path, 'rb') as f:
                files[name] = f.read()
            manifest['items'].append({'file': name, 'entry': e['id'], 'text': e['text'], 'take': k + 1,
                                      'preset': bool(e.get('preset'))})
    amb = vl.ambient_path(lib)
    if amb:
        with open(amb, 'rb') as f:
            files['ambient.wav'] = f.read()
        manifest['items'].append({'file': 'ambient.wav', 'ambient': True})
    if not manifest['items']:
        return None
    path = _write_zip('library', manifest, files)
    kick()
    return path


def queue_test(records, lib):
    """records: test-window decisions [{id, text, path, score, latency_ms, hyp, audio, mark}]."""
    if not enabled() or not records:
        return None
    manifest = _meta('test', lib)
    files = {}
    for k, r in enumerate(records[:200]):
        item = {k2: r.get(k2) for k2 in ('id', 'text', 'keys', 'path', 'score', 'latency_ms', 'hyp', 'mark')}
        if r.get('audio'):
            name = f'test-{k + 1:03d}.wav'
            files[name] = _pcm_wav(r['audio'])
            item['file'] = name
        manifest['items'].append(item)
    path = _write_zip('test', manifest, files)
    kick()
    return path


def pending() -> list:
    try:
        return sorted(os.path.join(queue_dir(), n) for n in os.listdir(queue_dir()) if n.endswith('.zip'))
    except OSError:
        return []


def upload_one(path) -> bool:
    kind = 'test' if os.path.basename(path).startswith('test-') else 'library'
    with open(path, 'rb') as f:
        data = f.read()
    from core import feedback
    feedback.ensure_device()
    cloud.request('POST', f'/voice/samples?kind={kind}', data=data, auth=True, content_type='application/zip',
                  timeout=120)
    os.remove(path)
    return True


def _run():
    global _worker
    try:
        delay = 5
        for _ in range(6):
            items = pending()
            if not items or not enabled():
                return
            try:
                for p in items:
                    upload_one(p)
                return
            except cloud.CloudError as e:
                if e.status in (400, 413, 415):
                    log.warning('语音共享: 服务器拒收 %s (%s)，丢弃', p, e)
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                    continue
                if e.status in (503,) or e.status == 0 or e.status == 429:
                    log.info('语音共享: 暂时无法上传 (%s)，稍后重试', e)
                elif e.status == 401:
                    cloud.update(device=None, token=None)
                time.sleep(delay)
                delay = min(delay * 3, 600)
            except OSError:
                log.exception('语音共享: 读取队列失败')
                return
    finally:
        with _lock:
            _worker = None


def kick():
    """Start the background uploader if there is anything to send."""
    global _worker
    if not enabled() or not pending():
        return
    with _lock:
        if _worker is not None:
            return
        _worker = threading.Thread(target=_run, name='voice-share', daemon=True)
        _worker.start()


def summary():
    """{'count', 'bytes'} on the server for this device (privacy page)."""
    from core import feedback
    if not feedback.has_device():
        return {'count': 0, 'bytes': 0}
    return cloud.request('GET', '/voice/samples/summary', auth=True)


def delete_uploaded():
    from core import feedback
    for p in pending():
        try:
            os.remove(p)
        except OSError:
            pass
    if not feedback.has_device():
        return 0
    return cloud.request('DELETE', '/voice/samples', auth=True).get('deleted', 0)
