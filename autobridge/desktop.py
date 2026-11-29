"""
AutoBridgeLabs Standalone Offline Desktop Installer, Native App Window & CLI Launcher.
- When opened from Downloads (or outside %LocalAppData%\AutoBridgeLabs), installs itself
  cleanly into %LocalAppData%\AutoBridgeLabs\AutoBridgeLabs.exe with Start Menu & Desktop
  ("Home screen") app shortcuts using the AutoBridge icon (zero UAC prompt) and launches it.
- Opens as a true standalone desktop application window (via Windows WebView2 / Edge App Mode)
  with no browser tabs or address bar — NOT an extra webpage tab.
- With CLI arguments (`activate`, `audit`, `repair`, `watch`, `forensic-audit`, `license`, `diag`),
  delegates directly to the strict offline CLI.
"""

import ctypes
import os
import shutil
import subprocess
import sys
import threading
import webbrowser

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from autobridge import cli
from autobridge.core.licensing import default_app_dir
from autobridge.server import RESOURCE_ROOT, bind_server


def _hide_own_console_if_gui() -> None:
    """Hides the Windows console box ONLY if AutoBridge owns it exclusively (double-click launch)."""
    if sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return
        pids = (ctypes.c_uint * 4)()
        count = kernel32.GetConsoleProcessList(pids, 4)
        if count <= 1:
            user32.ShowWindow(hwnd, 0)  # SW_HIDE
    except Exception:
        pass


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
        + '";$s.WindowStyle=7'
        + ';$s.Description="AutoBridge Labs Offline Pre-Flight EDI Firewall";$s.Save()'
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

        desktop_dir = os.path.join(os.path.expanduser("~"), "Desktop")
        if os.path.isdir(desktop_dir):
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
    _hide_own_console_if_gui()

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
                "AutoBridge Labs — Offline Pre-Flight EDI Firewall",
                entry_url,
                width=1320,
                height=860,
                min_size=(960, 640),
                background_color="#050505",
            )
            webview.start(icon=icon_path)
            return
        except Exception:
            pass

        if _launch_app_mode_browser(entry_url):
            return

        print(f"AutoBridge Labs running locally at: {entry_url}")
        threading.Timer(0.4, lambda: webbrowser.open(entry_url)).start()
        server_thread.join()
    except KeyboardInterrupt:
        print("\nShutting down AutoBridge Labs.")
    finally:
        server.shutdown()
        server.server_close()


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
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

    cli.main()


if __name__ == "__main__":
    main()
