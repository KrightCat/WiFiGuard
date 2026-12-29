"""源码和打包版本共用同一个多尺寸图标。"""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import sys
from winwifi import bind

ASSET_ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))/'assets'
ICON_PATH = ASSET_ROOT/'wifiguard.ico'


def set_window_icon(root, headless=False):
    if not headless:
        identify = bind(C.WinDLL('shell32.dll'), 'SetCurrentProcessExplicitAppUserModelID', [W.LPCWSTR], C.c_long)
        identify('WiFiGuard.Desktop')
    root.iconbitmap(default=str(ICON_PATH))
    root.iconbitmap(str(ICON_PATH))


def load_tray_icon(user):
    size = bind(user, 'GetSystemMetrics', [C.c_int], C.c_int)(49) or 16
    load = bind(user, 'LoadImageW', [W.HINSTANCE, W.LPCWSTR, W.UINT, C.c_int, C.c_int, W.UINT], W.HANDLE)
    handle = load(None, str(ICON_PATH), 1, size, size, 0x10)
    if not handle:
        raise RuntimeError('无法加载 WiFiGuard 托盘图标：'+str(ICON_PATH))
    return handle
