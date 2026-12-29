"""可重复打包。第三方包仅用于打包，不用于源码运行；安装在项目 .build-venv。"""
from pathlib import Path
import os
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent


def build(python):
    build_dir = ROOT / "build"
    build_dir.mkdir(exist_ok=True)
    subprocess.run([
        str(python), "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed",
        "--name", "WiFiGuard", "--distpath", str(ROOT / "dist"),
        "--add-data", str(ROOT / "LICENSE") + os.pathsep + ".",
        "--icon", str(ROOT / "assets" / "wifiguard.ico"),
        "--add-data", str(ROOT / "assets") + os.pathsep + "assets",
        "--add-data", str(ROOT / "glass") + os.pathsep + "glass",
        "--add-binary", str(ROOT / "vendor" / "WebView2Loader.dll") + os.pathsep + "vendor",
        "--add-data", str(ROOT / "vendor" / "LICENSE.txt") + os.pathsep + "vendor",
        "--add-data", str(ROOT / "vendor" / "NOTICE.txt") + os.pathsep + "vendor",
        "--workpath", str(build_dir / "work"), "--specpath", str(build_dir),
        "--paths", str(ROOT), str(ROOT / "main.py"),
    ], cwd=ROOT, check=True)
    print("已生成：", ROOT / "dist" / "WiFiGuard.exe")


if __name__ == "__main__":
    environment = ROOT / ".build-venv"
    python = environment / "Scripts" / "python.exe"
    if not python.exists():
        venv.create(environment, with_pip=True)
    subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                    "--index-url", "https://pypi.org/simple", "-r", str(ROOT / "requirements-build.txt")], check=True)
    build(python)
