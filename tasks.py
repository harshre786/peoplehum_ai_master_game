"""Cross-platform task runner. The Makefile calls this, and Windows users without `make` can call it directly:

    python tasks.py setup | run | mock | test | eval | package
"""
from __future__ import annotations

import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
VPY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
STAMP = VENV / ".requirements-installed"

EXCLUDE_DIRS = {".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", "data", "logs", "dist"}
EXCLUDE_SUFFIXES = {".pyc", ".db", ".db-wal", ".db-shm", ".gguf", ".log", ".zip"}


def python() -> str:
    """Use the project venv, creating it and installing pinned requirements when needed."""
    req = ROOT / "requirements.txt"
    if os.getenv("NO_VENV"):
        return sys.executable
    if not STAMP.exists() or STAMP.stat().st_mtime < req.stat().st_mtime:
        if not VPY.exists():
            subprocess.check_call([sys.executable, "-m", "venv", str(VENV)])
        subprocess.check_call([str(VPY), "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", str(req)])
        STAMP.touch()
    return str(VPY)


def run(*args: str, env: dict | None = None) -> int:
    try:
        return subprocess.call([python(), *args], cwd=ROOT, env={**os.environ, **(env or {})})
    except KeyboardInterrupt:
        return 0


def package(name: str) -> int:
    """Zip the source (keeping .git if present) without secrets, venvs, caches, databases or logs."""
    out = ROOT / "dist" / f"{name}.zip"
    out.parent.mkdir(exist_ok=True)
    count = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for dirpath, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
            for f in files:
                p = Path(dirpath) / f
                rel = p.relative_to(ROOT)
                in_git = ".git" in rel.parts
                if not in_git and (p.suffix in EXCLUDE_SUFFIXES or (f.startswith(".env") and f != ".env.example")):
                    continue
                z.write(p, Path(name) / rel)
                count += 1
    size = out.stat().st_size / 1e6
    print(f"{out}  ({count} files, {size:.2f} MB)")
    if not (ROOT / ".git").exists():
        print("NOTE: no .git folder yet. The brief requires it: create your repository and commits before the final zip.")
    return 0 if size < 25 else 1


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    port, host = os.getenv("PORT", "8000"), os.getenv("HOST", "0.0.0.0")
    serve = ["-m", "uvicorn", "app.main:create_app", "--factory", "--host", host, "--port", port]
    if cmd == "setup":
        python()
        return 0
    if cmd == "run":
        print(f"Open http://localhost:{port}/")
        return run(*serve)
    if cmd == "mock":
        print(f"Mock mode. Open http://localhost:{port}/")
        return run(*serve, env={"MOCK_LLM": "1"})
    if cmd == "test":
        return run("-m", "pytest", "-q", env={"MOCK_LLM": "1"})
    if cmd == "eval":
        return run("eval/run_eval.py", *sys.argv[2:])
    if cmd == "package":
        return package(sys.argv[2] if len(sys.argv) > 2 else "firstname-lastname")
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
