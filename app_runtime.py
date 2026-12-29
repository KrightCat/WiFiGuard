import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import subprocess
import sys

from winwifi import bind

FROZEN = bool(getattr(sys, "frozen", False))
ROOT = Path(sys.executable if FROZEN else __file__).resolve().parent


def elevate(arguments=()):
    function = bind(C.WinDLL("shell32.dll"), "ShellExecuteW",
                    [W.HWND, W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, C.c_int], C.c_void_p)
    executable = sys.executable if FROZEN else str(Path(sys.executable).with_name("pythonw.exe"))
    if not Path(executable).exists():
        executable = sys.executable
    parameters = list(arguments) if FROZEN else [str(ROOT / "main.py"), *arguments]
    result = function(None, "runas", executable, subprocess.list2cmdline(parameters), str(ROOT), 1)
    if not result or result <= 32:
        raise RuntimeError("管理员启动未完成；扫描和只读检测仍可使用，自动切换需要管理员权限。")
