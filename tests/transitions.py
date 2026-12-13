#!/usr/bin/env python3
"""Settings must not redeploy/restart; palette must not add a source refresh."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
API = runpy.run_path(str(ROOT / "scripts/control-backend.py"))


class TransitionTests(unittest.TestCase):
    def wrapper(self, home, commands):
        env = dict(os.environ, HOME=str(home), XDG_STATE_HOME=str(home / ".local/state"),
                   XDG_CONFIG_HOME=str(home / ".config"), COGITATOR_FOREGROUND="1")
        return subprocess.run(["bash", "-c", '''source "$1/scripts/cogitator" --help >/dev/null
omarchy() { echo "$*" >> "$HOME/native"; }
export -f omarchy
''' + commands, "_", str(ROOT)], env=env, capture_output=True, text=True, timeout=15)

    def test_failed_theme_query_stops_before_install(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            for query in ("return 1", "printf '  '", "echo partial; return 1"):
                result = self.wrapper(home, f'''
omarchy() {{ {query}; }}
cmd_install() {{ touch "$HOME/installed"; exit 1; }}
cmd_enable
''')
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((home / "installed").exists())

    def test_palette_refuses_foreign_and_edited_themes(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            theme = home / ".config/omarchy/themes/cogitator-amber"
            switch = '''
mkdir -p "$STATE_DIR"
echo '{}' > "$SNAPSHOT"
set_conf() { :; }
prepare_config() { :; }
cmd_palette amber
'''
            theme.mkdir(parents=True)
            art = theme / "personal.png"
            art.write_bytes(b"user artwork")
            self.assertNotEqual(self.wrapper(home, switch).returncode, 0)
            self.assertEqual(art.read_bytes(), b"user artwork")
            self.assertFalse((home / "native").exists())
            art.unlink()
            theme.rmdir()
            result = self.wrapper(home, switch)
            self.assertEqual(result.returncode, 0, result.stderr)
            (theme / "colors.toml").write_text("# my theme")
            self.assertNotEqual(self.wrapper(home, switch).returncode, 0)
            self.assertEqual((theme / "colors.toml").read_text(), "# my theme")
            (home / "native").unlink()
            result = self.wrapper(home, 'python3 "$SOURCE_DIR/scripts/theme-install.py" uninstall amber "$VERSION"')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((home / "native").exists())

    def test_failed_custom_render_preserves_last_complete_theme(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            render = 'python3 "$SOURCE_DIR/scripts/theme-install.py" install custom "$VERSION" '
            result = self.wrapper(home, render + "'#12ff34'")
            self.assertEqual(result.returncode, 0, result.stderr)
            theme = home / ".config/omarchy/themes/cogitator-custom"
            grid = theme / "backgrounds/cogitator-custom-grid.png"
            before = grid.read_bytes()
            self.assertNotEqual(self.wrapper(home, render + "invalid").returncode, 0)
            self.assertEqual(grid.read_bytes(), before)
            result = self.wrapper(home, render + "'#ee2211'")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotEqual(grid.read_bytes(), before)
            self.assertEqual(list(theme.parent.iterdir()), [theme])

    def test_pristine_legacy_green_checkout_is_retained_during_migration(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            target = home / ".config/omarchy/themes/cogitator-green"
            subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(ROOT), target], check=True, timeout=30)
            subprocess.run(["git", "-C", target, "remote", "set-url", "origin", ROOT.as_uri()], check=True)
            (target / ".cogitator-v2-installed").write_text("0.3.0\n")
            install = 'python3 "$SOURCE_DIR/scripts/theme-install.py" install green "$VERSION"'
            edit = target / "colors.toml"
            original = edit.read_bytes()
            edit.write_text("# operator changes")
            self.assertNotEqual(self.wrapper(home, install).returncode, 0)
            self.assertEqual(edit.read_text(), "# operator changes")
            edit.write_bytes(original)
            result = self.wrapper(home, install)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((target / ".cogitator-theme.json").is_file())
            self.assertEqual(len(list(target.parent.glob(".cogitator-*/.git"))), 1)

    def test_custom_color_refresh_updates_only_the_generated_grid(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            config = home / ".config/cogitator-v2/cogitator.conf"
            config.parent.mkdir(parents=True)
            current = home / ".local/state/omarchy/current"
            current.mkdir(parents=True)
            cmd = '''
mkdir -p "$STATE_DIR"
echo '{}' > "$SNAPSHOT"
prepare_config() { :; }
cmd_palette custom
'''
            palette = 'PALETTE="custom"  # operator comment\n'
            config.write_text(palette + 'CUSTOM_PHOSPHOR="#00ff00"\n')
            result = self.wrapper(home, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            grid = home / ".config/omarchy/themes/cogitator-custom/backgrounds/cogitator-custom-grid.png"
            (current / "theme.name").write_text("cogitator-custom")
            (current / "background").symlink_to(grid)
            config.write_text(palette + 'CUSTOM_PHOSPHOR="#ff00ff"\n')
            (home / "native").unlink()
            result = self.wrapper(home, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("palette-backgrounds", (home / "native").read_text())
            self.assertTrue(config.read_text().startswith(palette))

    def test_failed_cleanup_keeps_restore_snapshot_for_retry(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            snapshot = home / "snapshot"
            snapshot.write_text("{}")
            for failure in ("remove_crt_snippet", "remove_window_chamfer", "set_background_if_changed"):
                result = self.wrapper(home, f'''
remove_crt_auto_service() {{ :; }}
restore_herald() {{ :; }}
restore_menu_overlay() {{ :; }}
{failure}() {{ return 1; }}
_unit_disable "$HOME/plugin" "$HOME/theme" stock wallpaper "$HOME/snapshot"
''')
                self.assertNotEqual(result.returncode, 0, failure)
                self.assertTrue(snapshot.exists())

    def test_exact_native_github_coordinator_is_recognized_without_marker(self):
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            (work / ".config/omarchy/plugins/cogitator-rite/.git").mkdir(parents=True)
            script = '''source "$1/scripts/cogitator" --help >/dev/null
git() { printf https://github.com/Rowdydangerous/omarchy-cogitator-v2.git; }
owned_by_us "$PLUGIN_DST"
echo native-recognized
git() { printf https://example.invalid/foreign.git; }
if owned_by_us "$PLUGIN_DST"; then exit 1; fi
echo foreign-preserved
'''
            env = dict(__import__("os").environ, HOME=str(work))
            result = subprocess.check_output(["bash", "-c", script, "_", str(ROOT)], env=env, text=True)
            self.assertEqual(result.splitlines(), ["native-recognized", "foreign-preserved"])

    def test_update_worker_runs_updater_without_requeueing_itself(self):
        globals_ = API["worker"].__globals__
        with tempfile.TemporaryDirectory() as work:
            operation = Path(work) / "operation.json"
            with patch.dict(globals_, {"OPERATION": operation}), patch("subprocess.run") as run:
                API["worker"]("update", {})
                self.assertEqual(run.call_count, 1)
                self.assertEqual(Path(run.call_args.args[0][1]).name, "update-source.py")
                self.assertEqual(run.call_args.kwargs["env"]["COGITATOR_FOREGROUND"], "1")
                self.assertEqual(json.loads(operation.read_text())["phase"], "completed")

    def test_disabled_effects_are_successful_noops_under_errexit(self):
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            config = work / ".config/hypr/looknfeel.lua"
            config.parent.mkdir(parents=True)
            config.write_text("-- user configuration\n")
            script = '''source "$1/scripts/cogitator" --help >/dev/null
conf_value() { printf false; }
hyprctl() { echo unexpected-reload; return 1; }
ensure_crt_snippet
ensure_window_chamfer
echo effects-disabled-ok
'''
            env = dict(__import__("os").environ, HOME=str(work))
            result = subprocess.check_output(["bash", "-c", script, "_", str(ROOT)], env=env, text=True)
            self.assertEqual(result.strip(), "effects-disabled-ok")
            self.assertEqual(config.read_text(), "-- user configuration\n")

    def test_enable_selects_suite_without_separate_core_enable_or_quit(self):
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            (work / ".config/omarchy/plugins/cogitator-rite/.git").mkdir(parents=True)
            (work / ".config/omarchy/plugins/cogitator-rite/.cogitator-v2-installed").write_text("owned")
            (work / ".config/omarchy/themes").mkdir(parents=True)
            script = '''source "$1/scripts/cogitator" --help >/dev/null
omarchy-shell() { printf '[{"id":"cogitator-rite"}]'; }
omarchy() { printf 'native:%s\n' "$*"; }
git() { mkdir -p "$HOME/.config/omarchy/themes/cogitator-green"; }
conf_value() { printf green; }
stamp_owned_install() { :; }
set_background_if_changed() { :; }
python3() { printf 'suite:%s\n' "${@: -1}"; }
_unit_enable
'''
            env = dict(__import__("os").environ, HOME=str(work))
            result = subprocess.check_output(["bash", "-c", script, "_", str(ROOT)], env=env, text=True)
            self.assertIn("suite:enable", result)
            self.assertNotIn("native:plugin enable", result)
            self.assertNotIn("native:restart shell", result)
            (work / ".config/omarchy/plugins/cogitator-rite/.cogitator-runtime.json").write_text("{}")
            result = subprocess.check_output(["bash", "-c", script, "_", str(ROOT)], env=env, text=True)
            self.assertIn("suite:enable", result)
            self.assertNotIn("native:plugin update", result)

    def test_ui_worker_uses_live_settings_command(self):
        globals_ = API["worker"].__globals__
        with tempfile.TemporaryDirectory() as work:
            operation = Path(work) / "operation.json"
            conf = Path(work) / "config.conf"
            conf.write_text('PALETTE="amber"\n')
            with patch.dict(globals_, {"OPERATION": operation, "CONF": conf}), patch("subprocess.run") as run:
                API["worker"]("apply", {"paletteChanged": False, "changed": ["TEXT_STREAMING"]})
                self.assertEqual(run.call_args.args[0][1:], ["settings-apply", "TEXT_STREAMING"])
                self.assertEqual(run.call_count, 1)
                self.assertEqual(json.loads(operation.read_text())["phase"], "completed")
                run.reset_mock()
                API["worker"]("apply", {"paletteChanged": True, "changed": ["PALETTE", "CRT_INTENSITY"]})
                self.assertEqual([call.args[0][1] for call in run.call_args_list], ["palette", "settings-apply"])

    def test_ordinary_settings_touch_only_config(self):
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            (work / ".local/state/cogitator-v2").mkdir(parents=True)
            (work / ".local/state/cogitator-v2/snapshot.json").write_text("{}")
            script = '''source "$1/scripts/cogitator" --help >/dev/null
render_config_json() { printf 'config\n'; }
render_crt_frag() { printf 'shader\n'; }
ensure_crt_snippet() { printf 'crt\n'; }
ensure_window_chamfer() { printf 'corners\n'; }
omarchy() { printf 'unexpected-shell-command\n'; return 1; }
cmd_settings_apply TEXT_STREAMING
'''
            env = dict(__import__("os").environ, HOME=str(work), XDG_STATE_HOME=str(work / ".local/state"))
            result = subprocess.check_output(["bash", "-c", script, "_", str(ROOT)], env=env, text=True)
            self.assertEqual(result.splitlines(), ["config", "Settings applied live; shell kept running."])
            result = subprocess.check_output(["bash", "-c", script.replace("cmd_settings_apply TEXT_STREAMING", "cmd_settings_apply CRT_INTENSITY WINDOW_CORNER"), "_", str(ROOT)], env=env, text=True)
            self.assertEqual(result.splitlines(), ["config", "shader", "crt", "corners", "Settings applied live; shell kept running."])


if __name__ == "__main__":
    unittest.main()
