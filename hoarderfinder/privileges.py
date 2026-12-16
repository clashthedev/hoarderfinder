"""Detect and request administrator/root privileges."""
from __future__ import annotations

import os
import shlex
import subprocess
import sys


def is_admin() -> bool:
    if sys.platform == "win32":
        import ctypes
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0


def relaunch_elevated(args: list[str]) -> bool:
    """Start `python -m hoarderfinder <args>` with elevated rights. True if launch was started.

    The OS shows its own authentication prompt; the current process should exit afterwards.
    """
    cmd = [sys.executable, "-m", "hoarderfinder", *args]
    try:
        if sys.platform == "win32":
            import ctypes
            params = subprocess.list2cmdline(["-m", "hoarderfinder", *args])
            return ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1) > 32
        if sys.platform == "darwin":
            line = " ".join(shlex.quote(c) for c in cmd).replace("\\", "\\\\").replace('"', '\\"')
            subprocess.Popen(["osascript", "-e", f'do shell script "{line}" with administrator privileges'])
            return True
        if shutil_which("pkexec"):
            env = [f"{k}={os.environ[k]}" for k in ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY") if k in os.environ]
            subprocess.Popen(["pkexec", "env", *env, *cmd])
            return True
        if shutil_which("sudo") and sys.stdin.isatty():
            os.execvp("sudo", ["sudo", *cmd])
    except Exception:
        pass
    return False


def shutil_which(name: str):
    import shutil
    return shutil.which(name)
