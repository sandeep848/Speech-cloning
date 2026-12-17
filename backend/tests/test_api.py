import os
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path
from fastapi.testclient import TestClient

backend_dir = Path(__file__).resolve().parents[1]
project_root = Path(__file__).resolve().parents[2]
os.environ["VOICE_STUDIO_DATA"] = tempfile.mkdtemp(prefix="studio-test-")
os.environ["PRELOAD_MODELS"] = "0"
os.environ["STUDIO_ENV"] = "development"
os.environ["ALLOW_INSECURE_LOCAL"] = "1"
os.environ["API_TOKEN"] = ""
os.environ["COOKIE_SECURE"] = "0"
os.environ["REFERENCE_DIR"] = tempfile.mkdtemp(prefix="studio-reference-")
with wave.open(str(Path(os.environ["REFERENCE_DIR"]) / "reference.wav"), "wb") as sample:
    sample.setnchannels(1)
    sample.setsampwidth(2)
    sample.setframerate(24000)
    sample.writeframes(bytes(48000))
sys.path.insert(0, str(project_root))
sys.path.insert(0, str(backend_dir))

import backend
import direct_inference


def test_health_reference_models():
    with TestClient(backend.app) as api:
        assert api.get("/api/health").status_code == 200
        profile = api.get("/api/reference-profile")
        assert profile.status_code == 200
        assert profile.json()["reference"] is not None
        assert "transcript" not in profile.json()
        models = api.get("/api/models")
        assert models.status_code == 200
        assert len(models.json()) == 3


def test_generation_validation_and_missing_metric():
    with TestClient(backend.app) as api:
        assert (
            api.post(
                "/api/generations", json={"text": "Hello", "models": ["not-a-model"]}
            ).status_code
            == 422
        )
        assert api.get("/api/evaluations/not-real").status_code == 404
        assert api.post("/api/evaluations/not-real").status_code == 404


def test_audio_range_and_reference_stability():
    with TestClient(backend.app) as api:
        ref = api.get("/api/reference-profile").json()["reference"]["id"]
        r = api.get(f"/api/references/{ref}/audio", headers={"Range": "bytes=0-127"})
        assert r.status_code == 206
        assert len(r.content) == 128


def test_evaluation_saved_and_deduplicated(monkeypatch):
    with TestClient(backend.app) as api:
        reference = api.get("/api/reference-profile").json()["reference"]["id"]
        batch = "test-batch"
        job = "test-job"
        output = Path(os.environ["VOICE_STUDIO_DATA"]) / "audio" / "test-result.wav"
        with wave.open(str(output), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(bytes(24000 * 2))
        with backend.db() as c:
            c.execute(
                "INSERT INTO batches VALUES (?,?,?,?)",
                (batch, "Das ist ein Test.", reference, time.time()),
            )
            c.execute(
                "INSERT INTO jobs (id,batch_id,model_id,status,output,created,updated,cache_key,runtime_seconds) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    job,
                    batch,
                    "qwen3",
                    "complete",
                    str(output),
                    time.time(),
                    time.time(),
                    "test",
                    2.5,
                ),
            )

        class FakeEvaluator:
            errors = {}

            def evaluate(self, output, reference, text, elapsed):
                assert elapsed == 2.5
                return [
                    ("duration_s", 1.0, "wav"),
                    ("latency_s", elapsed, "clock"),
                    ("rtf", 2.5, "clock"),
                    ("wer", 0.0, "whisper+jiwer"),
                    ("cer", 0.0, "whisper+jiwer"),
                    ("ecapa_similarity", 0.92, "speechbrain-ecapa"),
                    ("scoreq", 4.1, "scoreq"),
                ]

        monkeypatch.setattr(backend, "_evaluator", FakeEvaluator())
        assert backend.schedule_evaluation(job) in ("scheduled", "running")
        for _ in range(40):
            result = api.get("/api/evaluations/" + job).json()
            if result["status"] == "completed":
                break
            time.sleep(0.03)
        assert result["status"] == "completed", result
        assert len(result["metrics"]) == 7
        assert api.post("/api/evaluations/" + job).json()["status"] == "completed"


def test_root_removed_routes_and_validation():
    with TestClient(backend.app) as api:
        assert api.get("/").status_code == 200
        assert (
            api.post(
                "/api/generations", json={"text": "   ", "models": ["qwen3"]}
            ).status_code
            == 422
        )
        assert api.patch("/api/workspace", json={"active": ["bad"]}).status_code == 422


def test_auth_cookie_audio_and_cors(monkeypatch):
    monkeypatch.setenv("API_TOKEN", "test-secret")
    with TestClient(backend.app) as api:
        assert api.get("/api/health").status_code == 200
        assert api.get("/api/models").status_code == 401
        assert (
            api.options(
                "/api/models",
                headers={
                    "Origin": "http://localhost:5173",
                    "Access-Control-Request-Method": "GET",
                },
            ).status_code
            == 200
        )
        assert api.post("/api/session", json={"token": "bad"}).status_code == 401
        assert (
            api.post(
                "/api/session",
                json={"token": "test-secret"},
                headers={"Origin": "https://untrusted.test"},
            ).status_code
            == 403
        )
        login = api.post("/api/session", json={"token": "test-secret"})
        assert login.status_code == 200
        assert "httponly" in login.headers["set-cookie"].lower()
        ref = api.get("/api/reference-profile").json()["reference"]["id"]
        assert (
            api.get(
                "/api/references/" + ref + "/audio", headers={"Range": "bytes=0-127"}
            ).status_code
            == 206
        )
        assert api.delete("/api/session").status_code == 200
        assert api.get("/api/models").status_code == 401
        assert (
            api.get(
                "/api/models", headers={"Authorization": "Bearer test-secret"}
            ).status_code
            == 200
        )


def test_parallel_models_and_cache(monkeypatch):
    monkeypatch.setenv("PARALLEL_INFERENCE", "1")
    monkeypatch.setenv("AUTO_EVALUATE", "0")
    monkeypatch.setattr(
        direct_inference,
        "model_availability",
        lambda model: {"configured": True, "ready": True},
    )
    barrier = threading.Barrier(3, timeout=3)
    calls = []

    def synthesize(model, text, reference, transcript, output):
        calls.append(model)
        barrier.wait()
        with wave.open(str(output), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(bytes(4800))

    monkeypatch.setattr(direct_inference, "generate_audio", synthesize)
    with TestClient(backend.app) as api:
        payload = {
            "text": "Concurrent synthesis regression",
            "models": list(backend.MODEL_IDS),
        }
        result = api.post("/api/generations", json=payload)
        assert result.status_code == 202, result.text
        for _ in range(100):
            jobs = api.get("/api/generations/" + result.json()["id"]).json()["jobs"]
            if all(j["status"] not in ("pending", "running") for j in jobs):
                break
            time.sleep(0.02)
        assert all(j["status"] == "complete" for j in jobs), jobs
        assert len(calls) == 3
        assert all(j["runtime_seconds"] >= 0 for j in jobs)
        cached = api.post("/api/generations", json=payload).json()
        assert all(j["cached"] for j in cached["jobs"])
        assert len(calls) == 3


def test_missing_model_is_actionable(monkeypatch):
    monkeypatch.setattr(
        direct_inference,
        "model_availability",
        lambda model: {"configured": False, "detail": "Install the required package"},
    )
    with TestClient(backend.app) as api:
        result = api.post(
            "/api/generations", json={"text": "Hello", "models": ["xtts-v2"]}
        )
        assert result.status_code == 503
        assert "Install" in result.json()["detail"]


def test_evaluator_init_errors_persist(monkeypatch, tmp_path):
    import evaluator

    monkeypatch.setenv("ENABLE_WHISPER", "0")
    monkeypatch.setenv("ENABLE_ECAPA", "0")
    monkeypatch.setenv("ENABLE_SCOREQ", "0")
    monkeypatch.setenv("ENABLE_DNSMOS", "0")
    engine = evaluator.Evaluator()
    engine.initialization_errors = {"ecapa": "Checkpoint unavailable"}
    path = tmp_path / "sample.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(bytes(48000))
    for _ in range(2):
        measured = engine.evaluate(str(path), str(path), "Hello", 2)
        assert engine.errors == {"ecapa": "Checkpoint unavailable"}
        assert ("rtf", 2.0, "clock") in measured
        engine.errors.clear()


def test_batch_trials_bypass_cache_and_track_children(monkeypatch):
    calls = []

    async def fake_generate(request):
        calls.append(request)
        return {"id": "trial-" + str(len(calls)), "jobs": []}

    monkeypatch.setattr(backend, "generate", fake_generate)
    monkeypatch.setattr(backend, "_batch_generations", lambda batch_id: ["tracked"])
    with TestClient(backend.app) as api:
        reference = api.get("/api/reference-profile").json()["reference"]["id"]
        result = api.post(
            "/api/batches",
            json={
                "reference_id": reference,
                "models": ["qwen3"],
                "texts": ["Trial"],
                "repetitions": 2,
            },
        )
        assert result.status_code == 202, result.text
        assert len(calls) == 2 and all(not request.use_cache for request in calls)
        with backend.db() as c:
            children = c.execute(
                "SELECT generation_id FROM batch_generations WHERE batch_id=?",
                (result.json()["id"],),
            ).fetchall()
        assert len(children) == 2
        assert api.get("/api/batches/" + result.json()["id"]).json()["generations"] == [
            "tracked"
        ]


def test_auth_failure_includes_cors_headers(monkeypatch):
    monkeypatch.setenv("API_TOKEN", "test-secret")
    origin = backend.ORIGINS[0]
    with TestClient(backend.app) as api:
        for path in ("/api/models", "/api/reference-profile"):
            response = api.get(path, headers={"Origin": origin})
            assert response.status_code == 401
            assert response.json() == {"detail": "Unauthorized"}
            assert response.headers["access-control-allow-origin"] == origin
            assert response.headers["access-control-allow-credentials"] == "true"
        blocked = api.get("/api/models", headers={"Origin": "https://untrusted.test"})
        assert blocked.status_code == 401
        assert "access-control-allow-origin" not in blocked.headers


def test_https_cross_site_login_cookie(monkeypatch):
    monkeypatch.setenv("API_TOKEN", "test-secret")
    monkeypatch.setenv("COOKIE_SECURE", "1")
    origin = backend.ORIGINS[0]
    with TestClient(backend.app, base_url="https://backend.test") as api:
        response = api.post(
            "/api/session", json={"token": "test-secret"}, headers={"Origin": origin}
        )
        assert response.status_code == 200
        cookie = response.headers["set-cookie"].lower()
        assert "secure" in cookie and "httponly" in cookie
        assert "samesite=none" in cookie
        assert api.get("/api/models", headers={"Origin": origin}).status_code == 200


def test_local_http_login_cookie_remains_usable(monkeypatch):
    monkeypatch.setenv("API_TOKEN", "test-secret")
    monkeypatch.setenv("COOKIE_SECURE", "0")
    with TestClient(backend.app) as api:
        response = api.post("/api/session", json={"token": "test-secret"})
        assert response.status_code == 200
        cookie = response.headers["set-cookie"].lower()
        assert "samesite=lax" in cookie
        assert "; secure" not in cookie
        assert api.get("/api/models").status_code == 200


def test_upload_is_bounded_and_invalid_audio_is_safe():
    with TestClient(backend.app) as api:
        oversized = api.post('/api/references/upload', files={
            'file': ('large.wav', bytes(16 * 1024 * 1024 + 1), 'audio/wav')})
        assert oversized.status_code == 413
        malformed = api.post('/api/references/upload', files={
            'file': ('bad.wav', bytes(100), 'audio/wav')})
        assert malformed.status_code == 400
        assert malformed.json() == {'detail': 'Invalid PCM WAV file'}
        long_text = api.post('/api/references/upload',
            data={'transcript': 'x' * 4001},
            files={'file': ('test.wav', bytes(100), 'audio/wav')})
        assert long_text.status_code == 422


def test_production_rejects_unsafe_configuration(monkeypatch):
    import pytest
    monkeypatch.setenv('STUDIO_ENV', 'production')
    monkeypatch.setenv('API_TOKEN', 'short')
    with pytest.raises(RuntimeError, match='API_TOKEN'):
        with TestClient(backend.app):
            pass
    monkeypatch.setenv('API_TOKEN', 'x' * 32)
    monkeypatch.setenv('COOKIE_SECURE', '0')
    with pytest.raises(RuntimeError, match='COOKIE_SECURE'):
        with TestClient(backend.app):
            pass


def test_logout_cookie_cannot_be_replayed(monkeypatch):
    monkeypatch.setenv('API_TOKEN', 'logout-secret')
    with TestClient(backend.app) as api:
        assert api.post('/api/session', json={'token': 'logout-secret'}).status_code == 200
        stolen = api.cookies.get('studio_session')
        assert api.delete('/api/session').status_code == 200
        api.cookies.set('studio_session', stolen)
        assert api.get('/api/models').status_code == 401


def test_idempotency_replays_and_rejects_changed_payload(monkeypatch):
    monkeypatch.setenv('AUTO_EVALUATE', '0')
    monkeypatch.setattr(direct_inference, 'model_availability', lambda model: {'configured': True})
    def synthesize(model, text, reference, transcript, output):
        with wave.open(str(output), 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(bytes(4800))
    monkeypatch.setattr(direct_inference, 'generate_audio', synthesize)
    with TestClient(backend.app) as api:
        headers = {'Idempotency-Key': 'regression-unique-1'}
        payload = {'text': 'Idempotency regression', 'models': ['qwen3']}
        first = api.post('/api/generations', json=payload, headers=headers)
        assert first.status_code == 202
        replay = api.post('/api/generations', json=payload, headers=headers)
        assert replay.status_code == 202
        assert replay.json() == first.json()
        changed = api.post('/api/generations', json={**payload, 'text': 'different'}, headers=headers)
        assert changed.status_code == 409
        with backend.db() as c:
            assert c.execute('SELECT count(*) FROM batches WHERE id=?', (first.json()['id'],)).fetchone()[0] == 1


def test_transient_inference_retries_are_bounded(monkeypatch):
    monkeypatch.setenv('AUTO_EVALUATE', '0')
    monkeypatch.setattr(direct_inference, 'model_availability', lambda model: {'configured': True})
    calls = []
    def synthesize(*args):
        calls.append(1)
        raise TimeoutError('private internal hostname must not be exposed')
    monkeypatch.setattr(direct_inference, 'generate_audio', synthesize)
    with TestClient(backend.app) as api:
        response = api.post('/api/generations', json={'text': 'Transient retry regression', 'models': ['qwen3'], 'use_cache': False})
        assert response.status_code == 202
        for _ in range(150):
            jobs = api.get('/api/generations/' + response.json()['id']).json()['jobs']
            if jobs[0]['status'] == 'failed':
                break
            time.sleep(.02)
        assert jobs[0]['status'] == 'failed'
        assert len(calls) == 3
        assert 'hostname' not in jobs[0]['error']
        with backend.db() as c:
            assert c.execute('SELECT attempts FROM job_inputs WHERE job_id=?', (jobs[0]['id'],)).fetchone()[0] == 3


def test_pending_cancellation_does_not_interrupt_running_audio(monkeypatch):
    monkeypatch.setenv('AUTO_EVALUATE', '0')
    monkeypatch.setattr(direct_inference, 'model_availability', lambda model: {'configured': True})
    entered, release = threading.Event(), threading.Event()
    def synthesize(model, text, reference, transcript, output):
        entered.set()
        assert release.wait(3)
        with wave.open(str(output), 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(bytes(4800))
    monkeypatch.setattr(direct_inference, 'generate_audio', synthesize)
    with TestClient(backend.app) as api:
        try:
            first = api.post('/api/generations', json={'text': 'Running cancellation test', 'models': ['qwen3']}).json()
            assert entered.wait(2)
            second = api.post('/api/generations', json={'text': 'Queued cancellation test', 'models': ['qwen3']}).json()
            result = api.post('/api/generations/' + second['id'] + '/cancel')
            assert result.status_code == 200
            assert result.json()['cancelled'] == [second['jobs'][0]['id']]
            assert api.get('/api/generations/' + second['id']).json()['jobs'][0]['status'] == 'cancelled'
            running = api.post('/api/generations/' + first['id'] + '/cancel').json()
            assert running['running'] == [first['jobs'][0]['id']]
        finally:
            release.set()


def test_readiness_requires_loaded_models_not_only_imports(monkeypatch):
    with TestClient(backend.app) as api:
        monkeypatch.setattr(direct_inference, 'model_availability', lambda model: {'configured': True, 'loaded': False})
        assert api.get('/api/ready').status_code == 503
        monkeypatch.setattr(direct_inference, 'model_availability', lambda model: {'configured': True, 'loaded': True})
        assert api.get('/api/ready').status_code == 200


def test_evaluation_reads_a_consistent_snapshot(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import contextmanager

    database = tmp_path / "snapshot.sqlite3"
    with backend.db() as source, sqlite3.connect(database) as target:
        source.backup(target)
        target.execute("PRAGMA journal_mode=WAL")
    monkeypatch.setattr(backend, "DB", database)
    connect = backend.db
    with connect() as db:
        db.execute("INSERT INTO jobs (id,status) VALUES ('snapshot','complete')")
        db.execute("INSERT INTO evaluation_runs (job_id,status) VALUES ('snapshot','running')")

    @contextmanager
    def interleaved_db():
        with connect() as reader:
            def finish_evaluation(statement):
                if statement.startswith("SELECT status,error FROM evaluation_runs"):
                    with connect() as writer:
                        writer.execute("INSERT INTO metrics VALUES ('snapshot','wer',0,'test')")
                        writer.execute("UPDATE evaluation_runs SET status='completed' WHERE job_id='snapshot'")

            reader.set_trace_callback(finish_evaluation)
            yield reader

    monkeypatch.setattr(backend, "db", interleaved_db)
    first = backend.evaluations("snapshot")
    assert first["status"] == "running" and first["metrics"] == []
    monkeypatch.setattr(backend, "db", connect)
    completed = backend.evaluations("snapshot")
    assert completed["status"] == "completed"
    assert completed["metrics"] == [{"name": "wer", "value": 0.0, "evaluator": "test"}]


def test_length_preview_keeps_original_when_it_cannot_preserve_audio(tmp_path):
    first, second = tmp_path / "first.wav", tmp_path / "second.wav"
    first_pcm, second_pcm = b"\x02\x00" * 8000, b"\x03\x00" * 24000
    for path, pcm in ((first, first_pcm), (second, second_pcm)):
        with wave.open(str(path), "wb") as audio:
            audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            audio.writeframes(pcm)
    with TestClient(backend.app) as api:
        with backend.db() as db:
            db.executemany(
                "INSERT INTO jobs (id,batch_id,status,output) VALUES (?, ?, ?, ?)",
                [("preview-a", "preview", "complete", str(first)),
                 ("preview-b", "preview", "complete", str(second))],
            )
        response = api.get("/api/recordings/preview-b/audio?normalize_length=1")
        assert response.status_code == 200
        assert response.content == second.read_bytes()


def test_listener_credential_never_unlocks_studio(monkeypatch, tmp_path):
    monkeypatch.setenv("ENABLE_RESEARCH", "1")
    monkeypatch.setenv("API_TOKEN", "studio-secret")
    monkeypatch.setenv("RESEARCH_DIR", str(tmp_path))
    with TestClient(backend.app) as api:
        listener = {"Authorization": "Listen " + "A" * 43}
        for path in ("/api/models", "/api/research", "/api/listen/next", "/api/experiments"):
            assert api.get(path, headers=listener).status_code == 401
        admin = {"Authorization": "Bearer studio-secret"}
        assert api.get("/api/research", headers=admin).status_code == 200
        assert api.get("/api/listen/next", headers=admin).status_code == 401
        monkeypatch.setenv("ALLOW_REFERENCE_UPLOAD", "0")
        assert api.post("/api/references/upload", headers=admin, files={"file": ("sample.wav", b"x")}).status_code == 403
