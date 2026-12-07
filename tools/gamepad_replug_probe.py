"""
TEGG Touch - tools/gamepad_replug_probe.py
Experiment for "game first, then TEGG": can software re-plug a controller in a way
the game cannot veto, so its old handle dies and HidHide blocks the reopen?

Not product code. Background: docs/gamepad-stick-mapping-design.md §11.3 / §11.4.
`pnputil /restart-device` failed because the game vetoes it (rc 3010). A real
unplug is a surprise removal, which nobody can veto. This tool tries two ways to
cause one:
  USB  — IOCTL_USB_HUB_CYCLE_PORT on the hub port the controller is plugged into
         (same as pulling the cable; the Xbox wireless dongle counts as USB);
  BT   — classic Bluetooth only: switch the controller's HID service off and on
         (BluetoothSetServiceState). BLE pads (newer Xbox firmware) have no such way.

Usage (from the repo root):
  python tools/gamepad_replug_probe.py --list          read-only, any user
  python tools/gamepad_replug_probe.py --cycle 1       re-plug controller #1 (administrator)

Everything printed is also written to logs/gamepad_replug_probe-<time>.log.
"""

from __future__ import annotations

import argparse
import ctypes
import datetime
import os
import re
import sys
import time
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import hidhide  # noqa: E402

cm = ctypes.windll.cfgmgr32
k32 = ctypes.windll.kernel32

CR_SUCCESS = 0
CM_LOCATE_DEVNODE_NORMAL = 0
CM_DRP_SERVICE, CM_DRP_ADDRESS = 0x05, 0x1D
DN_HAS_PROBLEM, DN_NEED_RESTART = 0x400, 0x100
GUID_DEVINTERFACE_USB_HUB = '{F18A0E88-C30C-11D0-8815-00A0C906BED8}'
HID_SERVICE_GUID = '{00001124-0000-1000-8000-00805F9B34FB}'
IOCTL_USB_HUB_CYCLE_PORT = 0x220444      # CTL_CODE(FILE_DEVICE_USB, 273, METHOD_BUFFERED, FILE_ANY_ACCESS)
USB_HUB_SERVICES = {'USBHUB3', 'USBHUB', 'USBHUB20'}
GENERIC_WRITE, FILE_SHARE_WRITE, OPEN_EXISTING = 0x40000000, 0x2, 3
INVALID_HANDLE = wintypes.HANDLE(-1).value

_log_file = None


def say(text=''):
    print(text, flush=True)
    if _log_file:
        _log_file.write(text + '\n')
        _log_file.flush()


# ── device tree ──────────────────────────────────────────────────────────

def locate(instance_id: str):
    node = wintypes.DWORD()
    if cm.CM_Locate_DevNodeW(ctypes.byref(node), instance_id, CM_LOCATE_DEVNODE_NORMAL) != CR_SUCCESS:
        return None
    return node.value


def device_id(node) -> str:
    buf = ctypes.create_unicode_buffer(512)
    return buf.value if cm.CM_Get_Device_IDW(node, buf, 512, 0) == CR_SUCCESS else ''


def parent(node):
    out = wintypes.DWORD()
    return out.value if cm.CM_Get_Parent(ctypes.byref(out), node, 0) == CR_SUCCESS else None


def reg_prop(node, which, as_int=False):
    buf = ctypes.create_string_buffer(1024)
    size = wintypes.ULONG(1024)
    if cm.CM_Get_DevNode_Registry_PropertyW(node, which, None, buf, ctypes.byref(size), 0) != CR_SUCCESS:
        return None
    if as_int:
        return int.from_bytes(buf.raw[:4], 'little')
    return buf.raw[:size.value].decode('utf-16-le', 'replace').rstrip('\x00')


def status(instance_id: str) -> str:
    """'absent' | 'ok' | 'problem N' | 'NEEDS REBOOT' — read after every step."""
    node = locate(instance_id)
    if node is None:
        return 'absent'
    flags, problem = wintypes.ULONG(), wintypes.ULONG()
    if cm.CM_Get_DevNode_Status(ctypes.byref(flags), ctypes.byref(problem), node, 0) != CR_SUCCESS:
        return 'unknown'
    if flags.value & DN_NEED_RESTART:
        return 'NEEDS REBOOT'
    if flags.value & DN_HAS_PROBLEM:
        return f'problem {problem.value}'
    return 'ok'


def chain(instance_id: str) -> list[tuple[str, str, int | None]]:
    """[(instance id, service, address)] from the HID node up to the root."""
    out, node = [], locate(instance_id)
    while node is not None and len(out) < 12:
        out.append((device_id(node), reg_prop(node, CM_DRP_SERVICE) or '', reg_prop(node, CM_DRP_ADDRESS, True)))
        node = parent(node)
    return out


def classify(device: dict) -> dict:
    """How a controller is connected and what a re-plug would act on."""
    path = device['deviceInstancePath']
    nodes = chain(path)
    info = {'path': path, 'name': device.get('product') or device.get('description') or '',
            'kind': 'unknown', 'chain': nodes}
    for i, (node_id, _service, address) in enumerate(nodes):
        upper = node_id.upper()
        if upper.startswith('BTHLE'):
            info.update(kind='ble')
            return info
        if upper.startswith('BTHENUM\\'):
            match = re.search(r'([0-9A-F]{12})(?:_C[0-9A-F]+)?$', upper.split('\\')[-1])
            if match:
                info.update(kind='bt', bt_address=match.group(1))
                return info
        if i + 1 < len(nodes) and nodes[i + 1][1].upper() in USB_HUB_SERVICES and upper.startswith('USB\\'):
            info.update(kind='usb', usb_device=node_id, hub=nodes[i + 1][0], port=address)
            return info
    return info


# ── USB: power-cycle the hub port ────────────────────────────────────────

class GUID(ctypes.Structure):
    _fields_ = [('Data1', wintypes.DWORD), ('Data2', wintypes.WORD), ('Data3', wintypes.WORD),
                ('Data4', ctypes.c_ubyte * 8)]


def make_guid(text: str) -> GUID:
    guid = GUID()
    ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(guid))
    return guid


def hub_interface(hub_instance: str) -> str | None:
    guid = make_guid(GUID_DEVINTERFACE_USB_HUB)
    size = wintypes.ULONG()
    if cm.CM_Get_Device_Interface_List_SizeW(ctypes.byref(size), ctypes.byref(guid), hub_instance, 0) != CR_SUCCESS:
        return None
    buf = ctypes.create_unicode_buffer(max(size.value, 1))
    if cm.CM_Get_Device_Interface_ListW(ctypes.byref(guid), hub_instance, buf, size.value, 0) != CR_SUCCESS:
        return None
    return buf.value or None


class CyclePortParams(ctypes.Structure):
    _fields_ = [('ConnectionIndex', wintypes.ULONG), ('StatusReturned', wintypes.ULONG)]


def cycle_usb_port(info: dict) -> bool:
    path = hub_interface(info['hub'])
    if not path:
        say(f"  找不到集线器接口: {info['hub']}")
        return False
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    handle = k32.CreateFileW(path, GENERIC_WRITE, FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None)
    if handle in (None, INVALID_HANDLE):
        say(f"  打开集线器失败, 错误码 {ctypes.GetLastError()} (5 = 需要管理员)")
        return False
    try:
        params = CyclePortParams(info['port'], 0)
        returned = wintypes.DWORD()
        ok = k32.DeviceIoControl(handle, IOCTL_USB_HUB_CYCLE_PORT, ctypes.byref(params), ctypes.sizeof(params),
                                 ctypes.byref(params), ctypes.sizeof(params), ctypes.byref(returned), None)
        if not ok:
            say(f"  端口重置失败, 错误码 {ctypes.GetLastError()} (1 / 50 = 这个集线器不支持)")
            return False
        say(f"  已请求重置集线器端口 {info['port']} (StatusReturned={params.StatusReturned})")
        return True
    finally:
        k32.CloseHandle(handle)


# ── classic Bluetooth: HID service off / on ──────────────────────────────

class SYSTEMTIME(ctypes.Structure):
    _fields_ = [(n, wintypes.WORD) for n in
                ('wYear', 'wMonth', 'wDayOfWeek', 'wDay', 'wHour', 'wMinute', 'wSecond', 'wMilliseconds')]


class BLUETOOTH_DEVICE_INFO(ctypes.Structure):
    _fields_ = [('dwSize', wintypes.DWORD), ('Address', ctypes.c_ulonglong), ('ulClassofDevice', wintypes.ULONG),
                ('fConnected', wintypes.BOOL), ('fRemembered', wintypes.BOOL), ('fAuthenticated', wintypes.BOOL),
                ('stLastSeen', SYSTEMTIME), ('stLastUsed', SYSTEMTIME), ('szName', wintypes.WCHAR * 248)]


class BLUETOOTH_FIND_RADIO_PARAMS(ctypes.Structure):
    _fields_ = [('dwSize', wintypes.DWORD)]


def toggle_bt_hid(info: dict) -> bool:
    bt = ctypes.windll.bthprops
    bt.BluetoothFindFirstRadio.restype = wintypes.HANDLE
    params = BLUETOOTH_FIND_RADIO_PARAMS(ctypes.sizeof(BLUETOOTH_FIND_RADIO_PARAMS))
    radio = wintypes.HANDLE()
    finder = bt.BluetoothFindFirstRadio(ctypes.byref(params), ctypes.byref(radio))
    if not finder:
        say(f"  找不到蓝牙适配器, 错误码 {ctypes.GetLastError()}")
        return False
    bt.BluetoothFindRadioClose.argtypes = [wintypes.HANDLE]
    bt.BluetoothFindRadioClose(finder)
    try:
        device = BLUETOOTH_DEVICE_INFO()
        device.dwSize = ctypes.sizeof(BLUETOOTH_DEVICE_INFO)
        device.Address = int(info['bt_address'], 16)
        rc = bt.BluetoothGetDeviceInfo(radio, ctypes.byref(device))
        if rc != 0:
            say(f"  读取蓝牙设备信息失败, 错误码 {rc}")
            return False
        say(f"  蓝牙设备: {device.szName}  已连接={bool(device.fConnected)}")
        guid = make_guid(HID_SERVICE_GUID)
        rc = bt.BluetoothSetServiceState(radio, ctypes.byref(device), ctypes.byref(guid), 0)   # disable
        say(f"  关闭输入设备服务: 返回 {rc} (0 = 成功, 5 = 需要管理员)")
        try:
            time.sleep(1.5)
            say(f"  关闭后设备状态: {status(info['path'])}")
        finally:
            for attempt in range(3):          # 一定要重新打开, 否则手柄会一直不可用
                rc_on = bt.BluetoothSetServiceState(radio, ctypes.byref(device), ctypes.byref(guid), 1)
                say(f"  重新打开输入设备服务: 返回 {rc_on}")
                if rc_on == 0:
                    break
                time.sleep(1.0)
            else:
                say("  !!! 没能重新打开。请到 设置 → 蓝牙和设备 里删除这个手柄再重新配对。")
        return rc == 0
    finally:
        k32.CloseHandle(radio)


# ── commands ─────────────────────────────────────────────────────────────

def controllers() -> list[dict]:
    if hidhide.status() != 'ok':
        say('HidHide 未就绪, 无法列出手柄')
        return []
    return [classify(d) for d in hidhide.gaming_devices()]


def describe(index: int, info: dict):
    kinds = {'usb': 'USB 有线 / 接收器', 'bt': '经典蓝牙', 'ble': 'BLE 蓝牙 (无法软件重插)', 'unknown': '未知'}
    say(f"[{index}] {info['name']}  —  {kinds[info['kind']]}")
    say(f"    HID 节点: {info['path']}   状态: {status(info['path'])}")
    if info['kind'] == 'usb':
        say(f"    USB 设备: {info['usb_device']}")
        say(f"    集线器: {info['hub']}  端口: {info['port']}")
    elif info['kind'] == 'bt':
        say(f"    蓝牙地址: {info['bt_address']}")
    for node_id, service, address in info['chain']:
        say(f"      ↑ {node_id}  [{service or '-'}]  address={address}")


def cmd_list():
    pads = controllers()
    if not pads:
        say('没有找到实体手柄 (虚拟手柄已排除)。请先连接手柄。')
    for i, info in enumerate(pads, 1):
        describe(i, info)
        say()
    say(f"管理员权限: {_elevated()}")


def _elevated() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def wait_for_return(path: str, timeout: float = 15.0):
    start = time.monotonic()
    gone = False
    while time.monotonic() - start < timeout:
        state = status(path)
        if state == 'absent':
            gone = True
        elif gone or state != 'ok':
            break
        time.sleep(0.1)
    took = time.monotonic() - start
    say(f"  设备是否消失过: {'是' if gone else '否 (没观察到, 可能太快或没生效)'}")
    say(f"  {took:.1f} 秒后状态: {status(path)}")


def cmd_cycle(index: int):
    pads = controllers()
    if not 1 <= index <= len(pads):
        say(f'没有编号 {index} 的手柄, 先用 --list 查看')
        return 2
    info = pads[index - 1]
    describe(index, info)
    if not _elevated():
        say('需要管理员权限: 请用「以管理员身份运行」的终端执行。')
        return 3
    say(f"\n开始重插 ({datetime.datetime.now():%H:%M:%S})  当前状态: {status(info['path'])}")
    if info['kind'] == 'usb':
        ok = cycle_usb_port(info)
    elif info['kind'] == 'bt':
        ok = toggle_bt_hid(info)
    else:
        say('这种连接方式没有软件重插的办法 (BLE / 未知)。')
        return 4
    if ok:
        wait_for_return(info['path'])
    say('\n请观察并记录: 1) 手柄是否自动连回  2) 蛋挞映射是否照常  3) 游戏视角是否不再跟着摇杆动')
    say(f"日志: {_log_file.name if _log_file else '-'}")
    return 0 if ok else 1


def main():
    global _log_file
    parser = argparse.ArgumentParser(description='Gamepad re-plug experiment (see module docstring)')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--list', action='store_true', help='show controllers and how they are connected')
    group.add_argument('--cycle', type=int, metavar='N', help='re-plug controller N from --list (administrator)')
    args = parser.parse_args()
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')   # Git Bash 管道默认 GBK
    except (AttributeError, ValueError):
        pass
    logs = os.path.join(ROOT, 'logs')
    os.makedirs(logs, exist_ok=True)
    _log_file = open(os.path.join(logs, f'gamepad_replug_probe-{datetime.datetime.now():%Y%m%d-%H%M%S}.log'),
                     'w', encoding='utf-8')
    try:
        if args.list:
            cmd_list()
            return 0
        return cmd_cycle(args.cycle)
    finally:
        _log_file.close()


if __name__ == '__main__':
    sys.exit(main())
