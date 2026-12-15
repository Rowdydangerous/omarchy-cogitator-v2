#!/usr/bin/env python3
"""Fullscreen CRT behavior and service lifecycle without touching the desktop."""
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
API = runpy.run_path(str(ROOT / "scripts/crt-auto.py"))
SERVICE = runpy.run_path(str(ROOT / "scripts/crt-auto-service.py"))


class FakeCompositor:
    def __init__(self, shader):
        self.signature = "fixture"
        self.current = shader
        self.writes = []
        self.fail = False

    def shader(self):
        return self.current

    def set_shader(self, shader):
        self.writes.append(shader)
        if self.fail:
            return False
        self.current = shader
        return True


class SuspensionTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.shader = self.directory / "crt.frag"
        self.shader.write_text("fixture shader")
        self.receipt = self.directory / "runtime/suspension.json"
        self.compositor = FakeCompositor(str(self.shader))
        self.suspension = API["Suspension"](self.compositor, self.shader, self.receipt)

    def test_fullscreen_exit_and_toggle_off_restore_without_config_writes(self):
        self.assertTrue(self.suspension.reconcile(True))
        self.assertEqual(self.compositor.current, "")
        self.assertTrue(self.receipt.exists())
        self.assertTrue(self.suspension.reconcile(False))
        self.assertEqual(self.compositor.current, str(self.shader))
        self.assertFalse(self.receipt.exists())
        self.assertEqual(self.shader.read_text(), "fixture shader")

    def test_foreign_shader_never_suspended(self):
        self.compositor.current = "/operator/shader.frag"
        self.assertTrue(self.suspension.reconcile(True))
        self.assertEqual(self.compositor.writes, [])

    def test_new_user_shader_not_overwritten_on_exit(self):
        self.suspension.reconcile(True)
        self.compositor.current = "/operator/new.frag"
        self.assertTrue(self.suspension.reconcile(False))
        self.assertEqual(self.compositor.writes, [""])
        self.assertFalse(self.receipt.exists())

    def test_reload_while_fullscreen_reclears_owned_shader(self):
        self.suspension.reconcile(True)
        self.compositor.current = str(self.shader)
        self.assertTrue(self.suspension.reconcile(True))
        self.assertEqual(self.compositor.writes, ["", ""])
        self.suspension.reconcile(False)
        self.assertEqual(self.compositor.current, str(self.shader))

    def test_failed_clear_and_restore_retain_receipt_for_retry(self):
        self.compositor.fail = True
        self.assertFalse(self.suspension.reconcile(True))
        self.assertTrue(self.receipt.exists())
        self.compositor.fail = False
        self.assertTrue(self.suspension.reconcile(True))
        self.compositor.fail = True
        self.assertFalse(self.suspension.reconcile(False))
        self.assertTrue(self.receipt.exists())
        self.compositor.fail = False
        self.assertTrue(self.suspension.reconcile(False))
        self.assertFalse(self.receipt.exists())

    def test_worker_restart_recovers_pending_restoration(self):
        self.suspension.reconcile(True)
        restarted = API["Suspension"](self.compositor, self.shader, self.receipt)
        self.assertTrue(restarted.reconcile(False))
        self.assertEqual(self.compositor.current, str(self.shader))

    def test_receipt_precedes_clear_so_shutdown_can_restore(self):
        original = self.compositor.set_shader

        def clear(shader):
            self.assertTrue(self.receipt.exists())
            self.assertTrue(self.suspension.suspended)
            return original(shader)

        self.compositor.set_shader = clear
        self.suspension.reconcile(True)
        self.suspension.reconcile(False)

    def test_global_off_or_disengaged_never_reenables_shader(self):
        self.suspension.reconcile(True)
        self.assertTrue(self.suspension.reconcile(False, restore_allowed=False))
        self.assertEqual(self.compositor.current, "")
        self.assertFalse(self.receipt.exists())

    def test_unavailable_compositor_is_not_empty_shader(self):
        self.suspension.reconcile(True)
        self.compositor.current = None
        self.assertFalse(self.suspension.reconcile(False))
        self.assertTrue(self.receipt.exists())

    def test_retired_instance_does_not_keep_another_watcher_retrying(self):
        with patch.dict(API["restore_pending"].__globals__, {"RUNTIME": self.directory}), \
                patch("subprocess.run", side_effect=FileNotFoundError) as query, patch("time.sleep"):
            _, old = API["runtime_suspension"]("retired")
            old.remember()
            self.assertTrue(API["restore_pending"](exclude="active"))
            query.assert_not_called()
            self.assertTrue(old.receipt.exists())
            # Explicit recovery still reports an unreachable compositor.
            self.assertFalse(API["restore_pending"]())
            self.assertTrue(old.receipt.exists())

    def test_empty_shader_without_receipt_is_not_owned(self):
        self.compositor.current = ""
        self.suspension.reconcile(True)
        self.suspension.reconcile(False)
        self.assertEqual(self.compositor.writes, [])

    def test_shutdown_retries_and_reports_unresolved_restoration(self):
        self.suspension.receipt = self.directory / "cogitator-v2/crt-auto-test.json"
        self.suspension.reconcile(True)
        self.compositor.fail = True
        globals_ = API["restore_pending"].__globals__
        with patch.dict(globals_, {
                "RUNTIME": self.directory,
                "runtime_suspension": lambda signature=None: (self.compositor, self.suspension),
                "engaged": lambda: True, "read_settings": lambda: {"CRT_GLOBAL": True},
        }), patch("time.sleep"):
            self.assertFalse(API["restore_pending"]())
            self.assertTrue(self.suspension.receipt.exists())
            self.assertEqual(self.compositor.writes.count(str(self.shader)), 3)
            self.compositor.fail = False
            self.assertTrue(API["restore_pending"]())
            self.assertFalse(self.suspension.receipt.exists())


class DetectionTests(unittest.TestCase):
    def test_players_browsers_and_custom_classes(self):
        match = API["fullscreen_video"]
        self.assertTrue(match({"class": "MPV", "fullscreen": 2}))
        self.assertTrue(match({"initialClass": "firefox", "fullscreen": 2}))
        self.assertFalse(match({"class": "mpv", "fullscreen": 1}))
        self.assertFalse(match({"class": "terminal", "fullscreen": 2}))
        self.assertTrue(match({"class": "terminal", "fullscreen": 2}, "*"))
        self.assertTrue(match({"class": "custom", "fullscreen": 2}, " custom , other "))
        self.assertFalse(match({"class": "mpv", "fullscreen": 2}, "custom"))
        for window in (None, [], {"class": "mpv", "fullscreen": "bad"}):
            self.assertFalse(match(window))

    def test_instance_required_and_commands_explicitly_bound(self):
        with self.assertRaises(ValueError):
            API["Compositor"]("")
        compositor = API["Compositor"]("fixture-instance")
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0,
                   '{"str":"[[EMPTY]]"}', "")) as run:
            self.assertEqual(compositor.shader(), "")
            self.assertEqual(run.call_args.args[0][:4], ["hyprctl", "-i", "fixture-instance", "-j"])
        self.assertIn("fixture-instance", str(compositor.socket_path))

    def test_failed_shader_writes_not_reported_as_success(self):
        compositor = API["Compositor"]("fixture")
        for result in (subprocess.CompletedProcess([], 1, "", "failed"),
                       subprocess.CompletedProcess([], 0, "Lua error", "")):
            with patch("subprocess.run", return_value=result):
                self.assertFalse(compositor.set_shader(""))

    def test_settings_comments_and_reload_events(self):
        with tempfile.TemporaryDirectory() as directory:
            conf = Path(directory) / "settings.conf"
            conf.write_text('CRT_AUTO_VIDEO=true # enabled\nCRT_AUTO_VIDEO_CLASSES="mpv, custom"\n')
            with patch.dict(API["read_settings"].__globals__, {"CONF": conf}):
                values = API["read_settings"]()
            self.assertTrue(API["boolean"](values, "CRT_AUTO_VIDEO"))
            self.assertEqual(values["CRT_AUTO_VIDEO_CLASSES"], "mpv, custom")
        self.assertIn("configreloaded", API["RELEVANT_EVENTS"])


class ServiceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.config = self.home / "configuration with spaces"
        self.directory = self.config / "cogitator-v2"
        self.script = self.directory / "crt-auto.py"
        self.unit = self.config / "systemd/user/cogitator-crt-auto.service"
        self.receipt = self.directory / "crt-auto-service.json"
        self.calls = []
        globals_ = SERVICE["manage"].__globals__
        patcher = patch.dict(globals_, {
            "CONFIG": self.config, "STATE": self.home / "state", "DIRECTORY": self.directory,
            "SCRIPT": self.script, "UNIT_FILE": self.unit, "RECEIPT": self.receipt,
            "systemctl": lambda *args: self.calls.append(args),
            "restore_pending": lambda: True,
            "unit_active": lambda: False,
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_install_refresh_remove_and_unit_paths(self):
        SERVICE["manage"](True)
        self.assertIn(str(self.script), self.unit.read_text())
        self.assertNotIn("@SCRIPT@", self.unit.read_text())
        self.assertIn(("enable", "--now", SERVICE["UNIT"]), self.calls)
        self.calls.clear()
        SERVICE["manage"](True)
        self.assertEqual(self.calls[0], ("disable", "--now", SERVICE["UNIT"]))
        self.calls.clear()
        SERVICE["manage"](False)
        self.assertEqual(self.calls[0], ("disable", "--now", SERVICE["UNIT"]))
        for path in (self.script, self.unit, self.receipt):
            self.assertFalse(path.exists())

    def test_foreign_unit_preserved_before_any_service_command(self):
        self.unit.parent.mkdir(parents=True)
        self.unit.write_text("operator service")
        with self.assertRaises(RuntimeError):
            SERVICE["manage"](True)
        SERVICE["manage"](False)
        self.assertEqual(self.unit.read_text(), "operator service")
        self.assertEqual(self.calls, [])

    def test_edited_installed_script_preserved(self):
        SERVICE["manage"](True)
        self.script.write_text("operator changes")
        self.calls.clear()
        SERVICE["manage"](False)
        self.assertEqual(self.script.read_text(), "operator changes")
        self.assertEqual(self.calls, [])

    def test_interrupted_publication_can_resume(self):
        original = Path.replace

        def replace(path, target):
            if target == self.unit:
                raise OSError("simulated publication interruption")
            return original(path, target)

        with patch.object(Path, "replace", replace), self.assertRaises(OSError):
            SERVICE["manage"](True)
        self.assertTrue(self.script.exists())
        self.assertFalse(self.unit.exists())
        SERVICE["manage"](True)
        self.assertTrue(self.unit.exists())
        SERVICE["manage"](False)
        self.assertFalse(self.script.exists())

    def test_missing_service_removal_is_a_noop(self):
        SERVICE["manage"](False)
        self.assertEqual(self.calls, [])

    def test_missing_unit_file_still_stops_loaded_worker(self):
        SERVICE["manage"](True)
        self.unit.unlink()
        self.calls.clear()
        with patch.dict(SERVICE["manage"].__globals__, {"unit_active": lambda: True}):
            SERVICE["manage"](False)
        self.assertEqual(self.calls[0], ("stop", SERVICE["UNIT"]))
        self.assertFalse(self.script.exists())

    def test_failed_restoration_keeps_a_recovery_worker_and_owned_files(self):
        SERVICE["manage"](True)
        globals_ = SERVICE["manage"].__globals__
        self.calls.clear()
        with patch.dict(globals_, {"restore_pending": lambda: False}):
            SERVICE["manage"](False)
        self.assertIn(("start", SERVICE["UNIT"]), self.calls)
        self.assertTrue(self.script.exists())
        self.assertTrue(self.receipt.exists())
        SERVICE["manage"](False)
        self.assertFalse(self.script.exists())

    def test_wrapper_stops_watcher_before_disabling_or_reloading_crt(self):
        source = (ROOT / "scripts/cogitator").read_text()
        disable = source[source.index("_unit_disable() {"):source.index("cmd_status() {")]
        self.assertLess(disable.index("remove_crt_auto_service"), disable.index("remove_crt_snippet"))
        apply = source[source.index("cmd_settings_apply() {"):source.index("cmd_configure() {")]
        self.assertIn("CRT_AUTO_VIDEO|CRT_AUTO_VIDEO_CLASSES", apply)
        self.assertLess(apply.index("remove_crt_auto_service"), apply.index("ensure_crt_snippet"))

    def test_foreign_unit_does_not_block_wrapper_recovery(self):
        self.unit.parent.mkdir(parents=True)
        self.unit.write_text("operator service")
        env = dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.config),
                   XDG_STATE_HOME=str(self.home / "state"))
        result = subprocess.run(["bash", "-c", '''
source "$1/scripts/cogitator" --help >/dev/null
repair_menus_to_stock() { printf 'RECOVERY_REACHED\\n'; }
cmd_disable
''', "_", str(ROOT)], env=env, capture_output=True, text=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RECOVERY_REACHED", result.stdout)
        self.assertEqual(self.unit.read_text(), "operator service")


class WatcherIntegrationTests(unittest.TestCase):
    def test_event_reload_live_settings_and_sigterm_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            config, state, runtime = home / "config", home / "state", home / "runtime"
            settings = config / "cogitator-v2/cogitator.conf"
            shader = config / "cogitator-v2/crt.frag"
            settings.parent.mkdir(parents=True)
            shader.write_text("fixture")
            settings.write_text("CRT_GLOBAL=true\nCRT_AUTO_VIDEO=true\n")
            journal = state / "cogitator-v2/suite.json"
            journal.parent.mkdir(parents=True)
            journal.write_text('{"phase":"active"}')
            live = home / "live-shader"
            live.write_text(str(shader))
            calls = home / "calls"
            bin_dir = home / "bin"
            bin_dir.mkdir()
            command = bin_dir / "hyprctl"
            command.write_text('''#!/usr/bin/python3
import json, os, pathlib, sys
home = pathlib.Path(os.environ["CRT_FIXTURE"])
args = sys.argv[1:]
assert args[:2] == ["-i", "fixture"]
args = args[2:]
with (home / "calls").open("a") as file: file.write(json.dumps(args) + "\\n")
if args == ["-j", "getoption", "decoration:screen_shader"]:
    print(json.dumps({"str": (home / "live-shader").read_text() or "[[EMPTY]]"}))
elif args == ["-j", "activewindow"]:
    print(json.dumps({"class": "mpv", "fullscreen": 2}))
elif args[0] == "eval":
    value = args[1].split("screen_shader = ", 1)[1].rsplit(" } })", 1)[0]
    temporary = home / "live-shader.tmp"
    temporary.write_text(json.loads(value))
    temporary.replace(home / "live-shader")
    print("ok")
else:
    raise SystemExit("unexpected fixture command")
''')
            command.chmod(0o755)
            path = runtime / "hypr/fixture/.socket2.sock"
            path.parent.mkdir(parents=True)
            env = dict(os.environ, XDG_CONFIG_HOME=str(config), XDG_STATE_HOME=str(state),
                       XDG_RUNTIME_DIR=str(runtime), HYPRLAND_INSTANCE_SIGNATURE="fixture",
                       CRT_FIXTURE=str(home), PATH=str(bin_dir) + ":" + os.environ["PATH"])

            def wait_shader(value):
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    if live.read_text() == value:
                        return
                    if worker.poll() is not None:
                        self.fail(worker.communicate()[1])
                    time.sleep(0.02)
                self.fail(f"shader did not become {value!r}; calls: {calls.read_text()}")

            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(str(path))
                server.listen(1)
                server.settimeout(8)
                worker = subprocess.Popen(["python3", str(ROOT / "scripts/crt-auto.py")],
                                          env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                try:
                    connection, _ = server.accept()
                    with connection:
                        wait_shader("")
                        live.write_text(str(shader))
                        connection.sendall(b"configreloaded>>\n")
                        wait_shader("")
                        # This edit must apply even without any compositor event.
                        settings.write_text('CRT_GLOBAL=true\nCRT_AUTO_VIDEO=true\nCRT_AUTO_VIDEO_CLASSES="custom"\n')
                        wait_shader(str(shader))
                        settings.write_text('CRT_GLOBAL=true\nCRT_AUTO_VIDEO=true\nCRT_AUTO_VIDEO_CLASSES="mpv"\n')
                        wait_shader("")
                        worker.kill()
                        worker.communicate(timeout=5)
                        # Removal may originate in another compositor session.
                        recovery = subprocess.run(
                            ["python3", str(ROOT / "scripts/crt-auto.py"), "--restore"],
                            env=dict(env, HYPRLAND_INSTANCE_SIGNATURE="different-instance"),
                            capture_output=True, text=True, timeout=8)
                        self.assertEqual(recovery.returncode, 0, recovery.stderr + recovery.stdout)
                        self.assertEqual(live.read_text(), str(shader))
                    worker = subprocess.Popen(["python3", str(ROOT / "scripts/crt-auto.py")],
                                              env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    connection, _ = server.accept()
                    with connection:
                        wait_shader("")
                        worker.terminate()
                        _, stderr = worker.communicate(timeout=8)
                        self.assertEqual(worker.returncode, 0, stderr)
                        self.assertEqual(live.read_text(), str(shader))
                finally:
                    if worker.poll() is None:
                        worker.kill()
                        worker.communicate(timeout=5)


if __name__ == "__main__":
    unittest.main()
