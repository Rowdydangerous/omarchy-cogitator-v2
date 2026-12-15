#!/usr/bin/env python3
"""Validate standalone frame packaging, local imports and preserved card APIs."""
import json
from pathlib import Path
import runpy
import shutil
from qml_check import compile_qml
import tempfile

ROOT = Path(__file__).resolve().parents[1]
styler = runpy.run_path(str(ROOT / "scripts/frame-style.py"))
apply_frames = styler["apply_frames"]
expected = {"audio", "agents", "bluetooth", "clock", "dropbox", "monitor", "network",
            "power", "tailscale", "weather", "tray", "media", "clipboard", "emojis",
            "osd", "reminders", "polkit", "lock", "image-picker", "wifiqr",
            "speedtest", "disk-speedtest", "menu", "notifications", "bar",
            "camera", "dock", "elsewhen"}
with tempfile.TemporaryDirectory() as work:
    styled_plugins = set()
    for plugin in sorted(expected):
        stage = Path(work) / plugin
        shutil.copytree(ROOT / "plugins" / plugin, stage)
        if plugin == "menu":
            shutil.copy2(ROOT / "overlays/rowdy.menu/Menu.qml", stage / "Menu.qml")
        if plugin == "notifications":
            shutil.copy2(ROOT / "overlays/notifications/NotificationCard.qml", stage / "components/NotificationCard.qml")
        changed = apply_frames(stage)
        assert changed, f"No frame applied to {plugin}"
        styled_plugins.add(plugin)
        assert (stage / "frames/FrameSurface.qml").is_file()
        for name in changed:
            content = (stage / name).read_text()
            assert "as CogitatorFrames" in content
            # Resolve the generated import relative to the actual QML file.
            relative = content.split('import "', 1)[1].split('"', 1)[0]
            assert ((stage / name).parent / relative / "FrameSurface.qml").is_file()
            compile_qml(stage / name)
        if plugin == "lock":
            assert "onAccepted" in (stage / "LockView.qml").read_text()
    assert styled_plugins == expected
    core = Path(work) / "core"
    shutil.copytree(ROOT / "qml", core)
    styler["apply_core_frames"](core)
    for relative in ("menu/Menu.qml", "launcher/Launcher.qml", "prop/Prop.qml"):
        assert "CogitatorFrames.FrameSurface" in (core / relative).read_text()
        compile_qml(core / relative)
    prop = (core / "prop/Prop.qml").read_text()
    tooltip = prop.split("id: inspectionTip", 1)[1].split("\n                MouseArea", 1)[0]
    assert "Controls.ToolTip.text:" not in prop
    assert "text: root.service.inspectionHint(row.action)" in tooltip
    assert "width: Math.min(row.width, 280)" in tooltip
    assert "textFormat: Text.PlainText" in tooltip and "wrapMode: Text.Wrap" in tooltip
    assert "color: root.pale" in tooltip and "font.family: root.mono" in tooltip
    assert "background: CogitatorFrames.FrameSurface" in tooltip
    assert "color: root.abyss" in tooltip and "outlineColor: root.phosphor" in tooltip
shared = ROOT / "shared/frames"
for file in shared.glob("*.qml"):
    compile_qml(file)
keyboard = (shared / "KeyboardPanel.qml").read_text()
assert "focusTarget" in keyboard and "onBackingWindowVisibleChanged" in keyboard
assert "HyprlandFocusGrab" in (shared / "PopupCard.qml").read_text()
assert "function handleKey" in (shared / "ConfirmDialog.qml").read_text()
print(f"Shared frames packaged for {len(expected)} plugin surfaces; QML compiled.")
