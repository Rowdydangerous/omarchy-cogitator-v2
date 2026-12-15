#!/usr/bin/env python3
"""Refreshed bar provenance, section routing and retained clone boundaries."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class BarTests(unittest.TestCase):
    def test_refreshed_files_match_recorded_stock_snapshot(self):
        baseline = json.loads((ROOT / "docs/stock-baseline.json").read_text())
        bar = next(plugin for plugin in baseline["plugins"] if plugin["sourceId"] == "omarchy.bar")
        self.assertEqual(bar["omarchyVersion"], "4.5.0-3")
        for name, digest in bar["baselineFiles"].items():
            if name in ("Bar.qml", "manifest.json"):
                continue  # Explicit clone adaptations and local identity.
            content = (ROOT / bar["path"] / name).read_bytes()
            self.assertEqual(hashlib.sha256(content).hexdigest(), digest, name)

    def test_new_sections_retain_widget_identity_and_settings(self):
        source = (ROOT / "plugins/bar/BarModel.js").read_text()
        subprocess.run(["node", "-e", source + r'''
const assert = require("assert");
assert.deepEqual(navigationRegions("centerEnd"), ["centerBegin", "center", "centerEnd"]);
assert.equal(barSizeFor({"screen-a": 64}, "screen-a", 26), 64);
assert.equal(barSizeFor({}, "screen-b", 26), 26);
const memo = {};
const initial = {
  centerBegin: [{id: "cogitator.control"}],
  center: [{id: "cogitator.clock", format: "HH:mm"}],
  centerEnd: [{id: "cogitator.microphone", custom: 7}],
  tray: [{id: "custom.widget", custom: "keep"}]
};
const first = layoutWidgets(initial, memo);
assert.equal(first.keys.length, 4);
const mic = first.sections.centerEnd[0];
const moved = {...initial, centerEnd: [], tray: [...initial.tray, initial.centerEnd[0]]};
const second = layoutWidgets(moved, memo);
assert.equal(second.sections.tray[1], mic);
assert.equal(second.entries[mic].custom, 7);
const empty = layoutWidgets({center: initial.center}, {});
assert.equal(empty.keys.length, 1);
assert.deepEqual(empty.sections.centerEnd, []);
assert.deepEqual(empty.sections.tray, []);
console.log("Refreshed bar section and widget identity checks pass");
'''], check=True)

    def test_clone_service_boundary_and_visibility_watcher_retained(self):
        source = (ROOT / "plugins/bar/Bar.qml").read_text()
        self.assertIn('target: "cogitator.bar"', source)
        self.assertIn("pluginShellForBarEntry", source)
        self.assertIn("entryShell.delegateApi = pluginShell", source)
        self.assertIn("inotifywait", source)
        self.assertIn('root.pluginBarApiFor(pluginApiId, moduleName, registered)', source)
        self.assertIn('root.layoutWidgets.sections.centerEnd', source)

    @unittest.skipUnless(shutil.which("quickshell") and shutil.which("sway"), "requires Quickshell and Sway")
    def test_real_bar_sections_and_palette_switch_during_contrast_lookup(self):
        wayland = runpy.run_path(str(ROOT / "tests/wayland-fixture.py"))["headless_wayland"]
        with tempfile.TemporaryDirectory(dir="/tmp/opencode") as directory:
            work = Path(directory)
            shutil.copytree(ROOT / "plugins/bar", work / "bar")
            shutil.copytree(ROOT / "plugins/indicators", work / "indicators")
            for script, function in (("frame-style", "apply_frames"), ("voice-style", "apply_voice"),
                                     ("menu-style", "apply_menu"), ("icon-style", "apply_icons")):
                apply = runpy.run_path(str(ROOT / "scripts" / (script + ".py")))[function]
                for folder in ("bar", "indicators"):
                    apply(work / folder)
            for name in ("Commons", "Ui"):
                (work / name).symlink_to(Path("/usr/share/omarchy/shell") / name, target_is_directory=True)
            # Util.execDetached uses bash -lc. Block that route entirely; only
            # the bar's read-only visibility probe may execute a shell command.
            bin_dir = work / "bin"
            bin_dir.mkdir()
            bash = bin_dir / "bash"
            bash.write_text('''#!/usr/bin/python3
import os, sys
if len(sys.argv) > 1 and sys.argv[1] == "-c":
    os.execv("/usr/bin/bash", ["bash", *sys.argv[1:]])
''')
            bash.chmod(0o755)
            picker = bin_dir / "omarchy-bar-text-color"
            picker.write_text('''#!/usr/bin/python3
import os, sys, time
text, contrast = sys.argv[3:5]
with open(os.path.join(os.environ["HOME"], "samples"), "a") as log:
    print(text, file=log)
if text == "#4fd06a":
    time.sleep(0.65)  # A palette switch arrives while the old wallpaper is sampled.
if text == "#e03a30":
    raise SystemExit(1)
print(contrast if text == "#e8dcc0" else text)
''')
            picker.chmod(0o755)
            (work / ".local/state/omarchy/toggles").mkdir(parents=True)
            file = work / "shell.qml"
            file.write_text(r'''import QtQuick
import Quickshell
import "bar" as Bar
import "indicators" as Indicators
ShellRoot {
  QtObject {
    id: host
    property bool stayAwake: true
    function pluginShellForBarEntry(key, name) { return entry }
    function firstPartyServiceFor(id) { return id === "omarchy.idle" ? host : null }
  }
  QtObject {
    id: entry
    property string pluginId: "fixture.begin"
    function firstPartyServiceFor(id) { return null }
  }
  Component { id: indicators; Indicators.Indicators {} }
  Component {
    id: widget
    Item {
      property var bar
      property string moduleName: ""
      property var settings: ({})
      property string fixedEdge: ""
      implicitWidth: 32; implicitHeight: 26
    }
  }
  QtObject {
    id: registry
    property var widgets: ({
      "fixture.begin": {component: indicators}, "fixture.clock": {component: widget},
      "fixture.end": {component: widget}
    })
    property int revision: 0
    function metadataFor(id) { return {firstParty: false}; }
  }
  Bar.Bar {
    id: bar
    shell: host
    barWidgetRegistry: registry
    barConfig: ({position: "top", background: "opaque", layout: {
      left: [], centerBegin: [{id: "fixture.begin", items: ["StayAwake"]}],
      center: [{id: "fixture.clock"}], centerEnd: [{id: "fixture.end", custom: 2}], right: []
    }})
  }
  Timer {
    interval: 200; running: true; repeat: true
    property int attempts: 0
    onTriggered: {
      attempts++;
      var slots = bar.moduleSlots.filter(function(slot) { return slot.activeItem && slot.width > 0; });
      if (slots.length !== 3 && attempts < 20) return;
      var regions = slots.map(function(slot) { return slot.region; }).sort();
      if (JSON.stringify(regions) !== JSON.stringify(["center", "centerBegin", "centerEnd"])) {
        console.error("BAD_BAR_SLOTS " + JSON.stringify(regions)); Qt.exit(1); return;
      }
      var end = slots.filter(function(slot) { return slot.region === "centerEnd"; })[0];
      var sigils = slots.find(s => s.region === "centerBegin").activeItem;
      if (JSON.stringify(sigils.activeIndicatorIds) !== '["StayAwake"]' || sigils.implicitWidth <= 0) {
        console.error("NO_STAY_AWAKE"); Qt.exit(1); return;
      }
      host.stayAwake = false;
      bar.centerSectionRevealHeld = true;
      if (!sigils.revealInactiveIndicators || sigils.activeIndicatorIds.length) {
        console.error("NO_INDICATOR_PEEK"); Qt.exit(1); return;
      }
      host.stayAwake = true;
      bar.centerSectionRevealHeld = false;
      if (end.activeItem.settings.custom !== 2 || typeof end.activeItem.bar.barSize !== "number") {
        console.error("BAD_BAR_FACADE"); Qt.exit(1); return;
      }
      stop();
      bar.themeForeground = "#4fd06a";
      bar.setRequestedTransparency(true);
      switchPalette.start();
    }
  }
  Timer {
    id: switchPalette; interval: 300
    onTriggered: {
      bar.themeForeground = "#e8a33d";
      verifyColor.start();
    }
  }
  Timer {
    id: verifyColor; interval: 1200; repeat: true
    property int step: 0
    onTriggered: {
      var expected = ["#e8a33d", "#e03a30", "#0b0b09", "#e8dcc0"][step];
      var slot = bar.moduleSlots.filter(function(s) { return s.region === "centerEnd"; })[0];
      if (String(slot.activeItem.bar.barForeground) !== expected || bar.transparent !== (step < 3)) {
        console.error("BAR_COLOR expected " + expected + " got " + bar.barForeground);
        Qt.exit(1); return;
      }
      if (step === 0) bar.themeForeground = "#e03a30";
      if (step === 1) {
        bar.themeContrastForeground = "#0b0b09";
        bar.themeForeground = "#e8dcc0";
      }
      if (step === 2) bar.setRequestedTransparency(false);
      if (++step === 4) { console.log("BAR_WINDOW_OK"); Qt.quit(); }
    }
  }
}
''')
            with wayland() as env:
                env.update(HOME=str(work), XDG_CONFIG_HOME=str(work / ".config"),
                           XDG_STATE_HOME=str(work / ".local/state"), OMARCHY_PATH="/usr/share/omarchy",
                           PATH=str(bin_dir) + ":" + os.environ["PATH"])
                result = subprocess.run(["quickshell", "-p", str(file), "--no-color"], env=env,
                                        capture_output=True, text=True, timeout=15)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("BAR_WINDOW_OK", output)
            samples = (work / "samples").read_text().splitlines()
            self.assertEqual(list(dict.fromkeys(samples)), ["#4fd06a", "#e8a33d", "#e03a30", "#e8dcc0"])
            for error in ("TypeError", "ReferenceError", "Binding loop", "Unable to assign",
                          "Cannot assign", "Indicator loader error"):
                self.assertNotIn(error, output)


if __name__ == "__main__":
    unittest.main()
