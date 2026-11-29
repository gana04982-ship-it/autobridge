"""
AutoBridgeLabs Standalone Offline Desktop Installer, Native App Window & CLI Launcher.
- Built as a pure Windows GUI application (--windowed / --noconsole) so opening the app
  NEVER launches a terminal window or Windows Terminal tab.
- Self-installs cleanly into %LocalAppData%\AutoBridgeLabs\AutoBridgeLabs.exe with Desktop
  ("Home screen", including OneDrive-redirected Desktop) & Start Menu shortcuts using the
  custom AutoBridge icon (zero UAC prompt).
- Enforces single-instance GUI execution: clicking the icon again brings the existing
  AutoBridge Labs window to the front instead of opening duplicate windows or tabs.
- Opens as a true standalone WebView2 desktop application window (with Edge/Chrome --app
  chromeless fallback) with zero browser tabs or URL address bar.
"""

import ctypes
import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from typing import List

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from autobridge import cli
from autobridge.core.licensing import default_app_dir
from autobridge.server import RESOURCE_ROOT, bind_server

APP_WINDOW_TITLE = "AutoBridge Labs — Offline Pre-Flight EDI Firewall"
_MUTEX_HANDLE = None


def _attach_parent_console_if_cli() -> None:
    """When packaged with --windowed, attach to parent terminal if invoked with CLI flags."""
    if sys.platform != "win32":
        return
    try:
        if sys.stdout is None or sys.stderr is None:
            ctypes.windll.kernel32.AttachConsole(-1)  # ATTACH_PARENT_PROCESS
            if sys.stdout is None:
                sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
            if sys.stderr is None:
                sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
    except Exception:
        pass


def _real_desktop_dirs() -> List[str]:
    """Resolves the user's active Windows Desktop folder (including OneDrive Desktop) cleanly."""
    dirs: List[str] = []
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                raw_val, _ = winreg.QueryValueEx(key, "Desktop")
                expanded = os.path.abspath(os.path.expandvars(str(raw_val)))
                if os.path.isdir(expanded):
                    dirs.append(expanded)
        except Exception:
            pass
    fallback = os.path.abspath(os.path.join(os.path.expanduser("~"), "Desktop"))
    if os.path.isdir(fallback) and os.path.normcase(fallback) not in {os.path.normcase(d) for d in dirs}:
        dirs.append(fallback)
    return dirs


def _acquire_single_instance_or_focus() -> bool:
    """
    Ensures only one AutoBridge Labs desktop window runs at a time on Windows.
    If another instance is already open, brings its window to front and returns False.
    """
    global _MUTEX_HANDLE
    if sys.platform != "win32":
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        handle = kernel32.CreateMutexW(None, False, "Local\\AutoBridgeLabsDesktopGUI")
        last_err = kernel32.GetLastError()
        if handle and last_err == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            hwnd = user32.FindWindowW(None, APP_WINDOW_TITLE)
            if hwnd:
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
            return False
        _MUTEX_HANDLE = handle
    except Exception:
        pass
    return True


def _create_windows_shortcut(
    shortcut_path: str,
    target_exe: str,
    work_dir: str,
    icon_path: str = "",
    arguments: str = "--ui",
) -> None:
    icon_loc = icon_path or f"{target_exe},0"
    script = (
        '$s=(New-Object -COM WScript.Shell).CreateShortcut("'
        + shortcut_path.replace('"', '`"')
        + '");$s.TargetPath="'
        + target_exe.replace('"', '`"')
        + '";$s.Arguments="'
        + arguments.replace('"', '`"')
        + '";$s.WorkingDirectory="'
        + work_dir.replace('"', '`"')
        + '";$s.IconLocation="'
        + icon_loc.replace('"', '`"')
        + '";$s.Description="AutoBridge Labs Offline Pre-Flight EDI Firewall";$s.Save()'
    )
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation_flags,
    )


def _install_and_relaunch_if_needed() -> bool:
    """
    If running as a frozen Windows .EXE outside %LocalAppData%\AutoBridgeLabs, install into
    the stable home folder, create Desktop & Start Menu shortcuts, and launch that copy.
    Returns True if relaunched (caller should exit immediately).
    """
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    if os.environ.get("AUTOBRIDGE_SKIP_INSTALL") == "1":
        return False

    app_dir = os.path.abspath(default_app_dir())
    installed_exe = os.path.abspath(os.path.join(app_dir, "AutoBridgeLabs.exe"))
    current_exe = os.path.abspath(sys.executable)

    if os.path.normcase(current_exe) == os.path.normcase(installed_exe):
        return False

    try:
        os.makedirs(app_dir, exist_ok=True)
        tmp_exe = installed_exe + ".tmp"
        shutil.copy2(current_exe, tmp_exe)
        os.replace(tmp_exe, installed_exe)

        ico_src = os.path.join(RESOURCE_ROOT, "ui", "autobridge.ico")
        ico_dst = os.path.join(app_dir, "autobridge.ico")
        if os.path.isfile(ico_src):
            shutil.copy2(ico_src, ico_dst)
        shortcut_icon = ico_dst if os.path.isfile(ico_dst) else f"{installed_exe},0"

        for desktop_dir in _real_desktop_dirs():
            _create_windows_shortcut(
                os.path.join(desktop_dir, "AutoBridge Labs.lnk"),
                installed_exe,
                app_dir,
                icon_path=shortcut_icon,
            )

        appdata = os.environ.get("APPDATA")
        if appdata:
            programs_dir = os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs")
            if os.path.isdir(programs_dir):
                _create_windows_shortcut(
                    os.path.join(programs_dir, "AutoBridge Labs.lnk"),
                    installed_exe,
                    app_dir,
                    icon_path=shortcut_icon,
                )

        os.chdir(app_dir)
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(
            [installed_exe, "--ui"],
            cwd=app_dir,
            creationflags=creation_flags,
        )
        return True
    except Exception:
        return False


def _launch_app_mode_browser(entry_url: str) -> bool:
    """Fallback standalone chromeless desktop window via installed Edge/Chrome --app mode."""
    if sys.platform != "win32":
        return False
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    profile_dir = os.path.join(default_app_dir(), "app_window_profile")
    os.makedirs(profile_dir, exist_ok=True)
    for exe in candidates:
        if os.path.isfile(exe):
            proc = subprocess.Popen(
                [
                    exe,
                    f"--app={entry_url}",
                    f"--user-data-dir={profile_dir}",
                    "--window-size=1320,860",
                    "--no-first-run",
                ]
            )
            proc.wait()
            return True
    return False


def launch_offline_studio(port: int = 8085) -> None:
    """Start local loopback engine and open a dedicated standalone desktop application window."""
    if not _acquire_single_instance_or_focus():
        return

    server = bind_server(port=port, host="127.0.0.1")
    actual_port = server.server_address[1]
    entry_url = f"http://127.0.0.1:{actual_port}/"

    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    icon_path = os.path.join(RESOURCE_ROOT, "ui", "autobridge.ico")
    if not os.path.isfile(icon_path):
        icon_path = None

    try:
        try:
            import webview

            webview.settings["ALLOW_DOWNLOADS"] = True
            webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
            webview.create_window(
                APP_WINDOW_TITLE,
                entry_url,
                width=1320,
                height=860,
                min_size=(960, 640),
                background_color="#050505",
            )
            webview.start(icon=icon_path)
            return
        except Exception as exc:
            try:
                log_dir = os.path.join(default_app_dir(), "logs")
                os.makedirs(log_dir, exist_ok=True)
                with open(os.path.join(log_dir, "desktop.log"), "a", encoding="utf-8") as fh:
                    fh.write(f"WebView fallback triggered: {exc!r}\n")
            except Exception:
                pass

        if _launch_app_mode_browser(entry_url):
            return

        threading.Timer(0.4, lambda: webbrowser.open(entry_url)).start()
        server_thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


def main() -> None:
    if hasattr(sys.stdout, "reconfigure") and sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure") and sys.stderr is not None:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    args = sys.argv[1:]
    if not args:
        if _install_and_relaunch_if_needed():
            return
        launch_offline_studio()
        return

    if args[0] in ("serve", "--ui"):
        port = 8085
        if len(args) >= 2 and args[1].isdigit():
            port = int(args[1])
        launch_offline_studio(port=port)
        return

    _attach_parent_console_if_cli()
    cli.main()


if __name__ == "__main__":
    main()
