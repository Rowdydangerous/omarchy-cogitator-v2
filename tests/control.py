#!/usr/bin/env python3
"""Persistent placement/rebase, safe settings and controller packaging checks."""
import copy
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
API = runpy.run_path(str(ROOT / "scripts/control-backend.py"))


class SettingsTests(unittest.TestCase):
    def test_palette_names_are_presentation_only(self):
        field = next(field for field in API["SCHEMA"] if field["key"] == "PALETTE")
        self.assertEqual(field["choiceLabels"], {"green": "Imperium", "amber": "Ryza",
                         "red": "Holy Mars", "industrial": "Metalica", "custom": "Custom"})
        self.assertEqual(set(field["choices"]), set(field["choiceLabels"]))
        for identity, label in field["choiceLabels"].items():
            values = {"PALETTE": identity, "CUSTOM_PHOSPHOR": "#abc"}
            self.assertEqual(API["validate"](values)["PALETTE"], identity)
            self.assertIn(f'PALETTE="{identity}"', API["write_settings"]("", values))
            if label != identity:
                with self.assertRaises(ValueError):
                    API["validate"]({"PALETTE": label})

    def test_all_supported_example_settings_are_exposed(self):
        example = API["parse_conf"]((ROOT / "config/cogitator.conf.example").read_text())
        self.assertEqual(set(example), {field["key"] for field in API["SCHEMA"]})

    def test_hex_comments_and_types(self):
        values = API["parse_conf"]('CUSTOM_PHOSPHOR="#7CFF6B" # chosen color\nCRT_GLOBAL=false # disabled\n')
        validated = API["validate"](values)
        self.assertEqual(validated["CUSTOM_PHOSPHOR"], "#7CFF6B")
        self.assertFalse(validated["CRT_GLOBAL"])

    def test_invalid_inputs_rejected(self):
        for payload in ({"CRT_INTENSITY": 5}, {"WINDOW_CORNER": 2.5}, {"FLICKER": float("nan")},
                        {"CRT_GLOBAL": "maybe"}, {"PALETTE": "custom"},
                        {"CUSTOM_PHOSPHOR": "#fff; touch x"}, {"UNKNOWN_SETTING": True}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                API["validate"](payload)

    def test_fullscreen_crt_is_optional_and_in_appearance(self):
        field = next(field for field in API["SCHEMA"] if field["key"] == "CRT_AUTO_VIDEO")
        self.assertEqual((field["group"], field["type"], field["default"]),
                         ("Appearance", "boolean", False))
        self.assertFalse(API["settings"]("")["CRT_AUTO_VIDEO"])
        values = {"CRT_AUTO_VIDEO": True, "CRT_AUTO_VIDEO_CLASSES": "mpv, firefox"}
        updated = API["write_settings"]("# Preserve notes\n", API["validate"](values))
        self.assertTrue(API["settings"](updated)["CRT_AUTO_VIDEO"])
        self.assertEqual(API["settings"](updated)["CRT_AUTO_VIDEO_CLASSES"], "mpv, firefox")
        for value in (False, ["mpv"], "x" * 501):
            with self.assertRaises(ValueError):
                API["validate"]({"CRT_AUTO_VIDEO_CLASSES": value})

    def test_write_preserves_unknown_settings_and_comment_lines(self):
        raw = '# Operator notes\nOTHER="keep me"\nCRT_GLOBAL=true\nCRT_GLOBAL=true\n'
        updated = API["write_settings"](raw, API["validate"]({"CRT_GLOBAL": False}))
        self.assertIn('# Operator notes\nOTHER="keep me"', updated)
        self.assertEqual(updated.count("CRT_GLOBAL="), 1)
        self.assertEqual(API["parse_conf"](updated)["OTHER"], "keep me")

    def test_old_out_of_range_values_read_as_effective_settings(self):
        raw = 'FLICKER="0.35"\nWINDOW_CORNER="14.5"\n'
        effective = API["settings"](raw)
        self.assertEqual(effective["FLICKER"], 0.3)
        self.assertEqual(effective["WINDOW_CORNER"], 14)
        self.assertEqual(raw, 'FLICKER="0.35"\nWINDOW_CORNER="14.5"\n')

    def test_inactive_save_only_changes_requested_values_and_rejects_conflict(self):
        globals_ = API["queue"].__globals__
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            conf = work / "settings.conf"
            raw = '# Keep my notes\nFLICKER="0.35"\nTEXT_STREAMING=true\nOTHER="untouched"\n'
            conf.write_text(raw)
            values = API["settings"](raw)
            values["TEXT_STREAMING"] = False
            payload = {"revision": API["revision"](raw), "values": values, "changed": ["TEXT_STREAMING"]}
            with patch.dict(globals_, {"CONF": conf, "STATE": work / "state", "OPERATION": work / "state/control-operation.json", "status": lambda: {"busy": False, "engaged": False}}):
                result = API["queue"]("apply", payload)
                self.assertTrue(result["ok"])
                self.assertIn('FLICKER="0.35"', conf.read_text())
                self.assertIn('OTHER="untouched"', conf.read_text())
                self.assertIn('TEXT_STREAMING=false', conf.read_text())
                with self.assertRaises(RuntimeError):
                    API["queue"]("apply", payload)


class TransitionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        with patch.dict(os.environ, XDG_CONFIG_HOME=temporary.name + "/config", XDG_STATE_HOME=temporary.name + "/state"):
            self.api = runpy.run_path(str(ROOT / "scripts/control-backend.py"))
        self.api["STATE"].mkdir(parents=True)
        self.conf = self.api["CONF"]
        self.conf.parent.mkdir(parents=True)
        self.raw = '# Operator notes\nOTHER="keep"\nPALETTE="green"\n'
        self.conf.write_text(self.raw)
        self.payload = {"revision": self.api["revision"](self.raw),
                        "values": {"PALETTE": "red"}, "changed": ["PALETTE"]}
        self.commands = []
        commands = patch("subprocess.run", side_effect=self.run_command)
        self.addCleanup(commands.stop)
        commands.start()

    def run_command(self, command, **kwargs):
        if command[0] != "systemctl":
            self.commands.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    def test_rejected_launch_keeps_settings_and_allows_same_draft_retry(self):
        (self.api["STATE"] / "snapshot.json").touch()

        def reject(command, **kwargs):
            if command[0] == "systemd-run":
                return subprocess.CompletedProcess(command, 1, "", "launch refused")
            return self.run_command(command, **kwargs)

        with patch("subprocess.run", side_effect=reject):
            with self.assertRaisesRegex(RuntimeError, "launch refused"):
                self.api["queue"]("apply", self.payload)
        self.assertEqual(self.conf.read_text(), self.raw)
        self.assertEqual(self.api["status"]()["operation"]["phase"], "failed")
        self.assertTrue(self.api["queue"]("apply", self.payload)["ok"])
        command, = self.commands
        self.api["worker"](command[-2], json.loads(command[-1]))
        self.assertEqual(self.conf.read_text(), '# Operator notes\nOTHER="keep"\nPALETTE="red"\n')
        self.assertEqual([cmd[1:] for cmd in self.commands[1:]],
                         [["palette", "red"], ["settings-apply", "PALETTE"]])
        self.assertEqual(self.api["status"]()["operation"]["phase"], "completed")

    def test_delayed_worker_refuses_external_edit_and_recovers_after_reload(self):
        (self.api["STATE"] / "snapshot.json").touch()
        self.api["queue"]("apply", self.payload)
        command, = self.commands
        edited = self.raw + "# newer edit\n"
        self.conf.write_text(edited)
        with self.assertRaisesRegex(RuntimeError, "Settings changed"):
            self.api["worker"](command[-2], json.loads(command[-1]))
        self.assertEqual(self.conf.read_text(), edited)
        self.assertEqual(len(self.commands), 1)
        status = self.api["status"]()
        self.assertEqual(status["operation"]["phase"], "failed")
        self.payload["revision"] = status["revision"]
        self.api["queue"]("apply", self.payload)
        retry = self.commands[-1]
        self.api["worker"](retry[-2], json.loads(retry[-1]))
        self.assertEqual(self.conf.read_text(), edited.replace('"green"', '"red"'))
        backup, = (self.api["STATE"] / "backups").glob("settings-*.conf")
        self.assertEqual(backup.read_text(), edited)

    def test_select_existing_custom_color_without_rewriting_it(self):
        (self.api["STATE"] / "snapshot.json").touch()
        raw = self.raw + 'CUSTOM_PHOSPHOR="#abc" # keep\n'
        self.conf.write_text(raw)
        self.api["queue"]("apply", {"revision": self.api["revision"](raw),
                                    "values": {"PALETTE": "custom", "CUSTOM_PHOSPHOR": "#abc"},
                                    "changed": ["PALETTE"]})
        command, = self.commands
        self.api["worker"](command[-2], json.loads(command[-1]))
        self.assertEqual(self.conf.read_text(), raw.replace('"green"', '"custom"'))

    def test_missing_launcher_reports_failure_immediately(self):
        def missing(command, **kwargs):
            if command[0] == "systemd-run":
                raise FileNotFoundError("systemd-run unavailable")
            return self.run_command(command, **kwargs)

        with patch("subprocess.run", side_effect=missing):
            with self.assertRaisesRegex((RuntimeError, OSError), "systemd-run unavailable"):
                self.api["queue"]("enable")
        status = self.api["status"]()
        self.assertFalse(status["busy"])
        self.assertEqual(status["operation"]["phase"], "failed")
        self.assertIn("systemd-run unavailable", status["operation"]["message"])

    def test_overlapping_requests_only_launch_one_transition(self):
        checking, release = threading.Event(), threading.Event()

        def run(command, **kwargs):
            if command[0] == "systemctl" and not checking.is_set():
                checking.set()
                self.assertTrue(release.wait(5))
            return self.run_command(command, **kwargs)

        with patch("subprocess.run", side_effect=run), ThreadPoolExecutor(1) as pool:
            first = pool.submit(self.api["queue"], "enable")
            try:
                self.assertTrue(checking.wait(5))
                with self.assertRaisesRegex(RuntimeError, "already in progress"):
                    self.api["queue"]("apply", self.payload)
            finally:
                release.set()
            self.assertTrue(first.result()["ok"])
        self.assertEqual(self.conf.read_text(), self.raw)
        self.assertEqual(len(self.commands), 1)


class PlacementTests(unittest.TestCase):
    def test_custom_clock_anchor_and_other_instances_preserved(self):
        config = {"bar": {"centerAnchor": "rowdy.clock", "layout": {
            "left": [{"id": "omarchy.clock", "format": "HH:mm"}],
            "center": [{"id": "rowdy.clock", "format": "HH:mm:ss"}, {"id": "custom.widget"}], "right": []}}}
        catalog = [{"id": "rowdy.clock", "clonedFrom": "omarchy.clock"}]
        result = API["place_control"](config, catalog)
        self.assertEqual(result["bar"]["layout"]["center"][0], {"id": "cogitator.control"})
        self.assertEqual(result["bar"]["layout"]["center"][1], config["bar"]["layout"]["center"][0])
        self.assertEqual(result["bar"]["layout"]["left"], config["bar"]["layout"]["left"])
        self.assertEqual(API["place_control"](result, catalog), result)

    def test_no_clock_fallback_and_existing_placement(self):
        config = {"bar": {"layout": {"left": [], "center": [], "right": [{"id": "other"}]}}}
        result = API["place_control"](config, [])
        self.assertEqual(result["bar"]["layout"]["center"], [{"id": "cogitator.control"}])
        result["bar"]["layout"]["center"] = []
        result["bar"]["layout"]["right"].append({"id": "cogitator.control"})
        self.assertEqual(API["place_control"](result, []), result)

    def test_control_survives_suite_switch_and_rollback(self):
        config = API["place_control"]({"version": 1, "bar": {"layout": {"center": [{"id": "omarchy.clock"}]}}}, [])
        catalog = [{"id": "omarchy.clock", "enabled": True, "kinds": ["bar-widget"], "clonedFrom": ""},
                   {"id": "cogitator.control", "enabled": True, "kinds": ["bar-widget"], "clonedFrom": ""}]
        baselines = [{"sourceId": "omarchy.clock", "replacementId": "cogitator.clock"}]
        applied, mapping, selected = API["SUITE"]["plan_config"](config, catalog, baselines)
        self.assertEqual(applied["bar"]["layout"]["center"], [{"id": "cogitator.control"}, {"id": "cogitator.clock"}])
        self.assertEqual(API["SUITE"]["rollback_config"](config, applied, applied), config)


class PackagingTests(unittest.TestCase):
    def test_marketplace_discovers_only_root_plugin(self):
        # Match the marketplace's root/one-directory-deep discovery rule.
        manifests = sorted(str(path.relative_to(ROOT)) for path in ROOT.rglob("manifest.json")
                           if len(path.relative_to(ROOT).parts) <= 2)
        self.assertEqual(manifests, ["manifest.json"])
        self.assertTrue((ROOT / "control/manifest.json.in").is_file())

    def test_control_icon_uses_native_vectors_without_effect_layer(self):
        source = (ROOT / "control/Panel.qml").read_text()
        emblem = (ROOT / "control/CogSkull.qml").read_text()
        self.assertNotIn("import QtQuick.Effects", source)
        self.assertIn("CogSkull { color: root.ink }", source)
        self.assertNotIn("layer.enabled:", source)
        self.assertNotIn("source: Qt.resolvedUrl(\"icons/", source)
        self.assertNotIn("Image {", emblem)
        self.assertNotIn("MultiEffect {", emblem)
        self.assertNotIn("layer.enabled:", emblem)

    def test_controller_manifest_and_qml(self):
        with tempfile.TemporaryDirectory() as work:
            stage = Path(work) / "control"
            shutil.copytree(ROOT / "control", stage)
            (stage / "manifest.json.in").rename(stage / "manifest.json")
            shutil.copytree(ROOT / "shared/frames", stage / "frames")
            subprocess.run(["omarchy", "plugin", "validate", str(stage)], check=True, stdout=subprocess.DEVNULL)
            # Quickshell uses Qt 6; /usr/bin/qmllint here is the older Qt 5
            # parser. Host qs.* namespaces are supplied dynamically at runtime.
            subprocess.run(["/usr/lib/qt6/bin/qmllint", "--ignore-settings", "--silent",
                            "-I", "/usr/share/omarchy/shell", str(stage / "Panel.qml"), str(stage / "CogSkull.qml")], check=True)

    def test_active_install_rebases_controller_into_both_sides(self):
        globals_ = API["install_control"].__globals__
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            suite = API["SUITE"]["Suite"](ROOT, work / "config", work / "state")
            before = {"version": 1, "plugins": [], "bar": {"layout": {"center": [{"id": "omarchy.clock"}]}}}
            applied = copy.deepcopy(before)
            applied["bar"]["layout"]["center"][0]["id"] = "cogitator.clock"
            suite.config.parent.mkdir(parents=True)
            suite.config.write_text(json.dumps(applied))
            journal = {"before": before, "applied": applied, "catalog": [], "phase": "active"}
            suite.save(journal)
            fake_suite = dict(API["SUITE"], Suite=lambda: suite)
            def check_output(command, **kwargs):
                return json.dumps([{"id": "cogitator.clock", "clonedFrom": "omarchy.clock"}])
            with patch.dict(globals_, {"SUITE": fake_suite, "STATE": suite.state, "OPERATION": suite.state / "control-operation.json"}), \
                 patch("subprocess.run"), patch("subprocess.check_output", side_effect=check_output):
                API["install_control"]()
            rebased = json.loads(suite.journal.read_text())
            installed = suite.plugins / API["CONTROL"]
            self.assertTrue((installed / "manifest.json").is_file())
            self.assertFalse((installed / "manifest.json.in").exists())
            self.assertEqual(json.loads((installed / "manifest.json").read_text())["id"], "cogitator.control")
            for key in ("before", "applied"):
                self.assertEqual(rebased[key]["bar"]["layout"]["center"][0]["id"], "cogitator.control")
            self.assertEqual(rebased["before"]["bar"]["layout"]["center"][1]["id"], "omarchy.clock")
            self.assertEqual(json.loads(suite.config.read_text())["bar"]["layout"]["center"][0]["id"], "cogitator.control")


class ControllerInstallIntegrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.config = self.home / ".config/omarchy/shell.json"
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps({"version": 1, "plugins": [],
                                          "bar": {"layout": {"center": [{"id": "omarchy.clock"}]}}}))
        self.settings = self.home / ".config/cogitator-v2/cogitator.conf"
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text('# Operator preferences\nPALETTE="red"\nOTHER="preserve"\n')
        self.target = self.home / ".config/omarchy/plugins/cogitator.control"
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        ipc = bin_dir / "omarchy-shell"
        ipc.write_text('''#!/usr/bin/python3
import json, os, pathlib, sys
with pathlib.Path(os.environ["CONTROL_TEST_IPC_LOG"]).open("a") as file:
    file.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1:] == ["shell", "listPlugins"]:
    print(json.dumps([{"id": "omarchy.clock", "clonedFrom": ""}]))
elif sys.argv[1:] == ["shell", "rescanPlugins"]:
    print("ok")
else:
    raise SystemExit("Unexpected IPC in isolated installer test")
''')
        ipc.chmod(0o755)
        self.env = dict(os.environ, HOME=str(self.home),
                        XDG_CONFIG_HOME=str(self.home / ".config"),
                        XDG_STATE_HOME=str(self.home / ".local/state"),
                        CONTROL_TEST_IPC_LOG=str(self.home / "ipc.jsonl"),
                        PATH=str(bin_dir) + os.pathsep + os.environ["PATH"])

    def install(self):
        return subprocess.run(["/usr/bin/python3", str(ROOT / "scripts/control-backend.py"), "install"],
                              env=self.env, capture_output=True, text=True, timeout=15)

    @staticmethod
    def tree(directory):
        return {str(path.relative_to(directory)): (path.read_bytes(), path.stat().st_mode & 0o777)
                for path in directory.rglob("*") if path.is_file()}

    def test_upgrade_of_receipted_controller_keeps_settings_and_recovery_copy(self):
        first = self.install()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        # Represent a previous valid installation using an older presentation.
        panel = self.target / "Panel.qml"
        previous = panel.read_text().replace("COGITATOR CONTROL SANCTUM", "PREVIOUS CONTROL SANCTUM")
        panel.write_text(previous)
        marker = self.target / ".cogitator-control.json"
        receipt = json.loads(marker.read_text())
        receipt["files"]["Panel.qml"] = hashlib.sha256(panel.read_bytes()).hexdigest()
        marker.write_text(json.dumps(receipt))
        # User placement and unrelated preferences must survive the upgrade.
        config = json.loads(self.config.read_text())
        config["bar"]["layout"]["center"].remove({"id": "cogitator.control"})
        config["bar"]["layout"]["right"] = [{"id": "cogitator.control", "operatorNote": "keep"}]
        self.config.write_text(json.dumps(config, indent="\t") + "\n")
        before_config, before_settings = self.config.read_bytes(), self.settings.read_bytes()
        second = self.install()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(self.config.read_bytes(), before_config)
        self.assertEqual(self.settings.read_bytes(), before_settings)
        self.assertEqual(panel.read_bytes(), (ROOT / "control/Panel.qml").read_bytes())
        manifest = json.loads((self.target / "manifest.json").read_text())
        self.assertEqual(manifest["id"], "cogitator.control")
        self.assertFalse((self.target / "manifest.json.in").exists())
        backups = list((self.home / ".local/state/cogitator-v2/backups").glob("control-*/previous-plugin/Panel.qml"))
        self.assertEqual([path.read_text() for path in backups], [previous])
        # A subsequent unchanged install proves the new receipt is usable.
        third = self.install()
        self.assertEqual(third.returncode, 0, third.stdout + third.stderr)
        self.assertEqual(self.config.read_bytes(), before_config)
        self.assertEqual(self.settings.read_bytes(), before_settings)

    def test_edited_install_is_refused_without_changing_files_or_configuration(self):
        first = self.install()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        panel = self.target / "Panel.qml"
        panel.write_text(panel.read_text() + "\n// Operator's local customization\n")
        before = self.tree(self.home)
        refused = self.install()
        self.assertNotEqual(refused.returncode, 0)
        result = json.loads(refused.stdout)
        self.assertFalse(result["ok"])
        self.assertIn("local edits; preserved", result["message"])
        self.assertEqual(self.tree(self.home), before)


if __name__ == "__main__":
    unittest.main()
