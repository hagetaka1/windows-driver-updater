# windows-driver-updater

A Python script that automates Windows driver updates through three channels: Windows Update, pnputil, and winget.

## Requirements

- Windows 10/11
- Python 3.9+
- Administrator privileges

## Usage

Right-click `driver_update.py` → **Run as administrator**, or from an elevated terminal:

```
python driver_update.py
```

The script will prompt for UAC elevation automatically if run without it.

## What it does

| Step | Tool | Action |
|------|------|--------|
| 1 | Windows Update (COM) | Searches, downloads, and installs pending driver updates |
| 2 | pnputil | Triggers a device scan for better drivers; lists installed 3rd-party drivers |
| 3 | winget | Flags driver-related packages with available upgrades; optionally runs `winget upgrade --all` |

A timestamped log is written to `driver_update.log` in the same directory.

## Notes

- GPU drivers (NVIDIA, AMD, Intel Arc) are best updated through their vendor software:
  - [NVIDIA GeForce Experience](https://www.nvidia.com/en-us/geforce/geforce-experience/)
  - [AMD Adrenalin](https://www.amd.com/en/support)
  - [Intel Driver & Support Assistant](https://www.intel.com/content/www/us/en/support/detect.html)
- The Windows Update step can take several minutes depending on the number of updates found.
