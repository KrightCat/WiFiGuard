"""WiFiGuard 入口：运行源码无需额外依赖。"""
import argparse
import ctypes as C
import sys
import threading
import traceback
from pathlib import Path

from app_runtime import ROOT, elevate
from engine import Engine, load_config
from winwifi import is_admin
from startup import read_preferences, silent_at_logon
from single_instance import GuiInstance, activation_token


def main():
    parser = argparse.ArgumentParser(description="WiFiGuard 5.18 稳定/快速/指定比较")
    parser.add_argument("--elevate", action="store_true")
    parser.add_argument("--autostart", action="store_true", help="由当前用户登录计划任务启动")
    parser.add_argument('--wait-for-instance', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--ui-self-test", action="store_true", help="隐藏窗口的组件测试，不截图、不操作屏幕")
    parser.add_argument('--classic',action='store_true',help='以经典界面启动')
    parser.add_argument('--glass-self-test',action='store_true',help='隐藏窗口测试玻璃界面，不运行监控')
    parser.add_argument('--tray-self-test',action='store_true',help='使用模拟任务在隐藏窗口测试托盘面板')
    args = parser.parse_args()
    if args.tray_self_test:
        from tray_selftest import run
        return run(args.report)
    if args.glass_self_test:
        from glass_selftest import run
        return run(args.report)
    if args.check:
        if sys.stdout:
            sys.stdout.reconfigure(encoding="utf-8")
        lines = []
        def emit(key, value):
            if key in ("log", "status"):
                lines.append(str(value))
                if sys.stdout:
                    print(value, flush=True)
        result = Engine(ROOT, load_config(ROOT / "config.json"), threading.Event(), emit).run("check")
        if args.report:
            args.report.write_text("\n".join(lines), encoding="utf-8")
        return 0 if result else 1
    if args.ui_self_test:
        from ui_selftest import run
        run(args.report)
        return 0
    # Only a new manual launch should wake a hidden instance.
    previous_request = activation_token(ROOT)
    preferences = read_preferences(ROOT)
    silent = args.autostart and silent_at_logon(preferences)
    instance = GuiInstance(ROOT)
    try:
        if not instance.acquire(10 if args.wait_for_instance else 0):
            if not silent:
                instance.request_show()
            return 0
        if (args.elevate or preferences.get('auto_monitor') is True) and not is_admin():
            instance.close()
            try:
                elevate(['--autostart'] if args.autostart else [])
                return 0
            except RuntimeError as exc:
                C.windll.user32.MessageBoxW(None, str(exc)+'\n软件将打开，但不会自动开始监控。', 'WiFiGuard', 0x30)
                if not instance.acquire():
                    if not silent:
                        instance.request_show()
                    return 0
        if args.classic:
            from gui import App
        else:
            from glass_app import Desktop as App
        App(silent=silent, activation_request=previous_request).run()
        return 0
    finally:
        instance.close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        message = traceback.format_exc()
        if sys.stderr:
            print(message, file=sys.stderr)
        (ROOT / "startup-error.log").write_text(message, encoding="utf-8")
        if not any(flag in sys.argv for flag in ("--check", "--ui-self-test", "--glass-self-test","--tray-self-test")):
            C.windll.user32.MessageBoxW(None, "启动失败，详情见 startup-error.log：\n"+message[-1200:], "WiFiGuard", 0x10)
        raise SystemExit(1)
