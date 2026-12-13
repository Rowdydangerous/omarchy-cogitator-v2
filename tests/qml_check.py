"""Compile generated host-scoped panels without invoking the type analyzer.

Qt 6.12 qmllint loops on even the stock network panel; Qt 5 silently fails
on several modern panels. Require a real Qt 6 compilation for every input.
"""
from pathlib import Path
import subprocess
import tempfile


def compile_qml(path):
    with tempfile.TemporaryDirectory() as work:
        output = Path(work) / "check.qmlc"
        subprocess.run(["/usr/lib/qt6/qmlcachegen", "-o", output, path],
                       check=True, timeout=15)
        if not output.is_file() or not output.stat().st_size:
            raise RuntimeError(f"Qt produced no compiled output for {path}")
