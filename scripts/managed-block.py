"""Edit a single Cogitator Lua block without re-encoding surrounding text."""

import os
from pathlib import Path
import re
import sys
import tempfile


MARKER = re.compile(rb"-- cogitator-v2-(crt|chamfer|super-space)-(begin|end)")


def locate(lines, begin):
    # Check the entire file: even a balanced pair can cross another block.
    seen = set()
    opened = None
    span = None
    for index, line in enumerate(lines):
        match = MARKER.search(line)
        if not match:
            continue
        name, edge = match.groups()
        if match.group() != line.rstrip(b"\r\n"):
            raise ValueError("partial marker")
        if edge == b"begin":
            if opened or name in seen:
                raise ValueError("nested or duplicate begin marker")
            opened, start = name, index
            seen.add(name)
        else:
            if opened != name:
                raise ValueError("unmatched end marker")
            if lines[start].rstrip(b"\r\n") == begin:
                span = start, index
            opened = None
    if opened:
        raise ValueError("missing end marker")
    return span


def write_unique(directory, prefix, content, mode):
    tmp = tempfile.NamedTemporaryFile(dir=directory, prefix=prefix, delete=False)
    try:
        with tmp:
            tmp.write(content)
            tmp.flush()
            os.fchmod(tmp.fileno(), mode)
        return Path(tmp.name)
    except OSError:
        Path(tmp.name).unlink(missing_ok=True)
        raise


def save(path, target, original, updated):
    # Stage beside the resolved target for atomic replacement; keep a real
    # copy of the original beside the user's config, even for a symlink.
    mode = target.stat().st_mode
    staged = write_unique(target.parent, ".cogitator-", updated, mode)
    try:
        write_unique(path.parent, path.name + ".bak.", original, mode)
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)


def ensure(lines, span, begin, desired):
    if not span:
        if lines and not lines[-1].endswith(b"\n"):
            lines.append(b"\n")
        lines.extend(desired)
        if not locate(lines, begin):
            raise ValueError("missing managed block")
        return

    # Preserve existing block contents except for these two owned upgrades.
    start, end = span
    if begin == b"-- cogitator-v2-chamfer-begin":
        rounding = re.compile(rb"rounding = [0-9]+")
        depth = rounding.search(b"".join(desired)).group()
        for index in range(start + 1, end):
            lines[index] = rounding.sub(depth, lines[index], count=1)
    elif begin == b"-- cogitator-v2-super-space-begin":
        route = b'o.rebind("SUPER + ALT + SPACE"'
        if not any(line.lstrip().startswith(route) for line in lines[start + 1:end]):
            lines.insert(end, next(line for line in desired if line.startswith(route)))


def edit(path, begin, action):
    target = path.resolve(strict=True)
    original = target.read_bytes()
    lines = original.splitlines(keepends=True)
    span = locate(lines, begin)
    if action == "ensure":
        ensure(lines, span, begin, sys.stdin.buffer.read().splitlines(keepends=True))
    elif action == "remove" and span:
        start, end = span
        del lines[start:end + 1]
    updated = b"".join(lines)
    if updated == original:
        return "unchanged"
    save(path, target, original, updated)
    return "changed"


if __name__ == "__main__":
    _, filename, marker, action = sys.argv
    try:
        print(edit(Path(filename), marker.encode(), action))
    except (OSError, ValueError) as error:
        sys.exit(f"Cannot edit managed block in {filename}: {error}; file preserved")
