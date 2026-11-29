#!/usr/bin/env python3
"""Actual Quickshell launch/failure paths, using only isolated command fixtures."""
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
END = runpy.run_path(str(ROOT / "scripts/voice-style.py"))["expression_end"]


@unittest.skipUnless(shutil.which("quickshell"), "requires Quickshell")
class LaunchTests(unittest.TestCase):
    def exercise(self, negative_control=False):
        raw = (ROOT / "qml/Service.qml").read_text()

        def block(marker):
            start = raw.index(marker)
            return raw[start:END(raw, raw.index("{", start))]

        methods = block("function inspect(action)")
        processes = "\n".join(block("Process {\n        id: " + name)
                              for name in ("actionProc", "filesProc"))
        with tempfile.TemporaryDirectory(dir="/tmp/opencode") as directory:
            work = Path(directory)
            home = work / "home with spaces"
            home.mkdir()
            source = (ROOT / "qml/prop/Auspex.js").read_text()
            if negative_control:
                changed = source.replace("setsid -f --wait", "setsid -f")
                self.assertNotEqual(source, changed)
                source = changed
            (work / "Auspex.js").write_text(source)
            bin_dir = work / "bin"
            bin_dir.mkdir()
            commands = {
                "xdg-open": '''import json, os, pathlib, sys, time
home = pathlib.Path(os.environ["HOME"])
(home / "files-argument.json").write_text(json.dumps(sys.argv[1:]))
time.sleep(0.4)
raise SystemExit(7)
''',
                "omarchy-shell": '''import os, pathlib, sys
(pathlib.Path(os.environ["HOME"]) / "native-arguments").write_text(" ".join(sys.argv[1:]))
print("unknown")
''',
                "omarchy-launch-or-focus-tui": '''import os, pathlib, sys, time
if os.fork():
    raise SystemExit(0)
os.setsid()
time.sleep(0.1)
os.write(1, b"detached launcher survived\\n")
(pathlib.Path(os.environ["HOME"]) / "processes-opened").write_text(" ".join(sys.argv[1:]))
''',
            }
            for name, content in commands.items():
                path = bin_dir / name
                path.write_text("#!/usr/bin/python3\n" + content)
                path.chmod(0o755)
            file = work / "shell.qml"
            file.write_text('''import QtQuick
import Quickshell
import Quickshell.Io
import "Auspex.js" as Auspex
ShellRoot {
  id: root
  property var events: []
  property bool launched: false
  property bool checkedBusy: false
  function reportEvent(name) { events.push(name); }
''' + methods + "\n" + processes + '''
  Timer {
    interval: 30; running: true
    onTriggered: {
      root.inspect("files");
      root.checkedBusy = filesProc.running;
      root.inspect("network");
    }
  }
  Timer {
    interval: 20; running: true; repeat: true
    property int attempts: 0
    onTriggered: {
      attempts++;
      if (root.checkedBusy && !actionProc.running && !root.launched) {
        root.launched = true; root.inspect("processes");
      }
      if (root.launched && !filesProc.running && !actionProc.running &&
          events.indexOf("inspection.failed") >= 0 &&
          events.indexOf("inspection.unavailable") >= 0) {
        console.log("AUSPEX_LAUNCH_OK"); Qt.quit(); return;
      }
      if (attempts > 100) {
        console.error("AUSPEX_LAUNCH_TIMEOUT " + JSON.stringify(events)); Qt.exit(1);
      }
    }
  }
}
''')
            env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"),
                       XDG_STATE_HOME=str(home / ".local/state"), XDG_RUNTIME_DIR=str(work / "run"),
                       QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                       PATH=str(bin_dir) + ":" + os.environ["PATH"])
            (work / "run").mkdir(mode=0o700)
            for key in ("HYPRLAND_INSTANCE_SIGNATURE", "DBUS_SESSION_BUS_ADDRESS"):
                env.pop(key, None)
            result = subprocess.run(["quickshell", "-p", str(file), "--no-color"], env=env,
                                    capture_output=True, text=True, timeout=8)
            output = result.stdout + result.stderr
            if negative_control:
                self.assertEqual(result.returncode, 1, output)
                self.assertIn('AUSPEX_LAUNCH_TIMEOUT ["inspection.unavailable"]', output)
            else:
                self.assertEqual(result.returncode, 0, output)
                self.assertIn("AUSPEX_LAUNCH_OK", output)
            self.assertEqual(json.loads((home / "files-argument.json").read_text()), [str(home)])
            self.assertEqual((home / "native-arguments").read_text(), "shell summon omarchy.network {}")
            self.assertEqual((home / "processes-opened").read_text(), "btop")
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)

    def test_file_failure_is_reported_without_blocking_native_or_detached_launches(self):
        self.exercise()

    def test_negative_control_fire_and_forget_hides_file_failure(self):
        self.exercise(negative_control=True)


if __name__ == "__main__":
    unittest.main()
