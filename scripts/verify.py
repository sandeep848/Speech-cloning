"""One-command CPU checks for a clean checkout. Does not install TTS models."""

import argparse
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "frontend"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--backend-only",
        action="store_true",
        help="Skip Node, the build and browser tests",
    )
    parser.add_argument(
        "--no-install",
        action="store_true",
        help="Use current Python and installed frontend dependencies",
    )
    args = parser.parse_args()
    if sys.version_info < (3, 11):  # noqa: UP036
        parser.error("Use Python 3.11 or newer. CI uses Python 3.12.")
    env = os.environ.copy()
    # Ignore a developer's real API URL and credentials in test builds.
    env.update(
        VITE_API_URL="",
        GITHUB_PAGES_BASE="/",
        API_TOKEN="",
        ENABLE_RESEARCH="0",
        ALLOW_REFERENCE_UPLOAD="1",
        PRELOAD_MODELS="0",
        SESSION_TTL_SECONDS="3600",
        WEB_CONCURRENCY="1",
        MAX_PENDING_JOBS="12",
        PYTHON_DOTENV_DISABLED="1",
    )
    env.pop("PYTHONPATH", None)

    def run(*cmd, cwd=ROOT):
        print("+", *cmd, flush=True)
        subprocess.run(cmd, cwd=cwd, check=True, env=env)

    python = sys.executable
    if not args.no_install:
        target = ROOT / ".venv-tests"
        python = str(
            target / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        )
        if not Path(python).exists():
            venv.EnvBuilder(with_pip=True).create(target)
        run(python, "-m", "pip", "install", "-r", "backend/requirements-research.txt")
    run(python, "scripts/check_contracts.py")
    run(python, "scripts/check_structure.py")
    run(python, "scripts/research.py", "plan")
    run(python, "-m", "pytest", "backend/tests", "-q")
    if not args.backend_only:
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
        if not npm:
            parser.error("Install Node.js with npm, or use --backend-only")
        if not args.no_install:
            run(npm, "ci", "--no-audit", cwd=UI)
            if not env.get("CHROMIUM_EXECUTABLE"):
                run(npm, "exec", "--", "playwright", "install", "chromium", cwd=UI)
        run(npm, "run", "build", cwd=UI)
        run(npm, "run", "test:responsive", cwd=UI)
        run(python, "scripts/study_smoke.py")
    print(
        "Selected CPU checks passed. GPU generation and deployment require separate validation."
    )


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode) from error
