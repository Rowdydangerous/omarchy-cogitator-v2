#!/usr/bin/env python3
"""Publish an entire theme in one Linux rename, never across filesystems."""
import argparse
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]
THEMES = Path.home() / ".config/omarchy/themes"
MARKER = ".cogitator-v2-installed"
RECEIPT = ".cogitator-theme.json"
PALETTES = ("green", "amber", "red", "industrial", "custom")


def inventory(folder):
    files = {}
    for path in folder.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Preserved theme with symlink: {path}")
        if path == folder / RECEIPT:
            continue
        key = str(path.relative_to(folder))
        if path.is_dir():
            files[key] = None
        elif path.is_file():
            files[key] = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            raise ValueError(f"Unexpected theme file: {path}")
    return files


def inspect_theme(target, candidate=None):
    if target.is_symlink() or not (target / MARKER).is_file():
        raise ValueError(f"Foreign theme preserved: {target}")
    receipt = target / RECEIPT
    if receipt.is_file() and not receipt.is_symlink():
        files = inventory(target)
        if json.loads(receipt.read_text()) == {"theme": target.name, "files": files}:
            return files
    elif candidate is not None and not receipt.exists() and inventory(target) == candidate:
        # Before hash receipts, only adopt byte-identical wrapper installs.
        return candidate
    raise ValueError(f"Edited or unverified theme preserved; move it aside before retrying: {target}")


def legacy_checkout(target):
    """The old green installer cloned this checkout and stamped its version."""
    if target.name != "cogitator-green" or not (target / ".git").is_dir():
        return False
    marker = target / MARKER
    if (target.is_symlink() or (target / ".git").is_symlink() or marker.is_symlink()
            or not marker.is_file() or marker.read_text().strip() != "0.3.0"):
        return False

    def git(*args):
        return subprocess.check_output(["git", "-C", target, *args], text=True).strip()

    return (git("remote", "get-url", "origin") in (ROOT.as_uri(), f"file://{ROOT}")
            and not git("status", "--porcelain", "--untracked-files=all"))


def stage_theme(stage, name, version, phosphor):
    if name == "custom":
        # The renderer writes relative to its own checkout. Give it a private
        # output tree so a failed render cannot reuse an old grid or dirty Git.
        with tempfile.TemporaryDirectory() as work:
            renderer = Path(work) / "palettes/render.py"
            renderer.parent.mkdir()
            shutil.copyfile(ROOT / "palettes/render.py", renderer)
            subprocess.run([sys.executable, renderer, "custom", "--phosphor", phosphor], check=True)
            shutil.copytree(Path(work) / "themes/cogitator-custom", stage, dirs_exist_ok=True)
    else:
        source = ROOT if name == "green" else ROOT / "themes" / f"cogitator-{name}"
        for file in ("colors.toml", "shell.toml", "icons.theme"):
            shutil.copy2(source / file, stage / file)
        shutil.copytree(source / "backgrounds", stage / "backgrounds", symlinks=True)
    for file in ("colors.toml", "shell.toml"):
        tomllib.loads((stage / file).read_text())
    if not (stage / f"backgrounds/cogitator-{name}-grid.png").stat().st_size:
        raise ValueError("Missing theme grid")
    (stage / MARKER).write_text(version + "\n")
    return inventory(stage)


def publish(name, version, phosphor):
    target = THEMES / f"cogitator-{name}"
    stage = Path(tempfile.mkdtemp(prefix=".cogitator-theme-", dir=THEMES))
    try:
        files = stage_theme(stage, name, version, phosphor)
        (stage / RECEIPT).write_text(json.dumps({"theme": target.name, "files": files}) + "\n")
        exists = target.exists() or target.is_symlink()
        legacy = exists and legacy_checkout(target)
        if exists and not legacy and inspect_theme(target, files) == files and (target / RECEIPT).is_file():
            return
        # RENAME_EXCHANGE leaves the verified old tree at the temporary path.
        # RENAME_NOREPLACE refuses a destination that appeared during staging.
        rename = ctypes.CDLL(None, use_errno=True).renameat2
        if rename(-100, os.fsencode(stage), -100, os.fsencode(target), 2 if exists else 1):
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), target)
        if legacy:
            print(f"Previous green checkout retained at {stage}", file=sys.stderr)
    finally:
        # Never clean up an exchanged Git checkout, even on interruption.
        if stage.exists() and not (stage / ".git").exists():
            shutil.rmtree(stage)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("install", "uninstall"))
    parser.add_argument("name", choices=PALETTES)
    parser.add_argument("version")
    parser.add_argument("phosphor", nargs="?", default="")
    args = parser.parse_args()
    THEMES.mkdir(parents=True, exist_ok=True)
    lock = os.open(THEMES, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "install":
            publish(args.name, args.version, args.phosphor)
        else:
            target = THEMES / f"cogitator-{args.name}"
            if target.exists() or target.is_symlink():
                try:
                    inspect_theme(target)
                except ValueError as error:
                    print(error, file=sys.stderr)
                    return
                subprocess.run(["omarchy", "theme", "remove", target.name], check=True)
    finally:
        os.close(lock)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Theme deployment failed: {error}")
