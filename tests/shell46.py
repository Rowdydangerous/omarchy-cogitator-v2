"""Exercise the installed 4.6 adapters on a private display and session bus."""
from pathlib import Path
import runpy
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
host = Path("/usr/share/omarchy/shell")
wayland = runpy.run_path(str(ROOT / "tests/wayland-fixture.py"))["headless_wayland"]
Suite = runpy.run_path(str(ROOT / "scripts/cogitator-suite.py"))["Suite"]

with tempfile.TemporaryDirectory() as temp, wayland(1280, 800) as env:
    work = Path(temp)
    suite = Suite(config_home=work / ".config", state_home=work / ".local/state")
    suite.baselines = [p for p in suite.baselines if p["sourceId"] in
                       ("omarchy.camera", "omarchy.elsewhen", "omarchy.dock", "omarchy.idle", "omarchy.indicators")]
    suite.install({"installed": [], "backup": temp})
    suite.config.write_text('{"version":1,"dock":{"position":"left","visibility":"always","background":"glassy"}}')
    for name in ("Ui", "Commons", "services"):
        (work / name).symlink_to(host / name)
    for item in suite.baselines:
        (work / item["sourceId"].split(".")[1]).symlink_to(suite.plugins / item["replacementId"])
    # Opening Elsewhen must not send fixture cities to the weather service.
    (work / "curl").symlink_to("/usr/bin/false")
    env.update(HOME=temp, PATH=temp + ":/usr/bin", XDG_CONFIG_HOME=str(work / ".config"), XDG_STATE_HOME=str(work / ".local/state"),
               OMARCHY_PATH=str(host.parent))
    script = work / "shell.qml"
    script.write_text('''
import QtQuick
import Quickshell
import "dock"
import "idle"
import "camera" as Camera
import "elsewhen" as World
import "indicators/indicators"
ShellRoot {
  Dock { id: dock }
  Service { id: idle }
  PanelWindow {
    anchors { top: true; left: true; right: true }
    implicitHeight: 32
    Camera.Panel { id: camera; moduleName: "preview" }
    World.Panel { id: world; x: 640; settings: ({zones: "East|US/Eastern,Tokyo|Asia/Tokyo"}) }
  }
  Timer { interval: 200; running: true; onTriggered: camera.open() }
  Timer { interval: 450; running: true; onTriggered: { camera.close(); world.open(); world.setGlobeMode(true, false) } }
  ScreenRecording { id: recorder }
  Timer {
    interval: 1200; running: true
    onTriggered: {
      if (dock.position !== "left" || dock.visibility !== "always" || !dock.defaultDockConfig.pinned.length) throw Error("dock")
      if (!world.globeLoader || !world.globeLoader.item || world.zones.length !== 2 || world.zones[1].id !== "Asia/Tokyo") throw Error("cities")
      idle.stayAwakeStateLoaded = true
      idle.applyAppInhibitors('{"inhibitors":[{"app":"player"}]}')
      if (idle.idleEnabled || idle.stayAwake) throw Error("inhibit")
      idle.stayAwake = true
      idle.applyAppInhibitors('{"inhibitors":[]}')
      if (idle.idleEnabled || !idle.stayAwake) throw Error("manual")
      idle.stayAwake = false
      if (!idle.idleEnabled) throw Error("release")
      recorder.recording = true
      recorder.followPeak(1)
      if (recorder.microphoneLevel !== 1 || !recorder.listening) throw Error("peak")
      recorder.followPeak(0)
      if (recorder.microphoneLevel >= 1 || recorder.microphoneLevel <= 0) throw Error("decay")
      recorder.indicatorBlock = "inactive"
      if (recorder.listening) throw Error("duplicate listener")
      console.log("SHELL46_OK")
      Qt.quit()
    }
  }
  Timer { interval: 3500; running: true; onTriggered: Qt.quit() }
}
''')
    run = subprocess.run(["dbus-run-session", "--", "quickshell", "-p", str(script), "--no-color"],
                         env=env, text=True, capture_output=True, timeout=15)
    output = run.stdout + run.stderr
    assert run.returncode == 0 and "SHELL46_OK" in output, output
    for error in ("TypeError", "ReferenceError", "Cannot assign", "Unable to assign", "Binding loop"):
        assert error not in output, output
