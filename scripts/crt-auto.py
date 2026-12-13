#!/usr/bin/env python3
"""Temporarily suspend only Cogitator's compositor shader for fullscreen video."""
import hashlib
import json
import os
from pathlib import Path
import select
import shlex
import signal
import socket
import subprocess
import sys
import time

CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
STATE_HOME = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
CONF = CONFIG_HOME / "cogitator-v2/cogitator.conf"
FRAG = CONFIG_HOME / "cogitator-v2/crt.frag"
STATE = STATE_HOME / "cogitator-v2"
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
DEFAULT_CLASSES = {
    "mpv", "vlc", "celluloid", "haruna", "totem", "smplayer", "kodi",
    "plex", "jellyfin", "stremio", "freetube", "firefox", "chromium",
    "google-chrome", "chrome", "brave", "brave-browser", "microsoft-edge",
    "opera", "vivaldi", "vivaldi-stable", "zen", "zen-browser", "librewolf",
    "floorp", "waterfox", "qutebrowser", "epiphany",
}
RELEVANT_EVENTS = {
    "fullscreen", "activewindow", "activewindowv2", "openwindow", "closewindow",
    "workspace", "focusedmon", "movewindow", "configreloaded",
}


def read_settings():
    """Use the same shell-style quoting/comments as the settings backend."""
    try:
        raw = CONF.read_text()
    except OSError:
        return {}
    values = {}
    for line in raw.splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        try:
            values[key.strip()] = " ".join(shlex.split(value, comments=True))
        except ValueError:
            continue
    return values


def boolean(values, key, default=False):
    return str(values.get(key, default)).lower() in ("true", "yes", "1", "on")


def engaged():
    try:
        journal = json.loads((STATE / "suite.json").read_text())
        return journal.get("phase") == "active"
    except (OSError, ValueError):
        return False


def watching_allowed():
    values = read_settings()
    return engaged() and boolean(values, "CRT_AUTO_VIDEO") and boolean(values, "CRT_GLOBAL", True)


def fullscreen_video(window, configured=""):
    if not isinstance(window, dict):
        return False
    try:
        if int(window.get("fullscreen", 0) or 0) < 2:
            return False
    except (ValueError, TypeError):
        return False
    classes = {item.strip().lower() for item in configured.split(",") if item.strip()}
    classes = classes or DEFAULT_CLASSES
    names = {str(window.get(key) or "").lower() for key in ("class", "initialClass")}
    return classes == {"*"} or bool(names & classes)


class Compositor:
    """Queries and events are always bound to the same Hyprland instance."""
    def __init__(self, signature):
        if not signature or "/" in signature:
            raise ValueError("HYPRLAND_INSTANCE_SIGNATURE is required")
        self.signature = signature
        self.socket_path = RUNTIME / "hypr" / signature / ".socket2.sock"

    def command(self, *args):
        try:
            result = subprocess.run(["hyprctl", "-i", self.signature, *args],
                                    capture_output=True, text=True, timeout=3)
            return result.stdout.strip() if result.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            return None

    def query(self, *args):
        try:
            return json.loads(self.command("-j", *args) or "null")
        except ValueError:
            return None

    def shader(self):
        value = self.query("getoption", "decoration:screen_shader")
        if not isinstance(value, dict) or not isinstance(value.get("str"), str):
            return None  # An unavailable compositor is not an empty shader.
        return "" if value["str"] == "[[EMPTY]]" else value["str"]

    def set_shader(self, path):
        code = "hl.config({ decoration = { screen_shader = %s } })" % json.dumps(path)
        result = self.command("eval", code)
        return result == "ok" and self.shader() == path


class Suspension:
    """Receipt-first clearing survives a worker crash without owning foreign shaders."""
    def __init__(self, compositor, shader, receipt):
        self.compositor = compositor
        self.shader = str(shader)
        self.receipt = receipt
        try:
            self.suspended = json.loads(receipt.read_text()) == self.record()
        except (OSError, ValueError):
            self.suspended = False

    def record(self):
        return {"shader": self.shader, "instance": self.compositor.signature}

    def remember(self):
        self.receipt.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = self.receipt.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.record()) + "\n")
        temporary.chmod(0o600)
        temporary.replace(self.receipt)
        self.suspended = True

    def forget(self):
        self.receipt.unlink(missing_ok=True)
        self.suspended = False

    def reconcile(self, wanted, restore_allowed=True):
        """False means an unavailable/failed API operation should be retried."""
        current = self.compositor.shader()
        if current is None:
            return False
        if current not in ("", self.shader):
            # The user selected another shader: never replace or clear it.
            self.forget()
            return True
        if wanted and current == self.shader:
            self.remember()  # Must precede the external mutation and any signal.
            return self.compositor.set_shader("")
        if not wanted and self.suspended:
            if current == "" and restore_allowed:
                if not Path(self.shader).is_file() or not self.compositor.set_shader(self.shader):
                    return False
            self.forget()
        return True


def configuration_stamp():
    result = []
    for path in (CONF, STATE / "suite.json"):
        try:
            stat = path.stat()
            result.append((stat.st_mtime_ns, stat.st_size))
        except OSError:
            result.append(None)
    return result


def runtime_suspension(signature=None):
    compositor = Compositor(signature or os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", ""))
    key = hashlib.sha256(compositor.signature.encode()).hexdigest()[:16]
    return compositor, Suspension(compositor, FRAG, RUNTIME / "cogitator-v2" / f"crt-auto-{key}.json")


def restore_pending(signature=None, exclude=None):
    restored = True
    for path in (RUNTIME / "cogitator-v2").glob("crt-auto-*.json"):
        try:
            record = json.loads(path.read_text())
            instance = record["instance"]
            if (signature and instance != signature) or instance == exclude:
                continue
            compositor, suspension = runtime_suspension(instance)
            if suspension.receipt != path or not suspension.suspended:
                raise ValueError("unrecognized runtime receipt")
            # A live watcher should not poll a departed session on every
            # event. Keep the receipt for explicit recovery or a later start.
            if exclude and not compositor.socket_path.is_socket() and not compositor.socket_path.with_name(".socket.sock").is_socket():
                continue
            for attempt in range(3):
                if suspension.reconcile(False, engaged() and boolean(read_settings(), "CRT_GLOBAL", True)):
                    break
                if attempt < 2:
                    time.sleep(0.2)
            else:
                restored = False
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"crt-auto: recovery receipt retained: {error}", flush=True)
            restored = False
    return restored


def main():
    compositor, suspension = runtime_suspension()
    stopping = False

    def stop(*_args):
        nonlocal stopping
        stopping = True  # Never perform subprocess work inside a signal handler.

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    def check():
        others_restored = restore_pending(exclude=compositor.signature)
        values = read_settings()
        restore_allowed = engaged() and boolean(values, "CRT_GLOBAL", True)
        wanted = False
        if restore_allowed and boolean(values, "CRT_AUTO_VIDEO"):
            window = compositor.query("activewindow")
            if window is None:
                return False
            wanted = fullscreen_video(window, values.get("CRT_AUTO_VIDEO_CLASSES", ""))
        return suspension.reconcile(wanted, restore_allowed) and others_restored

    try:
        while not stopping:
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                    connection.settimeout(1)
                    connection.connect(str(compositor.socket_path))
                    # Connect before querying so an intervening event is not lost.
                    stamp = configuration_stamp()
                    retry = not check()
                    if not retry and not suspension.suspended and not watching_allowed():
                        stopping = True
                    buffer = b""
                    while not stopping:
                        ready, _, _ = select.select([connection], [], [], 1)
                        changed = False
                        if ready:
                            data = connection.recv(65536)
                            if not data:
                                break
                            buffer += data
                            while b"\n" in buffer:
                                line, buffer = buffer.split(b"\n", 1)
                                event = line.split(b">>", 1)[0].decode("utf-8", "replace")
                                changed = changed or event in RELEVANT_EVENTS
                        next_stamp = configuration_stamp()
                        if changed or retry or next_stamp != stamp:
                            stamp = next_stamp
                            retry = not check()
                            if not retry and not suspension.suspended and not watching_allowed():
                                stopping = True
            except (OSError, ValueError) as error:
                print(f"crt-auto: event socket unavailable: {error}", flush=True)
            if not stopping:
                time.sleep(1)
    finally:
        restored = restore_pending(compositor.signature)
        if not restored:
            print("crt-auto: restore pending; runtime receipt retained for retry", flush=True)
    return 0 if restored else 1


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "--restore":
        raise SystemExit(0 if restore_pending() else 1)
    raise SystemExit(main())
