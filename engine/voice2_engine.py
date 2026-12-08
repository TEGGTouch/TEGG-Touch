"""
语音V2 引擎 — microphone thread around the voice-model add-on's Recognizer.

Same public interface as engine.voice_engine.VoiceEngine (command_recognized / status_changed /
error_occurred / audio_data_ready), so RunController and the test popups treat both alike, plus:
  detail(dict)          every decision (label, text, path, score, latency, hyp, audio when kept)
  meter(level_db, bg_db) ~10 Hz input / background level (test popup noise hint)

commands: [{'id', 'text', 'keys', 'action', 'takes': [wav...]}]  (core.voice_library.runtime_commands)
"""

import logging
import queue
import time as _time

from PyQt6.QtCore import QObject, QThread, pyqtSignal

from core.constants import VOICE_SAMPLE_RATE

logger = logging.getLogger(__name__)
CHUNK = 1600                    # 100 ms


class _Voice2Thread(QThread):
    command_recognized = pyqtSignal(str, str, str, int)
    status_changed = pyqtSignal(str)
    error_occurred = pyqtSignal(str)
    audio_data_ready = pyqtSignal(bytes)
    detail = pyqtSignal(dict)
    meter = pyqtSignal(float, float)
    templates_ready = pyqtSignal(dict)

    def __init__(self, commands, ambient, level, mic_index, keep_audio, lang='zh', long_press=False, parent=None,
                 long_factor=None):
        super().__init__(parent)
        self._commands = commands
        self._long_press = long_press
        self._long_factor = long_factor
        self._lang = 'en' if lang == 'en' else 'zh'
        self._ambient = ambient
        self._level = level
        self._mic_index = mic_index
        self._keep_audio = keep_audio
        self._running = False
        self._emit = True
        self._q = queue.Queue()
        self._rec = None
        self._pending_level = None

    def request_stop(self):
        self._emit = False
        self._running = False

    def set_level(self, level):
        self._pending_level = level

    def run(self):
        try:
            import sounddevice as sd
        except Exception as e:  # noqa: BLE001
            self.error_occurred.emit(f'voice.error_dep_missing:sounddevice ({e})')
            return
        from core import addons, voice_library
        if addons.status('voice-model') != 'ready':
            self.error_occurred.emit('voice2.error_model_missing')
            return
        # older than this app needs (core/addons REGISTRY): still tried — 1.0.2 works outside non-ASCII paths and
        # the player may be offline — but a failure then says 'update the module' (startup offers the update)
        old_module = addons.below_minimum('voice-model')
        if self._lang == 'en' and addons.status(voice_library.EN_ADDON) != 'ready':
            self.error_occurred.emit('voice2.error_en_missing')
            return
        if not self._commands:
            self.error_occurred.emit('voice.error_no_commands')
            return
        from core.msvc_runtime import runtime_ok
        if not runtime_ok():            # model pack installed while running: old msvcp140 already loaded
            self.error_occurred.emit('voice2.error_restart')
            return
        self.status_changed.emit('voice.status_loading')
        try:
            vv = addons.load('voice-model')
            if self._lang == 'en':        # SenseVoice from the English pack: text path + voice path on one model
                model = vv.open_en_model(addons.model_path(voice_library.EN_ADDON))
            else:
                model = vv.open_model(addons.model_path('voice-model'))
            entries = [{'id': c['id'], 'text': c['text'], 'takes': c.get('takes', [])} for c in self._commands]
            t0 = _time.perf_counter()
            templates = vv.prepare_templates(model, entries, self._ambient or None, cache_dir=voice_library.cache_dir())
            self.templates_ready.emit({'takes': dict(templates.take_count), 'voice_ready': sorted(templates.scale),
                                       'seconds': round(_time.perf_counter() - t0, 2)})
            # Chinese model: a phrase without Chinese characters ("AK") is matched by the user's recordings only
            rec_entries = entries if self._lang == 'en' else                 [dict(e, text=e['text'] if voice_library.has_cjk(e['text']) else '') for e in entries]
            long_press = self._long_press or any(c.get('action') == 'auto' for c in self._commands)
            kw = dict(level=self._level, keep_audio=self._keep_audio, long_press=long_press)
            try:                                        # long_factor (长音判定) needs voice-model >= 1.0.2
                self._rec = vv.Recognizer(model, rec_entries, templates, long_factor=self._long_factor, **kw) \
                    if self._long_factor else vv.Recognizer(model, rec_entries, templates, **kw)
            except TypeError:
                self._rec = vv.Recognizer(model, rec_entries, templates, **kw)
        except Exception as e:  # noqa: BLE001
            logger.exception('语音V2: 模型加载失败')
            self.error_occurred.emit('voice2.error_addon_old' if old_module else f'voice.error_model_load:{e}')
            return
        if not self._emit:
            return
        by_id = {c['id']: c for c in self._commands}
        stream = None
        try:
            kw = dict(samplerate=VOICE_SAMPLE_RATE, blocksize=CHUNK, dtype='int16', channels=1, callback=self._cb)
            if self._mic_index is not None:
                kw['device'] = self._mic_index
            stream = sd.RawInputStream(**kw)
            stream.start()
        except Exception as e:  # noqa: BLE001
            self.error_occurred.emit(f'voice.error_no_mic:{e}')
            return
        self._running = True
        self.status_changed.emit('voice.status_listening')
        last_meter = 0.0
        auto_down = set()                   # 自动 phrases pressed by a long sound, released when it ends
        try:
            while self._running:
                try:
                    data = self._q.get(timeout=0.2)
                except queue.Empty:
                    continue
                if self._pending_level:
                    self._rec.set_level(self._pending_level)
                    self._pending_level = None
                try:
                    events = self._rec.feed(data)
                except Exception:  # noqa: BLE001
                    logger.exception('语音V2: 识别异常')
                    continue
                now = _time.monotonic()
                if now - last_meter > 0.1:
                    last_meter = now
                    self.meter.emit(float(self._rec.level_db), float(self._rec.background_db))
                for ev in events:
                    c = by_id.get(ev.label)
                    if not c or not self._running:
                        continue
                    kind = getattr(ev, 'kind', '')
                    action = self._key_action(c, ev, auto_down)
                    if action:
                        self.command_recognized.emit(c['text'], c.get('keys', ''), action, ev.latency_ms)
                    self.detail.emit({'id': ev.label, 'text': c['text'], 'keys': c.get('keys', ''),
                                      'action': c.get('action', 'click'), 'path': ev.path, 'score': ev.score,
                                      'latency_ms': ev.latency_ms, 'hyp': ev.hyp, 'audio': ev.audio,
                                      'dur': getattr(ev, 'dur', 0.0), 'kind': kind, 'early': getattr(ev, 'early', False)})
        finally:
            self._emit = False
            self._running = False
            if stream:
                try:
                    stream.stop()
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass
            self.status_changed.emit('voice.status_stopped')

    @staticmethod
    def _key_action(c, ev, auto_down):
        """what the recognised phrase does to its key now ('' = nothing); RunController._on_voice_command runs it.

        'click:<ms>'  click, holding the key ms           'tap:<ms>'  自动 short: stops this key's long effect if
        'press[@s]'   hold (until stopped / s seconds)                one is running, else click:<ms>
        'repeat:<ms>[@s]'  连击 every ms (until stopped / s)          'stop'  end this key's long effect
        自动 long effect = press | repeat; it stops when the sound ends ('voice'), at 取消操作 ('cancel') or after
        stop_s ('time'). A long sound only known at its end does a short tap for 'voice', the effect otherwise."""
        action = c.get('action', 'click')
        kind = getattr(ev, 'kind', '')
        ms = int(c.get('click_ms', 50) or 50)
        if action != 'auto':
            if kind == 'long_end':
                return ''
            return f'click:{ms}' if action == 'click' else action
        hold = c.get('hold', 'voice')
        if kind == 'long_end':
            if ev.label in auto_down:
                auto_down.discard(ev.label)
                return 'stop' if hold == 'voice' else ''
            return ''
        if kind != 'long':
            return f'tap:{ms}'
        early = getattr(ev, 'early', False)
        if hold == 'voice' and not early:
            return f'tap:{ms}'                  # the sound is over already: nothing left to hold
        effect = f"repeat:{int(c.get('repeat_ms', 120) or 120)}" if c.get('long') == 'repeat' else 'press'
        if hold == 'time':
            effect += f"@{float(c.get('stop_s', 2.0) or 2.0):g}"
        elif hold == 'voice':
            auto_down.add(ev.label)
        return effect

    def _cb(self, indata, frames, time_info, status):
        if not self._emit:
            return
        raw = bytes(indata)
        self._q.put(raw)
        try:
            self.audio_data_ready.emit(raw)
        except RuntimeError:
            self._emit = False


class Voice2Engine(QObject):
    command_recognized = pyqtSignal(str, str, str, int)
    status_changed = pyqtSignal(str)
    error_occurred = pyqtSignal(str)
    audio_data_ready = pyqtSignal(bytes)
    detail = pyqtSignal(dict)
    meter = pyqtSignal(float, float)
    templates_ready = pyqtSignal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.isRunning()

    def start(self, commands, language='zh-CN', mic_device=None, chunk_size=None, ambient='', level='normal',
              keep_audio=False, lang='zh', long_press=False, long_factor=None):
        """lang: 语音V2 recording language 'zh' | 'en' (English needs the voice-model-en pack)."""
        if self.is_running:
            self.stop()
        mic_index = None
        if isinstance(mic_device, int):
            mic_index = mic_device
        elif isinstance(mic_device, str) and mic_device:
            from engine.voice_engine import resolve_mic_device
            mic_index = resolve_mic_device(mic_device)
        t = _Voice2Thread(commands, ambient, level, mic_index, keep_audio, lang=lang, long_press=long_press, parent=self,
                          long_factor=long_factor)
        for name in ('command_recognized', 'status_changed', 'audio_data_ready', 'detail', 'meter', 'templates_ready'):
            getattr(t, name).connect(getattr(self, name))
        t.error_occurred.connect(self._on_error)
        self._thread = t
        t.start()
        logger.info('Voice2Engine started: lang=%s, cmds=%d, mic=%s, level=%s', lang, len(commands), mic_device, level)

    def set_level(self, level):
        if self._thread:
            self._thread.set_level(level)

    def stop(self):
        if not self._thread:
            return
        t = self._thread
        t.request_stop()
        for name in ('command_recognized', 'status_changed', 'error_occurred', 'audio_data_ready', 'detail', 'meter',
                     'templates_ready'):
            try:
                getattr(t, name).disconnect()
            except (TypeError, RuntimeError):
                pass
        if t.isRunning() and not t.wait(8000):
            logger.warning('Voice2Engine: thread timeout, terminating')
            t.terminate()
            t.wait(2000)
        self._thread = None
        logger.info('Voice2Engine stopped')

    def _on_error(self, key):
        logger.error('Voice2Engine error: %s', key)
        self.error_occurred.emit(key)
