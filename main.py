"""
TEGG Touch 蛋挞 (PyQt6) - Entry Point
"""

import sys
import os
import time

_T0 = time.time()
import json
import logging

# exe 所在目录（无论从哪里启动）。所有用户数据路径都锚定到这里的绝对路径，
# 不再依赖 CWD；下面的 chdir 仅作兼容兜底 (assets 等少数相对引用)。
if getattr(sys, 'frozen', False):
    _APP_DIR = os.path.dirname(sys.executable)
else:
    _APP_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(_APP_DIR)

# 补充包: 上次运行时正在使用、已下载好的新版本在这里换上 (必须在下面加载模型包里的 DLL 之前)
_addon_updates = []
if '--mcp' not in sys.argv and '--hidhide-watchdog' not in sys.argv:
    try:
        from core.addons import apply_staged as _apply_addon_updates
        _addon_updates = _apply_addon_updates(os.path.join(_APP_DIR, 'addons'))
    except Exception as _e:  # noqa: BLE001
        _addon_updates = [('?', f'failed: {_e}')]

# 语音V2 模型包 (onnxruntime) 需要较新的 msvcp140.dll; PyQt6 自带 2020 年的旧版, 先加载谁就用谁。
# 必须在任何 PyQt6 导入之前 (见 core/msvc_runtime.py)
from core.msvc_runtime import preload as _preload_msvc
_preload_msvc(_APP_DIR)

# 给用户自己的 AI agent 用的 MCP 服务 (stdio): 不开界面、不写会话日志, 见 core/mcp_server.py
if '--mcp' in sys.argv:
    from core.mcp_server import main as _mcp_main
    sys.exit(_mcp_main())

# 手柄辅助看门狗: 蛋挞隐藏着真手柄时意外退出, 由它把手柄还原 (见 core/hidhide_watchdog.py)
if '--hidhide-watchdog' in sys.argv:
    from core.hidhide_watchdog import main as _watchdog_main
    sys.exit(_watchdog_main(sys.argv))

# 日志系统 (按会话归档 + UTF-8 + 环境头 + 异常钩子)
from core.log_setup import setup_logging, install_excepthook
_debug = ('--debug' in sys.argv) or bool(os.environ.get('TEGG_DEBUG'))
setup_logging(debug=_debug)
install_excepthook()
for _addon_id, _result in _addon_updates:
    logging.getLogger(__name__).info('补充包更新 (启动时换上): %s -> %s', _addon_id, _result)
logger = logging.getLogger(__name__)

# 系统层调优：高优先级 + 刷新率自适应 (Win 平台生效，结果缓存)
from core.system_tuning import boost_process_priority, frame_interval_ms
boost_process_priority()
frame_interval_ms()  # 提前预热并打印 Hz

# ═══ i18n 初始化（必须在所有 UI 模块导入之前） ═══
from core.i18n import load_locale, t


def _detect_language():
    """从 settings/hotkeys.json 读取 language 字段，默认 zh-CN。"""
    try:
        hk_path = os.path.join(_APP_DIR, "settings", "hotkeys.json")
        if os.path.exists(hk_path):
            with open(hk_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data.get("language", "zh-CN")
    except Exception:
        pass
    return "zh-CN"


load_locale(_detect_language())

# 依赖检查
try:
    import keyboard
except ImportError:
    msg = t("app.dep_missing_msg")
    print(msg)
    sys.exit(1)

from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon
from views.overlay_window import OverlayWindow


def _show_post_update_notice(parent):
    """新版首启: 若检测到更新完成标记, 弹窗告知"已更新到 vX + 程序位置"。
    就地更新不改用户文件夹名, 此提示解决"找不到新版装哪了"。"""
    try:
        from core.update_installer import consume_post_update_marker
        install_dir = consume_post_update_marker()
        if not install_dir:
            return
        parent._just_updated = True          # add-ons follow at once (_check_for_updates)
        from views.post_update_dialog import PostUpdateDialog
        dlg = PostUpdateDialog(install_dir, parent)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        parent._post_update_dialog = dlg
    except Exception as e:
        logger.warning(f"显示更新完成提示失败: {e}")


def _check_for_updates(parent):
    """启动后台更新检查，有新版本时弹窗提示, 用户点立即更新走自动下载 + 安装流程。
    组件 (core/addon_updates.py) 跟在后面: 本体没有新版时再查 (新组件可能要求新本体);
    刚更新完本体, 或「一键更新」先装了本体 → 这次启动不等一天, 直接把组件全部更新。"""
    from core import addon_updates
    from core.update_checker import UpdateChecker
    from views.update_dialog import start_update_flow

    if addon_updates.take_after_restart() or getattr(parent, '_just_updated', False):
        _check_addon_updates(parent, force=True, auto_start=True)
    state = {'app_update': False}

    def on_app_update(release):
        state['app_update'] = True
        start_update_flow(parent, release)

    checker = UpdateChecker(parent)
    checker.update_available.connect(on_app_update)
    checker.finished.connect(lambda: None if state['app_update'] else _check_addon_updates(parent))
    checker.start()
    parent._update_checker = checker


class _AddonCheckResult(QObject):
    ready = pyqtSignal(object, bool)          # pending list, auto_start


def _check_addon_updates(parent, force=False, auto_start=False):
    """组件更新检查 (后台线程), 有新版就弹「组件更新」窗口。一天一次; 有组件低于本体要求的最低版本时每次启动都查。"""
    from core import addon_updates
    if getattr(parent, '_addon_check_running', False) or getattr(parent, '_addon_checked', False):
        return                                # once per start
    if not (force or addon_updates.required_ids() or addon_updates.should_check()):
        return
    parent._addon_check_running = True
    parent._addon_checked = True
    bridge = _AddonCheckResult(parent)

    def show(pending, auto):
        parent._addon_check_running = False
        if not pending:
            return
        from views.addon_update_dialog import show_for
        dlg = show_for(pending, parent, auto_start=auto)
        if hasattr(parent, '_refresh_voice_state'):
            dlg.updated.connect(parent._refresh_voice_state)

    bridge.ready.connect(show)
    parent._addon_check_bridge = bridge

    def work():
        pending = []
        try:
            pending = addon_updates.check()
            addon_updates.save_check()
            logger.info("组件更新检查: %s", ', '.join(f'{p.addon_id} {p.installed}->{p.release.version}' for p in pending) or '都是最新')
        except Exception as e:  # noqa: BLE001
            logger.info("组件更新检查失败: %s", e)
        try:
            bridge.ready.emit(pending, auto_start)
        except RuntimeError:                  # quitting
            pass

    import threading
    threading.Thread(target=work, name='tegg-addon-check', daemon=True).start()



def _start_telemetry(window):
    try:
        from core import telemetry
        telemetry.start(startup_ms=int((time.time() - _T0) * 1000) - 1500)
        from views.telemetry_notice import maybe_show
        window._telemetry_notice = maybe_show(window, lambda: window._open_hotkey_settings(page='privacy'))
    except Exception:
        logger.exception("使用统计启动失败")


def _restart_process():
    """按当前运行方式重新启动: 打包版启动 exe, 源码版用同一解释器运行 main.py。"""
    import subprocess
    if getattr(sys, 'frozen', False):
        args = [sys.executable] + sys.argv[1:]
    else:
        args = [sys.executable, os.path.abspath(sys.argv[0])] + sys.argv[1:]
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')  # 新进程不继承打包运行时状态
    try:
        subprocess.Popen(args, cwd=_APP_DIR, env=env, close_fds=True)
        logger.info("Restarting: %s", args)
    except Exception as e:
        logger.error(f"重启失败: {e}")


def main():
    try:
        # Disable Qt6 high-DPI scaling to get 1:1 physical pixel mapping,
        # matching the original Tkinter app's coordinate system.
        os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"

        # Windows 任务栏图标分组: 不把 python.exe 当作图标来源
        if sys.platform == 'win32':
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                    'TEGGTouch.Egg.Touch.1')
            except Exception:
                pass

        app = QApplication(sys.argv)
        app.setApplicationName("TEGG Touch")
        from core.constants import APP_VERSION
        app.setApplicationVersion(APP_VERSION)

        # 应用级图标 (任务栏 / Alt+Tab / 标题栏)
        _icon_path = os.path.join(_APP_DIR, "assets", "icon.ico")
        if os.path.exists(_icon_path):
            app.setWindowIcon(QIcon(_icon_path))

        # 全局给所有 QDialog 装外发光阴影 (自动识别 *_container 命名)
        from core.shadow_helper import install_global_dialog_shadow
        install_global_dialog_shadow(app)

        # 补充包: 完成上次标记的卸载, 清掉中断安装留下的临时目录 (必须在加载任何补充包之前)
        try:
            from core import addons
            addons.cleanup_pending()
        except Exception:
            logging.getLogger(__name__).exception("清理补充包残留失败")

        # 卡死记录: 主线程 10 秒没回到事件循环 → 所有线程的调用栈写进 logs/hang.log (见 core/hang_watch.py)
        try:
            from core import hang_watch
            hang_watch.start(os.path.join(_APP_DIR, 'logs'))
            app.aboutToQuit.connect(hang_watch.stop)
        except Exception:
            logging.getLogger(__name__).exception("卡死记录启动失败")

        window = OverlayWindow()
        window.show()

        # 本机通道: 让 `--mcp` 进程把 agent 的修改交给正在运行的蛋挞 (立即生效、可截图)
        try:
            from core.mcp_bridge import McpBridge
            window._mcp_bridge = McpBridge(window)
        except Exception:
            logger.exception("MCP 通道启动失败")

        # 新版首启: 检测更新完成标记, 告知用户程序位置 (就地更新不改文件夹名)
        QTimer.singleShot(900, lambda: _show_post_update_notice(window))

        # 启动 3 秒后检查更新（避免阻塞启动流程）
        QTimer.singleShot(3000, lambda: _check_for_updates(window))

        # 匿名使用统计 (默认开启, 设置 → 数据与隐私 可关) + 第一次的说明
        QTimer.singleShot(1500, lambda: _start_telemetry(window))

        code = app.exec()
        if app.property('restart_requested'):
            _restart_process()
        sys.exit(code)
    except Exception as e:
        logger.critical(f"Unhandled exception: {e}", exc_info=True)
        print(t("app.error_msg", error=str(e)))


if __name__ == "__main__":
    main()
