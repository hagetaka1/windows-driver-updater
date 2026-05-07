"""
Windows Driver Update Script
Requires Python 3.9+ and Administrator privileges.
"""

import ctypes
import logging
import os
import subprocess
import sys
import tempfile

# ── Logging ──────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("driver_update.log", encoding="utf-8"),
    ],
)
log = logging.getLogger(__name__)


# ── Helpers ───────────────────────────────────────────────────────────────────

def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def elevate_if_needed() -> None:
    if not is_admin():
        log.warning("Not running as Administrator — attempting to re-launch elevated.")
        params = " ".join(f'"{a}"' for a in sys.argv)
        ret = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, params, None, 1
        )
        if ret <= 32:
            log.error("Elevation failed (ShellExecute returned %d). Run as Administrator manually.", ret)
        sys.exit(0)


def run_ps(script: str, timeout: int = 300) -> tuple[str, str, int]:
    """Write script to a temp .ps1 file and execute it, avoiding inline quoting issues."""
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".ps1", delete=False, encoding="utf-8"
    ) as f:
        f.write(script)
        ps_path = f.name

    try:
        result = subprocess.run(
            ["powershell", "-ExecutionPolicy", "Bypass", "-NonInteractive", "-File", ps_path],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return result.stdout.strip(), result.stderr.strip(), result.returncode
    except subprocess.TimeoutExpired:
        log.error("PowerShell script timed out after %ds.", timeout)
        return "", "Timed out", 1
    finally:
        os.unlink(ps_path)


def run_cmd(
    cmd: list[str],
    timeout: int = 60,
    live: bool = False,
) -> tuple[str, str, int]:
    """
    Run a subprocess command.
    live=True streams output directly to the terminal (no capture).
    """
    try:
        if live:
            result = subprocess.run(cmd, timeout=timeout)
            return "", "", result.returncode
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return result.stdout.strip(), result.stderr.strip(), result.returncode
    except subprocess.TimeoutExpired:
        log.error("Command timed out (%ds): %s", timeout, " ".join(cmd))
        return "", "Timed out", 1
    except FileNotFoundError:
        return "", f"Command not found: {cmd[0]}", 127


# ── Update methods ────────────────────────────────────────────────────────────

def update_via_windows_update() -> bool:
    log.info("=== [1/3] Windows Update — driver scan ===")

    script = r"""
$ErrorActionPreference = 'Stop'
try {
    $Session  = New-Object -ComObject Microsoft.Update.Session
    $Searcher = $Session.CreateUpdateSearcher()
    $Results  = $Searcher.Search("Type='Driver' AND IsInstalled=0")
    $Updates  = $Results.Updates

    if ($Updates.Count -eq 0) {
        Write-Output "STATUS:NO_UPDATES"
        exit 0
    }

    Write-Output "STATUS:FOUND:$($Updates.Count)"
    foreach ($u in $Updates) {
        Write-Output "DRIVER:$($u.Title)"
    }

    $Downloader         = $Session.CreateUpdateDownloader()
    $Downloader.Updates = $Updates
    Write-Output "Downloading..."
    $dl = $Downloader.Download()
    Write-Output "Download result code: $($dl.ResultCode)"

    $Installer         = $Session.CreateUpdateInstaller()
    $Installer.Updates = $Updates
    Write-Output "Installing..."
    $inst = $Installer.Install()
    Write-Output "Install result code: $($inst.ResultCode)"

    # 2 = Succeeded, 3 = SucceededWithErrors
    if ($inst.ResultCode -in @(2, 3)) {
        Write-Output "STATUS:SUCCESS"
    } else {
        Write-Output "STATUS:FAILED"
    }
} catch {
    Write-Error "Exception: $_"
    exit 1
}
"""
    stdout, stderr, code = run_ps(script, timeout=600)

    if stderr:
        log.error("PowerShell stderr:\n%s", stderr)
    if code != 0:
        log.error("Windows Update script failed (exit %d).", code)
        return False

    for line in stdout.splitlines():
        if line.startswith("STATUS:NO_UPDATES"):
            log.info("No driver updates found via Windows Update.")
        elif line.startswith("STATUS:FOUND:"):
            log.info("Found %s driver update(s).", line.split(":")[-1])
        elif line.startswith("DRIVER:"):
            log.info("  -> %s", line[7:])
        elif line.startswith("STATUS:SUCCESS"):
            log.info("Drivers installed successfully.")
        elif line.startswith("STATUS:FAILED"):
            log.warning("Install finished with a non-success result code.")
        else:
            log.debug(line)

    return True


def update_via_pnputil() -> bool:
    log.info("=== [2/3] pnputil — device scan ===")

    # Trigger Windows to look for better drivers for all connected devices
    stdout, stderr, code = run_cmd(["pnputil", "/scan-devices"], timeout=90)
    if code == 0:
        log.info("pnputil device scan complete.")
    else:
        log.warning("pnputil /scan-devices returned code %d: %s", code, stderr or "(no stderr)")

    # Enumerate installed 3rd-party drivers for reference
    stdout, stderr, code = run_cmd(["pnputil", "/enum-drivers"], timeout=30)
    if code != 0:
        log.error("pnputil /enum-drivers failed (code %d): %s", code, stderr)
        return False

    installed = sum(
        1 for line in stdout.splitlines()
        if line.strip().lower().startswith("published name")
    )
    log.info("Installed 3rd-party drivers: %d", installed)
    log.debug("Full pnputil output:\n%s", stdout)
    return True


def update_via_winget() -> bool:
    log.info("=== [3/3] winget — driver-related packages ===")

    DRIVER_KEYWORDS = {
        "driver", "nvidia", "amd", "intel", "realtek",
        "broadcom", "qualcomm", "mediatek", "marvell",
    }

    stdout, stderr, code = run_cmd(
        ["winget", "upgrade", "--include-unknown", "--disable-interactivity"],
        timeout=90,
    )

    if code == 127:
        log.warning("winget not found — skipping.")
        return True

    if code not in (0,) and not stdout:
        log.error("winget check failed (code %d): %s", code, stderr or "(no output)")
        return False

    flagged = [
        line for line in stdout.splitlines()
        if any(kw in line.lower() for kw in DRIVER_KEYWORDS)
    ]

    if not flagged:
        log.info("No driver-related packages flagged by winget.")
        return True

    log.info("Driver-related packages available:")
    for line in flagged:
        log.info("  %s", line)

    answer = input("\nRun 'winget upgrade --all'? (y/N): ").strip().lower()
    if answer == "y":
        log.info("Running winget upgrade --all (output streamed below)...")
        _, _, code = run_cmd(
            ["winget", "upgrade", "--all", "--include-unknown", "--disable-interactivity"],
            timeout=900,
            live=True,
        )
        if code == 0:
            log.info("winget upgrade completed successfully.")
        else:
            log.warning("winget upgrade finished with code %d.", code)
    else:
        log.info("Skipped winget upgrade.")

    return True


# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> None:
    print("=== Windows Driver Update Script ===\n")
    elevate_if_needed()

    steps: list[tuple[str, bool]] = [
        ("Windows Update", update_via_windows_update()),
        ("pnputil",        update_via_pnputil()),
        ("winget",         update_via_winget()),
    ]

    print("\n=== Summary ===")
    for name, ok in steps:
        print(f"  {name:<20} {'OK' if ok else 'FAILED'}")

    print("\nFor GPU drivers, also check:")
    print("  - NVIDIA GeForce Experience / nvidia.com")
    print("  - AMD Adrenalin Software / amd.com")
    print("  - Intel Driver & Support Assistant (DSA)")
    print("\nFull log saved to: driver_update.log")


if __name__ == "__main__":
    main()
