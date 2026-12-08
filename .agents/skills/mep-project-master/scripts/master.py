"""MEP entry point for Claude, Codex or a terminal. Installs nothing and calls no cloud service.

When the current Python lacks the document libraries, the same command is handed to a local
Python that has them: MEP_PYTHON, ~/.mep-runtime/venv, or the runtime bundled with Codex.
"""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

NEEDED = ("openpyxl", "docx", "pdfplumber", "pypdf")


def _candidates():
    home = Path.home()
    if os.environ.get("MEP_PYTHON"):
        yield Path(os.environ["MEP_PYTHON"])
    for tail in ("Scripts/python.exe", "bin/python3", "bin/python"):
        yield home / ".mep-runtime/venv" / tail
    for base in sorted(home.glob(".cache/codex-runtimes/*/dependencies/python")):
        for tail in ("python.exe", "bin/python3", "bin/python"):
            yield base / tail


def _hand_over():
    """Exit code from a capable interpreter, or None to continue here."""
    missing = [name for name in NEEDED if importlib.util.find_spec(name) is None]
    if not missing or os.environ.get("MEP_HANDED_OVER"):
        return None
    for candidate in _candidates():
        if candidate.is_file() and subprocess.run([str(candidate), "-c", "import " + ",".join(NEEDED)], capture_output=True).returncode == 0:
            return subprocess.call([str(candidate), "-X", "utf8", "-B", os.path.abspath(__file__), *sys.argv[1:]],
                                   env={**os.environ, "MEP_HANDED_OVER": "1"})
    requirements = Path(__file__).resolve().parents[1] / "requirements.txt"
    print("This Python is missing: " + ", ".join(missing) + "\nPrepare a local runtime once (ask the user first):\n  " + sys.executable +
          " -m venv \"" + str(Path.home() / ".mep-runtime/venv") + "\"\n  then install with that venv's pip: -r \"" + str(requirements) + "\"", file=sys.stderr)
    return 3


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    code = _hand_over()
    if code is None:
        from master_project.cli import main
        code = main()
    raise SystemExit(code)
