"""Read-only host and session checks. Never signs, installs, or starts WDA."""

import json
import os
import platform
import shutil
import subprocess


def command(args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=15)
        return result.returncode == 0, (result.stdout or result.stderr).strip()[:500]
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)


def inspect():
    checks = []

    def add(name, ready, detail):
        checks.append(dict(name=name, ready=ready, detail=detail))

    add("macOS", platform.system() == "Darwin", platform.system())
    ok, detail = command(["xcodebuild", "-version"])
    add("Full Xcode", ok and "Xcode" in detail, detail)
    add(
        "Appium executable",
        bool(shutil.which("appium")),
        shutil.which("appium") or "Install Appium and its XCUITest driver",
    )
    if shutil.which("appium"):
        ok, detail = command(["appium", "driver", "list", "--installed", "--json"])
        add("XCUITest driver", ok and "xcuitest" in detail.lower(), detail)
    udid = os.getenv("IOS_UDID", "")
    add(
        "Explicit UDID",
        bool(udid),
        "Configured" if udid else "Set IOS_UDID from the connected phone",
    )
    add(
        "Shared session file",
        bool(os.getenv("IOS_SESSION_FILE")),
        "Configured"
        if os.getenv("IOS_SESSION_FILE")
        else "Set an absolute IOS_SESSION_FILE shared by node and engine",
    )
    if udid and os.getenv("IOS_SESSION_FILE"):
        from kraken_ios import AppiumDevice

        device = None
        try:
            device = AppiumDevice(udid)
            device.attach()
            if device.request("GET", "/appium/device/is_locked"):
                raise RuntimeError("Unlock the iPhone")
            device.screenshot()
            add("WDA session and capture", True, "UDID verified; screenshot captured")
        except Exception as exc:
            add("WDA session and capture", False, str(exc)[:500])
        finally:
            if device:
                device.close()
    else:
        add("WDA session and capture", False, "Not checked: missing device/session configuration")
    return dict(
        ready=all(row["ready"] for row in checks),
        checks=checks,
        manual_checks=[
            "Trust this computer",
            "Enable Developer Mode and UI Automation",
            "Provision/sign WDA with your own team; do not commit certificates or credentials",
        ],
    )


if __name__ == "__main__":
    result = inspect()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["ready"] else 1)
