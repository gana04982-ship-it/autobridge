"""
AutoBridgeLabs Standalone Offline Desktop Installer & CLI Launcher.
- When opened from Downloads (or outside %LocalAppData%\AutoBridgeLabs), installs itself
  cleanly into %LocalAppData%\AutoBridgeLabs\AutoBridgeLabs.exe with Start Menu & Desktop
  shortcuts (zero UAC admin prompt) and launches the installed home instance.
- With no CLI arguments (or `serve` / `--ui`), starts the loopback offline server on
  127.0.0.1 and opens the License Activation Gate (/locked.html) or Studio (/inspector.html).
- With CLI flags (`activate`, `audit`, `repair`, `watch`, `forensic-audit`, `license`, `diag`),
  delegates directly to the strict offline CLI.
"""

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
from autobridge.server import bind_server


def _create_windows_shortcut(shortcut_path: str, target_exe: str, work_dir: str) -> None:
    script = (
        '$s=(New-Object -COM WScript.Shell).CreateShortcut("'
        + shortcut_path.replace('"', '`"')
        + '");$s.TargetPath="'
        + target_exe.replace('"', '`"')
        + '";$s.WorkingDirectory="'
        + work_dir.replace('"', '`"')
        + '";$s.Description="AutoBridge Labs Offline Pre-Flight EDI Firewall";$s.Save()'
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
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

        desktop_dir = os.path.join(os.path.expanduser("~"), "Desktop")
        if os.path.isdir(desktop_dir):
            _create_windows_shortcut(
                os.path.join(desktop_dir, "AutoBridge Labs.lnk"),
                installed_exe,
                app_dir,
            )

        appdata = os.environ.get("APPDATA")
        if appdata:
            programs_dir = os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs")
            if os.path.isdir(programs_dir):
                _create_windows_shortcut(
                    os.path.join(programs_dir, "AutoBridge Labs.lnk"),
                    installed_exe,
                    app_dir,
                )

        os.chdir(app_dir)
        subprocess.Popen([installed_exe, *sys.argv[1:]], cwd=app_dir)
        return True
    except Exception:
        return False


def launch_offline_studio(port: int = 8085) -> None:
    """Start the local loopback server and open the Gatekeeper or Studio in browser."""
    server = bind_server(port=port, host="127.0.0.1")
    actual_port = server.server_address[1]
    entry_url = f"http://127.0.0.1:{actual_port}/"

    print("=" * 68)
    print("  AUTOBRIDGE LABS — OFFLINE PRE-FLIGHT ENGINE (100% LOOPBACK)")
    print("=" * 68)
    print(f"  Local Studio URL : {entry_url}")
    print(f"  Install Home     : {default_app_dir()}")
    print("  Billing UI       : Stripped (online billing only)")
    print("  Close this window or press Ctrl+C to stop AutoBridge Labs.")
    print("=" * 68)

    threading.Timer(0.4, lambda: webbrowser.open(entry_url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down AutoBridge Labs.")
        server.shutdown()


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
