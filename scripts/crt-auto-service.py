#!/usr/bin/env python3
"""Install/remove only unchanged, receipted CRT watcher service files."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
DIRECTORY = CONFIG / "cogitator-v2"
UNIT = "cogitator-crt-auto.service"
RECEIPT = DIRECTORY / "crt-auto-service.json"
SCRIPT = DIRECTORY / "crt-auto.py"
UNIT_FILE = CONFIG / "systemd/user" / UNIT


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify():
    if RECEIPT.is_symlink():
        raise RuntimeError(f"Preserving linked CRT watcher receipt: {RECEIPT}")
    try:
        receipt = json.loads(RECEIPT.read_text())
    except FileNotFoundError:
        receipt = {}
    for path in (SCRIPT, UNIT_FILE):
        expected = receipt.get(str(path), [])
        if isinstance(expected, str):
            expected = [expected]
        if path.is_symlink() or (path.exists() and digest(path) not in expected):
            raise RuntimeError(f"Preserving unowned or edited CRT watcher file: {path}")
    return receipt


def systemctl(*args):
    subprocess.run(["systemctl", "--user", *args], check=True, stdout=subprocess.DEVNULL)


def unit_escape(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")


def write_receipt(values):
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    temporary = RECEIPT.with_suffix(".tmp")
    temporary.write_text(json.dumps(values) + "\n")
    temporary.replace(RECEIPT)


def restore_pending():
    result = subprocess.run([sys.executable, str(SCRIPT), "--restore"])
    return result.returncode == 0


def unit_active():
    result = subprocess.run(["systemctl", "--user", "show", UNIT, "--property=ActiveState", "--value"],
                            capture_output=True, text=True, check=True)
    return result.stdout.strip() in ("active", "activating", "deactivating", "reloading")


def manage(install):
    try:
        receipt = verify()  # Check every file before stopping or publishing.
    except RuntimeError as error:
        if install:
            raise
        # User edits must never make the suite's recovery command inaccessible.
        print(f"{error}; watcher files left for manual recovery.", file=sys.stderr)
        return
    if receipt and UNIT_FILE.exists():
        systemctl("disable", "--now", UNIT)  # Restore before any replacement/removal.
    elif receipt and unit_active():
        # A deleted file can still have a loaded/running service in systemd.
        systemctl("stop", UNIT)
    if receipt and SCRIPT.exists() and not restore_pending():
        if UNIT_FILE.exists():
            # Explicit stop suppresses Restart=. Keep a recovery worker alive
            # until the compositor returns; it exits after restoration if off.
            systemctl("start", UNIT)
        message = "CRT shader restoration pending; watcher files retained for recovery."
        if install:
            raise RuntimeError(message)
        print(message, file=sys.stderr)
        return
    if not install:
        if receipt:
            for path in (SCRIPT, UNIT_FILE, RECEIPT):
                path.unlink(missing_ok=True)
            systemctl("daemon-reload")
        return
    contents = (ROOT / "systemd" / UNIT).read_text()
    for name, value in (("SCRIPT", SCRIPT), ("CONFIG", CONFIG), ("STATE", STATE)):
        contents = contents.replace("@" + name + "@", unit_escape(value))
    files = ((SCRIPT, (ROOT / "scripts/crt-auto.py").read_bytes(), 0o755),
             (UNIT_FILE, contents.encode(), 0o644))
    # Receipt first: either the verified old bytes or the new bytes are owned
    # during publication. An interrupted install can safely resume or uninstall.
    pending = {}
    for path, content, _ in files:
        pending[str(path)] = [hashlib.sha256(content).hexdigest()]
        if path.exists():
            pending[str(path)].append(digest(path))
    write_receipt(pending)
    for path, content, mode in files:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(content)
        temporary.chmod(mode)
        temporary.replace(path)
    write_receipt({str(path): digest(path) for path in (SCRIPT, UNIT_FILE)})
    systemctl("daemon-reload")
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        systemctl("import-environment", "HYPRLAND_INSTANCE_SIGNATURE")
    systemctl("enable", "--now", UNIT)


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("install", "remove"):
        raise SystemExit("Usage: crt-auto-service.py install|remove")
    try:
        manage(sys.argv[1] == "install")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error))
