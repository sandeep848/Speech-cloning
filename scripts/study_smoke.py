"""Exercise the built UI against a real temporary API and synthetic WAVs."""

import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from research.evaluate import evaluate
from research.generate import generate
from research.listening import invite, results
from research.prepare import prepare
from research.report import report


def main():
    if not (ROOT / "frontend/dist/index.html").exists():
        raise SystemExit("Build frontend first")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        source = base / "source"
        run = base / "research" / "sample"
        (source / "texts").mkdir(parents=True)
        for i in range(1, 6):
            (source / "texts" / f"S{i}.txt").write_text(
                f"Test Nummer {i}.", encoding="utf-8"
            )
        (source / "refs").mkdir()
        tone = 0.2 * np.sin(np.arange(24000) * np.pi * 2 * 180 / 24000)
        for suffix in ("5", "10", "15", "20"):
            sf.write(source / "refs" / f"ref_{suffix}s.wav", tone, 24000)
            (source / "refs" / f"ref_{suffix}s.txt").write_text("Test.")
        prepare(source, run, [2], consented=True)

        def synthetic(*args):
            return {"declared_revision": "synthetic"}, lambda *a: (tone, 24000)

        generate(run, "qwen3", "synthetic", limit=2, loader=synthetic)
        evaluate(run)
        report(run)
        listening = run.parent / "listening"
        invitations = invite(run, listening, 2, 1, 1, stage=2, consented=True)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        token = secrets.token_urlsafe(32)
        env = dict(
            os.environ,
            STUDIO_ENV="development",
            API_TOKEN=token,
            PRELOAD_MODELS="0",
            ENABLE_RESEARCH="1",
            ALLOW_INSECURE_LOCAL="0",
            COOKIE_SECURE="0",
            CORS_ORIGINS=origin,
            REFERENCE_DIR=str(source),
            RESEARCH_DIR=str(run.parent),
            VOICE_STUDIO_DATA=str(base / "studio"),
            WEB_CONCURRENCY="1",
            SESSION_TTL_SECONDS="3600",
            AUTO_EVALUATE="0",
        )
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "backend:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            cwd=ROOT / "backend",
            env=env,
        )
        try:
            client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("API failed to start")
                try:
                    with client.open(origin + "/api/health", timeout=1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise TimeoutError("API did not start")
            subprocess.run(
                ["node", "tests/study.cjs"],
                cwd=ROOT / "frontend",
                check=True,
                timeout=100,
                env=dict(
                    os.environ,
                    STUDY_TEST_ORIGIN=origin,
                    STUDY_TEST_TOKEN=token,
                    STUDY_TEST_CODES=json.dumps([e["code"] for e in invitations]),
                ),
            )
            if len(results(listening)[0]["ratings"]) != 2:
                raise RuntimeError("Listener ratings did not persist")
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == "__main__":
    main()
