"""
TEGG Touch - views/hand3d.py
Hand illustrations from real hand data: the WebXR generic hand (assets/hand3d/hand_right.glb, MIT,
skinned glTF, 25 joints) posed from MediaPipe's 21 landmarks and drawn in grey with QPainter — numpy
skinning, depth-sorted triangles, per-vertex light interpolated across each triangle by a linear
gradient (smooth shading), supersampled. No OpenGL, nothing new to install.

Posing: the palm is turned onto the landmarks' palm (wrist, index / middle / little finger roots);
each finger bone is then swung onto the direction between its landmarks. Bone lengths stay the
model's, so every hand looks like a hand. Landmarks are the add-on's normalised samples (63 numbers:
x right, y down, z away from the camera, wrist at 0, palm size 1; left hands mirrored into right).

Used for: built-in and custom gesture icons, the user's own poses, and animated finger actions
(preset clips in assets/hand3d/preset_hands.json; the user's own from their recording).
"""

from __future__ import annotations

import json
import math
import os
import struct
import threading
from collections import OrderedDict

from PyQt6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QPen, QPixmap, QPolygonF
from PyQt6.QtWidgets import QLabel

GREY = (206, 204, 201)
_LIGHT = (-0.35, -0.55, -1.0)
# MediaPipe landmark → WebXR joint; metacarpals (5, 10, 15, 20) turn with the palm
MP_TO_XR = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 6, 6: 7, 7: 8, 8: 9, 9: 11, 10: 12, 11: 13, 12: 14,
            13: 16, 14: 17, 15: 18, 16: 19, 17: 21, 18: 22, 19: 23, 20: 24}
XR_TO_MP = {v: k for k, v in MP_TO_XR.items()}
PARENT = {0: -1}
for _base in (1, 5, 10, 15, 20):
    PARENT[_base] = 0
    for _j in range(_base + 1, (4 if _base == 1 else _base + 4) + 1):
        PARENT[_j] = _j - 1
CHILD = {p: j for j, p in PARENT.items() if p >= 0 and j - 1 == p}
_COMP = {5121: 'u1', 5123: 'u2', 5125: 'u4', 5126: 'f4'}
_NCOMP = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}


def _asset(*parts):
    from core.constants import APP_DIR
    return os.path.join(APP_DIR, 'assets', 'hand3d', *parts)


def _load_glb(path):
    import numpy as np
    data = open(path, 'rb').read()
    magic, _version, length = struct.unpack_from('<III', data, 0)
    if magic != 0x46546C67:
        raise ValueError('not a glb file')
    off, js, binary = 12, None, None
    while off < length:
        clen, ctype = struct.unpack_from('<II', data, off)
        chunk = data[off + 8: off + 8 + clen]
        if ctype == 0x4E4F534A:
            js = json.loads(chunk.decode('utf-8'))
        elif ctype == 0x004E4942:
            binary = chunk
        off += 8 + clen

    def accessor(idx):
        acc = js['accessors'][idx]
        view = js['bufferViews'][acc['bufferView']]
        dtype = np.dtype('<' + _COMP[acc['componentType']])
        n = _NCOMP[acc['type']]
        start = view.get('byteOffset', 0) + acc.get('byteOffset', 0)
        stride = view.get('byteStride') or dtype.itemsize * n
        count = acc['count']
        rows = [np.frombuffer(binary, dtype=dtype, count=n, offset=start + i * stride) for i in range(count)] \
            if stride != dtype.itemsize * n else None
        arr = np.stack(rows) if rows is not None else np.frombuffer(binary, dtype=dtype, count=count * n, offset=start).reshape(count, n)
        if acc.get('normalized') and dtype.kind == 'u':
            arr = arr.astype(np.float64) / np.iinfo(dtype).max
        return arr
    return js, accessor


class Hand3D:
    def __init__(self, path=None):
        import numpy as np
        self.np = np
        js, accessor = _load_glb(path or _asset('hand_right.glb'))
        prim = js['meshes'][0]['primitives'][0]
        a = prim['attributes']
        self.pos = accessor(a['POSITION']).astype(np.float64)
        self.nrm = accessor(a['NORMAL']).astype(np.float64)
        self.jnt = accessor(a['JOINTS_0']).astype(np.int64)
        w = accessor(a['WEIGHTS_0']).astype(np.float64)
        self.wgt = w / w.sum(axis=1, keepdims=True)
        self.tri = accessor(prim['indices']).reshape(-1, 3).astype(np.int64)
        ibm = accessor(js['skins'][0]['inverseBindMatrices']).reshape(-1, 4, 4).transpose(0, 2, 1)
        bind = np.linalg.inv(ibm)
        self.bp = bind[:, :3, 3]
        self.palm_len = float(np.linalg.norm(self.bp[11] - self.bp[0]))
        self.hom = np.concatenate([self.pos, np.ones((len(self.pos), 1))], axis=1)
        light = np.array(_LIGHT)
        self.light = light / np.linalg.norm(light)

    def _frame(self, wrist, index, pinky, middle):
        np = self.np
        a = middle - wrist
        a = a / (np.linalg.norm(a) or 1)
        b = index - pinky
        b = b - a * np.dot(a, b)
        b = b / (np.linalg.norm(b) or 1)
        return np.stack([a, b, np.cross(a, b)], axis=1)

    def _swing(self, u, v):
        np = self.np
        u = u / (np.linalg.norm(u) or 1)
        v = v / (np.linalg.norm(v) or 1)
        c = float(np.dot(u, v))
        axis = np.cross(u, v)
        s = float(np.linalg.norm(axis))
        if s < 1e-8:
            return np.eye(3) if c > 0 else -np.eye(3)
        axis = axis / s
        k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
        ang = math.atan2(s, c)
        return np.eye(3) + math.sin(ang) * k + (1 - math.cos(ang)) * k @ k

    def pose(self, sample):
        """63-number sample → (vertices, normals) of the posed mesh, in landmark space."""
        np = self.np
        lm = np.asarray(sample, dtype=np.float64).reshape(21, 3)
        bp = self.bp
        r_palm = self._frame(lm[0], lm[5], lm[17], lm[9]) @ self._frame(bp[0], bp[6], bp[21], bp[11]).T
        n = len(bp)
        delta = [None] * n
        q = np.zeros((n, 3))
        for j in range(n):
            p = PARENT[j]
            if j in CHILD and j in XR_TO_MP and CHILD[j] in XR_TO_MP:
                d_tgt = lm[XR_TO_MP[CHILD[j]]] - lm[XR_TO_MP[j]]
                delta[j] = self._swing(r_palm @ (bp[CHILD[j]] - bp[j]), d_tgt) @ r_palm
            elif p < 0 or j in (5, 10, 15, 20):
                delta[j] = r_palm
            else:
                delta[j] = delta[p]
            if p >= 0:
                q[j] = q[p] + delta[p] @ (bp[j] - bp[p])
        mats = np.zeros((n, 3, 4))
        for j in range(n):
            mats[j, :, :3] = delta[j]
            mats[j, :, 3] = q[j] - delta[j] @ bp[j]
        v = np.zeros_like(self.pos)
        nn = np.zeros_like(self.nrm)
        for k in range(4):
            m = mats[self.jnt[:, k]]
            w = self.wgt[:, k:k + 1]
            v += w * np.einsum('vij,vj->vi', m, self.hom)
            nn += w * np.einsum('vij,vj->vi', m[:, :, :3], self.nrm)
        nn /= np.linalg.norm(nn, axis=1, keepdims=True) + 1e-9
        return v, nn

    def bounds(self, samples, offsets=None):
        """(lo, hi) of the drawn hand over several poses, so a clip keeps one framing."""
        np = self.np
        pts = []
        for i, s in enumerate(samples):
            v, _ = self.pose(s)
            if offsets:
                v = v + np.array([offsets[i][0], offsets[i][1], 0]) * self.palm_len
            pts.append(v[:, :2])
        allp = np.concatenate(pts)
        return allp.min(axis=0), allp.max(axis=0)

    def render(self, sample, size, mirror=False, frame=None, offset=(0.0, 0.0), color=GREY) -> QImage:
        """One illustration (transparent background). frame: (lo, hi) bounds to share across a clip."""
        np = self.np
        ss = 3 if size >= 80 else 2
        w = h = int(size * ss)
        v, nn = self.pose(sample)
        v = v + np.array([offset[0], offset[1], 0]) * self.palm_len
        lo, hi = frame if frame is not None else (v[:, :2].min(axis=0), v[:, :2].max(axis=0))
        if mirror:
            v = v * np.array([-1, 1, 1])
            nn = nn * np.array([-1, 1, 1])
            lo, hi = np.array([-hi[0], lo[1]]), np.array([-lo[0], hi[1]])
        span = float(max(hi - lo)) * 1.08 or 1.0
        scale = w / span
        centre = (lo + hi) / 2
        sx = w / 2 + (v[:, 0] - centre[0]) * scale
        sy = h / 2 + (v[:, 1] - centre[1]) * scale
        tri = self.tri
        fn = nn[tri].mean(axis=1)
        keep = fn[:, 2] / (np.linalg.norm(fn, axis=1) + 1e-9) <= 0.35          # facing the camera
        tri = tri[keep]
        tri = tri[np.argsort(-v[tri, 2].mean(axis=1))]                         # far first
        lambert = np.clip(nn @ self.light, 0, 1)
        view = np.clip(-nn[:, 2], 0, 1)
        bright = (0.40 + 0.52 * lambert + 0.14 * view ** 3) * (1 - 0.35 * (1 - view) ** 4)
        p0 = np.stack([sx[tri[:, 0]], sy[tri[:, 0]]], axis=1)
        p1 = np.stack([sx[tri[:, 1]], sy[tri[:, 1]]], axis=1)
        p2 = np.stack([sx[tri[:, 2]], sy[tri[:, 2]]], axis=1)
        b = bright[tri]
        e1, e2 = p1 - p0, p2 - p0
        det = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
        safe = np.where(np.abs(det) < 1e-6, 1.0, det)
        g = np.stack([(b[:, 1] - b[:, 0]) * e2[:, 1] - (b[:, 2] - b[:, 0]) * e1[:, 1],
                      (b[:, 2] - b[:, 0]) * e1[:, 0] - (b[:, 1] - b[:, 0]) * e2[:, 0]], axis=1) / safe[:, None]
        gg = (g * g).sum(axis=1)
        lo_b, hi_b = b.min(axis=1), b.max(axis=1)
        flat = (np.abs(det) < 1e-6) | (hi_b - lo_b < 1e-3) | (gg < 1e-12)
        gg = np.where(flat, 1.0, gg)
        start = p0 + g * ((lo_b - b[:, 0]) / gg)[:, None]
        end = p0 + g * ((hi_b - b[:, 0]) / gg)[:, None]
        base = np.array(color, dtype=np.float64)
        c_lo = np.clip(base[None, :] * lo_b[:, None], 0, 255).astype(int)
        c_hi = np.clip(base[None, :] * hi_b[:, None], 0, 255).astype(int)
        c_mid = np.clip(base[None, :] * b.mean(axis=1)[:, None], 0, 255).astype(int)
        img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        painter = QPainter(img)
        for t in range(len(tri)):
            poly = QPolygonF([QPointF(*p0[t]), QPointF(*p1[t]), QPointF(*p2[t])])
            if flat[t]:
                brush = QBrush(QColor(*c_mid[t]))
            else:
                grad = QLinearGradient(QPointF(*start[t]), QPointF(*end[t]))
                grad.setColorAt(0, QColor(*c_lo[t]))
                grad.setColorAt(1, QColor(*c_hi[t]))
                brush = QBrush(grad)
            painter.setPen(QPen(brush, 1.0))
            painter.setBrush(brush)
            painter.drawPolygon(poly)
        painter.end()
        return img.scaled(int(size), int(size), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)


_hand = None
_hand_lock = threading.Lock()
_cache = OrderedDict()
_CACHE_MAX = 400
RENDER_VERSION = 1                       # bump when the drawing changes: the disk cache is keyed by it


def _disk_dir():
    from core.constants import APP_DIR
    return os.path.join(APP_DIR, 'settings', 'cache', 'hand3d')


def _disk_path(key):
    import hashlib
    digest = hashlib.sha1(repr((RENDER_VERSION, key)).encode('utf-8')).hexdigest()[:24]
    return os.path.join(_disk_dir(), digest + '.png')


def _load_disk(key):
    path = _disk_path(key)
    if not os.path.isfile(path):
        return None
    img = QImage(path)
    if img.isNull():
        return None
    pix = QPixmap.fromImage(img)
    pix.setDevicePixelRatio(key[-1])
    return pix


def _save_disk(key, img):
    try:
        os.makedirs(_disk_dir(), exist_ok=True)
        path = _disk_path(key)
        img.save(path + '.tmp.png', 'PNG')
        os.replace(path + '.tmp.png', path)
    except OSError:
        pass


def _numpy_ready() -> bool:
    """numpy is not in the installer (it ships with the camera component): put the component's
    packages on sys.path when needed. True when numpy can be imported."""
    try:
        import numpy  # noqa: F401
        return True
    except ImportError:
        pass
    try:
        from core import addons
        if addons.status('video-assist') == 'ready':
            addons.load('video-assist')
            import numpy  # noqa: F401,F811
            return True
    except Exception:
        import logging
        logging.getLogger(__name__).debug('numpy not available for the 3D hand', exc_info=True)
    return False


def hand() -> Hand3D | None:
    """The shared model, or None when it can not be loaded (callers fall back to the flat icons).
    A missing numpy is not remembered: once the camera component is there, the next call works."""
    global _hand
    with _hand_lock:
        if _hand is None:
            if not _numpy_ready():
                return None
            try:
                _hand = Hand3D()
            except Exception:
                import logging
                logging.getLogger(__name__).exception('3D 手模型加载失败')
                _hand = False
        return _hand or None


_medoids = {}


def medoid(samples):
    """The most typical real frame of a recording (an average would blur the shape). Memoised."""
    samples = [s for s in samples or () if len(s) >= 63]
    if not samples:
        return None
    memo = (len(samples), tuple(samples[0][:9]), tuple(samples[-1][:9]), tuple(samples[len(samples) // 2][:9]))
    if memo in _medoids:
        return _medoids[memo]
    _medoids[memo] = result = _medoid(samples)
    return result


def _medoid(samples):
    if len(samples) > 40:
        step = len(samples) / 40
        samples = [samples[int(i * step)] for i in range(40)]

    def dist(a, b):
        return sum((x - y) ** 2 for x, y in zip(a, b))
    return min(samples, key=lambda s: sum(dist(s, o) for o in samples))


class _Notifier(QObject):
    rendered = pyqtSignal(object)          # [(key, QImage)] from the background thread
    updated = pyqtSignal()                 # new pictures in the cache: redraw icons


_notifier = None
_queue = []
_queued = set()
_queue_lock = threading.Lock()
_queue_busy = False


def notifier() -> _Notifier:
    """Create in the GUI thread (first call). `updated` fires when background icons are ready."""
    global _notifier
    if _notifier is None:
        _notifier = _Notifier()
        _notifier.rendered.connect(_store_rendered)
    return _notifier


def _store_rendered(items):
    try:
        for key, img in items:
            pix = QPixmap.fromImage(img)
            pix.setDevicePixelRatio(key[-1])
            _cache[key] = pix
            _queued.discard(key)
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
        _notifier.updated.emit()
    except Exception:
        import logging
        logging.getLogger(__name__).exception('手势图标缓存失败')


def _render_queue():
    """Background thread: render queued icons, hand them to the GUI thread in small batches."""
    global _queue_busy
    model = hand()
    while True:
        with _queue_lock:
            batch, _queue[:] = _queue[:6], _queue[6:]
            if not batch:
                _queue_busy = False
                return
        done = []
        for key, sample in batch:
            try:
                if model:
                    img = model.render(sample, key[1] * key[3], key[2])
                    _save_disk(key, img)
                    done.append((key, img))
            except Exception:
                import logging
                logging.getLogger(__name__).exception('手势图标渲染失败')
        if done:
            try:
                _notifier.rendered.emit(done)
            except RuntimeError:                  # the app is closing
                return


def pixmap(sample, size, mirror=False, ratio=2.0, wait=True) -> QPixmap | None:
    """Still illustration of one hand pose (cached). wait=False: if it is not cached yet, queue it for
    the background thread and return None at once (the caller shows a placeholder and redraws on
    notifier().updated) — keeps windows quick to open."""
    global _queue_busy
    if sample is None or len(sample) < 63:
        return None
    key = (tuple(round(x, 3) for x in sample[:63]), size, mirror, ratio)
    pix = _cache.get(key)
    if pix is None:
        pix = _load_disk(key)                    # drawn before (this run or an earlier one)
        if pix is not None:
            _cache[key] = pix
            return pix
    if pix is None and not wait:
        notifier()
        with _queue_lock:
            if key not in _queued:
                _queued.add(key)
                _queue.append((key, list(sample[:63])))
            start = not _queue_busy
            _queue_busy = True
        if start:
            threading.Thread(target=_render_queue, name='tegg-hand3d-icons', daemon=True).start()
        return None
    model = hand()
    if model is None:
        return None
    if pix is None:
        img = model.render(sample, size * ratio, mirror)
        _save_disk(key, img)
        pix = QPixmap.fromImage(img)
        pix.setDevicePixelRatio(ratio)
        _cache[key] = pix
        if len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    else:
        _cache.move_to_end(key)
    return pix


_preset = None


def preset() -> dict:
    """assets/hand3d/preset_hands.json, read once."""
    global _preset
    if _preset is None:
        try:
            with open(_asset('preset_hands.json'), encoding='utf-8') as f:
                _preset = json.load(f)
        except (OSError, ValueError):
            _preset = {}
    return _preset


def _clip_keys(items, size, mirror, ratio):
    import hashlib
    ident = hashlib.sha1(repr([(tuple(round(x, 3) for x in it['s'][:63]), it.get('dx', 0.0), it.get('dy', 0.0))
                               for it in items]).encode('utf-8')).hexdigest()[:16]
    return [('clip', ident, i, size, mirror, ratio) for i in range(len(items))]


def _render_clip_images(model, items, size, mirror, ratio):
    samples = [it['s'] for it in items]
    offsets = [(it.get('dx', 0.0), it.get('dy', 0.0)) for it in items]
    frame = model.bounds(samples[::4] + samples[-1:], offsets[::4] + offsets[-1:])
    return [model.render(s, size * ratio, mirror, frame, o) for s, o in zip(samples, offsets)]


def prewarm_standard():
    """Background: draw the icons and clips every camera window shows into the disk cache (once)."""
    model = hand()
    if model is None:
        return
    data = preset()
    ratio = 2.0
    for mirror in (False, True):
        for kind, sample in (data.get('poses') or {}).items():
            # 44: 空气鼠标 / 移动的行; 36 和 96: 还没录的自定义手势 (列表 / 编辑页) 用张开手掌占位
            for size in ((44, 36, 96) if kind == 'open' else (44,)):
                key = (tuple(round(x, 3) for x in sample[:63]), size, mirror, ratio)
                if not os.path.isfile(_disk_path(key)):
                    _save_disk(key, model.render(sample, size * ratio, mirror))
        for sample in (data.get('gestures') or {}).values():
            key = (tuple(round(x, 3) for x in sample[:63]), 36, mirror, ratio)
            if not os.path.isfile(_disk_path(key)):
                _save_disk(key, model.render(sample, 36 * ratio, mirror))
        for item in ('left', 'right', 'scroll'):
            clip = (data.get('clips') or {}).get(item) or []
            keys = _clip_keys(clip, 44, mirror, ratio)
            if clip and not all(os.path.isfile(_disk_path(k)) for k in keys):
                for k, img in zip(keys, _render_clip_images(model, clip, 44, mirror, ratio)):
                    _save_disk(k, img)


class _ClipJob(QObject):
    done = pyqtSignal(object)            # list of QImage


def render_clip_async(items, size, mirror, receiver, ratio=2.0):
    """items: [{'s': sample, 'dx', 'dy'}] → receiver(list of QPixmap) in the GUI thread when ready.
    Rendering (~25 ms a frame) runs in a background thread; QImage painting is thread-safe."""
    model = hand()
    if model is None or not items:
        return None
    keys = _clip_keys(items, size, mirror, ratio)
    cached = [_load_disk(k) for k in keys] if all(os.path.isfile(_disk_path(k)) for k in keys) else None
    if cached and all(p is not None for p in cached):
        QTimer.singleShot(0, lambda: receiver(cached))     # drawn before: no rendering at all
        return None
    job = _ClipJob()

    def finished(images):
        # PyQt6 aborts the whole app on an exception in a slot: never let one escape from here
        try:
            _deliver(images)
        except Exception:
            import logging
            logging.getLogger(__name__).exception('手势动画显示失败')

    def _deliver(images):
        pixmaps = []
        for img in images:
            pix = QPixmap.fromImage(img)
            pix.setDevicePixelRatio(ratio)
            pixmaps.append(pix)
        receiver(pixmaps)
    job.done.connect(finished)

    def work():
        try:
            images = _render_clip_images(model, items, size, mirror, ratio)
            for k, img in zip(keys, images):
                _save_disk(k, img)
            job.done.emit(images)
        except Exception:
            import logging
            logging.getLogger(__name__).exception('手势动画渲染失败')
    threading.Thread(target=work, name='tegg-hand3d', daemon=True).start()
    return job                               # keep a reference until done


class AnimatedHand(QLabel):
    """A looping hand animation (or a still picture) of a fixed size; plays only while visible."""

    def __init__(self, size=44, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setStyleSheet('background: transparent;')
        self._size = size
        self._frames = []
        self._i = 0
        self._job = None
        self._timer = QTimer(self)
        self._timer.setInterval(66)                  # clips are 15 fps
        self._timer.timeout.connect(self._step)

    def set_still(self, pix):
        self._job = None
        self._frames = [pix] if pix is not None else []
        self._timer.stop()
        self.setPixmap(pix) if pix is not None else self.clear()

    def set_clip(self, items, mirror=False, still=None):
        """items: clip frames ({'s', 'dx', 'dy'}); shows `still` (or the first pose) until rendered."""
        self._timer.stop()
        first = still or (pixmap(items[0]['s'], self._size, mirror, wait=False) if items else None)
        if first is not None:
            self.setPixmap(first)
        token = object()
        self._token = token

        def ready(pixmaps, t=token):
            from PyQt6 import sip
            if sip.isdeleted(self) or getattr(self, '_token', None) is not t:
                return                       # the window closed (or a newer clip) before rendering finished
            self._frames, self._i = pixmaps, 0
            if self.isVisible() and len(pixmaps) > 1:
                self._timer.start()
        self._job = render_clip_async(items, self._size, mirror, ready)

    def _step(self):
        if not self._frames:
            return
        self._i = (self._i + 1) % len(self._frames)
        self.setPixmap(self._frames[self._i])

    def showEvent(self, event):
        super().showEvent(event)
        if len(self._frames) > 1:
            self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)
