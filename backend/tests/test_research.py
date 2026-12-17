"""Synthetic fixtures only. No human recordings, GPU or remote checkpoints."""

import sys
import zipfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db.connection import connect
from app.db.schema import initialize
from app.routes.research import routes
from app.services.agreement import pairwise
from app.services.provenance import job_identity, save_job, verify_cached
from research import audio, protocol
from research.evaluate import accuracy, evaluate
from research.generate import generate, synthesize
from research.listening import expire, invite, results
from research.prepare import audit_legacy, prepare
from research.report import crossed, report, summarize
from research.storage import digest, locked, manifest


def wave(seconds=1):
    t = np.arange(int(24000 * seconds)) / 24000
    return 0.2 * np.sin(t * 2 * np.pi * 175 + 26 * np.sin(7 * t))


@pytest.fixture
def source(tmp_path):
    base = tmp_path / "private"
    (base / "refs").mkdir(parents=True)
    (base / "texts").mkdir()
    for key in protocol.TEXTS:
        (base / "texts" / f"{key}.txt").write_text(
            f"Test Nummer {key}.", encoding="utf-8"
        )
    for idx, name in enumerate(
        ["ref_5s", "refs/ref_5s", "refs/ref_10s", "refs/ref_15s", "refs/ref_20s"]
    ):
        sf.write(base / (name + ".wav"), wave(0.9 + 0.15 * idx), 24000)
        (base / (name + ".txt")).write_text("Private reference.")
    return base


@pytest.fixture
def study(source, tmp_path):
    run = tmp_path / "study"
    assert prepare(source, run, [2], consented=True, nested=True) == 135
    return run


def fixture_engine(model, revision, profile):
    return {"declared_revision": revision, "profile": profile}, lambda *a: (
        wave(),
        24000,
    )


def render(run, limit=2):
    return generate(run, "qwen3", "fixture", limit=limit, loader=fixture_engine)


def test_original_design():
    cases = list(protocol.cases())
    assert Counter(c.stage for c in cases) == {1: 360, 2: 135, 3: 210}
    assert len(set(cases)) == 705
    assert {c.condition for c in cases if c.stage == 1} == {
        "unedited",
        *(f"pitch_a{i:03}" for i in range(70, 131, 10)),
    }
    assert all(c.model != "cosyvoice3" for c in cases if c.stage == 3)
    assert {(c.model, c.reference, c.baseline) for c in cases if c.stage == 3} == {
        ("qwen3", "ref_15s", "Q0"),
        ("xtts-v2", "ref_5s", "X0"),
    }
    assert protocol.decoding("xtts-v2", "X6")["top_p"] == 0.95
    assert protocol.decoding("qwen3", "Q6")["top_k"] == 20
    with pytest.raises(ValueError):
        protocol.decoding("cosyvoice3", "Q1")


def test_pitch_controls_are_processed_and_inputs_frozen(source, tmp_path):
    dest = tmp_path / "pitch"
    with pytest.raises(ValueError, match="permission"):
        prepare(source, dest, [1])
    assert prepare(source, dest, [1], consented=True) == 360
    assert audit_legacy(source)["missing"] == 705
    files = manifest(dest)["design"]["files"]
    assert files["unedited.wav"] != files["pitch_a100.wav"]
    spread = lambda condition: audio.measure(dest / "inputs" / (condition + ".wav"))[
        "pitch_spread_st"
    ]
    assert spread("pitch_a070") < spread("pitch_a130")
    with pytest.raises(FileExistsError):
        prepare(source, dest, [1], consented=True)
    (dest / "inputs" / "S2.txt").write_text("changed")
    with pytest.raises(ValueError, match="Input hash"):
        render(dest)


def test_no_stage1_substitution(source, tmp_path):
    (source / "ref_5s.wav").unlink()
    with pytest.raises(FileNotFoundError):
        prepare(source, tmp_path / "bad", [1], consented=True)
    assert not (tmp_path / "bad").exists()


def test_holdout_rejects_leaked_prompts(source, tmp_path):
    base = source / "heldout"
    (base / "texts").mkdir(parents=True)
    (base / "speakers").mkdir()
    sf.write(base / "speakers/P01.wav", wave(), 24000)
    (base / "speakers/P01.txt").write_text("Neue Referenz")
    (base / "texts/H01.txt").write_text("Test Nummer S1.")
    (base / "selection.json").write_text('{"xtts-v2":"X2","qwen3":"Q6"}')
    with pytest.raises(ValueError, match="distinct"):
        prepare(source, tmp_path / "held", [4], consented=True)
    (base / "texts/H01.txt").write_text("Ein neuer Satz.")
    assert prepare(source, tmp_path / "held", [4], consented=True) == 15


def test_acoustic_progress_and_resume(study):
    assert render(study) == {"generated": 2, "remaining": 43}
    assert evaluate(study)["scored_now"] == 2
    assert evaluate(study)["scored_now"] == 0
    assert render(study, 1)["remaining"] == 42
    assert evaluate(study)["scored_now"] == 1
    assert report(study)["counts"] == {"scored": 3, "missing": 132}
    with pytest.raises(ValueError, match="Only 3/135"):
        report(study, strict=True)
    with zipfile.ZipFile(study / "acoustic.zip") as z:
        assert not any(name.endswith(".wav") for name in z.namelist())
        assert len(z.read("trials.csv").splitlines()) == 136
        assert "INCOMPLETE" in z.read("report.md").decode()
        assert "Private reference" not in z.read("plan.json").decode()
    with pytest.raises(ValueError, match="Checkpoint changed"):
        generate(study, "qwen3", "new", loader=fixture_engine)
    with pytest.raises(ValueError, match="changed"):
        generate(study, "qwen3", "fixture", loader=fixture_engine, profile="studio")
    with pytest.raises(ValueError, match="large-v3"):
        evaluate(study, "paper")


@pytest.mark.parametrize("filename", ["raw.wav", "comparison.wav", "evaluation.wav"])
def test_corrupt_output_cannot_be_resumed(study, filename):
    render(study, 1)
    target = next((study / "clips").glob("*/" + filename))
    target.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="Audio hash"):
        render(study)
    assert target.read_bytes() == b"corrupt"


def test_failure_recovery_and_exclusive_writer(study):
    with locked(study), pytest.raises(RuntimeError, match="busy"):
        render(study)

    def invalid(*args):
        return {"declared_revision": "fixture", "profile": "paper"}, lambda *a: (
            np.zeros(12000),
            24000,
        )

    with pytest.raises(ValueError, match="non-silent"):
        generate(study, "qwen3", "fixture", loader=invalid, limit=1)
    assert report(study)["counts"]["failed"] == 1
    assert render(study, 1)["generated"] == 1
    assert not list((study / "failures").glob("*.json"))


def test_wer_and_paired_uncertainty():
    a = accuracy("Äpfel, Bäume!", "Äpfel")
    b = accuracy(
        "eins zwei drei vier fünf sechs sieben acht",
        "eins zwei drei vier fünf sechs sieben acht",
    )
    assert a["review"] and a["wer"] == 0.5 and a["deletions"] == 1
    rows = [
        dict(
            stage=2,
            model="qwen3",
            speaker="dev",
            condition="ref_5s",
            baseline="ref_5s",
            text="S1",
            seed=i,
            status="scored",
            **row,
        )
        for i, row in enumerate([a, b])
    ]
    summaries, _ = summarize(rows)
    assert summaries[0]["corpus_wer"] == 0.1 and summaries[0]["mean_wer"] == 0.25
    assert crossed({("S1", 1): 1.0}) == {}
    assert crossed({(t, s): 2.0 for t in (1, 2) for s in (1, 2)}) == {
        "lower_95": 2.0,
        "upper_95": 2.0,
    }
    contrast = summarize([*rows, {**rows[0], "condition": "ref_10s", "wer": 0.2}])[1]
    assert contrast[0]["pairs"] == 1 and contrast[0]["mean_delta"] == pytest.approx(
        -0.3
    )


def test_adapters_validate_decoding_and_preserve_every_chunk(tmp_path):
    def row(stage, model, condition):
        return next(
            c
            for c in protocol.cases([stage])
            if c.model == model and c.condition == condition
        ).record()

    args = ("Ein Satz.", tmp_path / "r.wav", "Hallo")
    engine = SimpleNamespace(
        sample_rate=24000,
        inference_zero_shot=lambda **kw: (
            {"tts_speech": np.array([i])} for i in [1, 2, 3]
        ),
    )
    assert list(synthesize(engine, row(2, "cosyvoice3", "ref_5s"), *args)[0]) == [
        1,
        2,
        3,
    ]
    engine._merge_generate_kwargs = lambda **kwargs: {}
    with pytest.raises(ValueError, match="changed"):
        synthesize(engine, row(3, "qwen3", "Q1"), *args)
    engine._merge_generate_kwargs = lambda **kwargs: kwargs
    engine.generate_voice_clone = lambda **kwargs: ([wave()], 24000)
    assert synthesize(engine, row(3, "qwen3", "Q1"), *args)[1] == 24000
    calls = []
    xtts = SimpleNamespace(
        get_conditioning_latents=lambda **kwargs: (1, 2),
        inference=lambda **kwargs: calls.append(kwargs) or {"wav": wave()},
    )
    engine.synthesizer = SimpleNamespace(tts_model=xtts, output_sample_rate=24000)
    synthesize(engine, row(3, "xtts-v2", "X4"), *args)
    assert calls[0]["repetition_penalty"] == 2 and calls[0]["language"] == "de"


def test_listener_isolation_and_retention(study, monkeypatch):
    render(study)
    report(study)
    private = study.parent / "listening"
    records = invite(study, private, 2, 2, 3, consented=True, stage=2)
    api = FastAPI()
    api.include_router(routes(study.parent))
    monkeypatch.setenv("RESEARCH_DIR", str(study.parent))
    monkeypatch.setenv("ENABLE_RESEARCH", "0")
    with TestClient(api) as client:
        assert client.get("/api/research").status_code == 404
        monkeypatch.setenv("ENABLE_RESEARCH", "1")
        assert client.get("/api/research").json()["reports"][0]["expected"] == 135
        assert client.get("/api/research/study/acoustic/export").status_code == 200
        assert client.get("/api/listen/next").status_code == 401
        previous = None
        for record in records:
            client.headers["authorization"] = "Listen " + record["code"]
            assert client.get("/api/listen/next").status_code == 403
            assert client.post("/api/listen/consent").status_code == 200
            if previous:
                assert client.get(previous + "/clip").status_code == 404
            for n in range(2):
                info = client.get("/api/listen/next").json()
                assert set(info) == {"done", "number", "total", "item"}
                item = "/api/listen/" + info["item"]
                assert client.get(item + "/clip").content.startswith(b"RIFF")
                assert client.get(item + "/anchor").status_code == 200
                payload = {"naturalness": n + 2, "similarity": 3, "intelligibility": 4}
                assert (
                    client.post(
                        item + "/rate", json={**payload, "similarity": 6}
                    ).status_code
                    == 422
                )
                assert client.post(item + "/rate", json=payload).status_code == 200
                assert client.post(item + "/rate", json=payload).status_code == 409
                previous = item
            assert client.get("/api/listen/next").json()["done"]
        scores = results(private)[0]
        assert (
            len(scores["ratings"]) == 4 and len(scores["agreement"]["similarity"]) == 1
        )
        expire(private, records[1]["participant"])
        assert client.get("/api/listen/next").status_code == 401
        expire(private, records[0]["participant"], delete=True)
        assert not results(private) and not list((private / "media").iterdir())


def test_three_raters_and_undefined_agreement():
    rows = [
        {"rater": person, "job_id": idx, "rating": score}
        for person in "ABC"
        for idx, score in enumerate([1, 2, 4])
    ]
    assert len(pairwise(rows)) == 3
    assert all(p["weighted_kappa"] == 1.0 for p in pairwise(rows))
    assert all(p["kappa"] is None for p in pairwise([{**r, "rating": 2} for r in rows]))


def test_repeat_migration_provenance_and_bad_cache(tmp_path, monkeypatch):
    wav = tmp_path / "out.wav"
    sf.write(wav, wave(), 24000)
    with connect(tmp_path / "db.sqlite3") as c:
        initialize(c)
        c.execute("INSERT INTO jobs(id,status) VALUES ('old','complete')")
        initialize(c)
        assert c.execute("SELECT id FROM jobs").fetchone()[0] == "old"
        inputs = ("qwen3", "digest", "sentence", "transcript", "German")
        key, detail = job_identity(*inputs)
        monkeypatch.setenv("QWEN_TEMPERATURE", "0.11")
        assert job_identity(*inputs)[0] != key and "sentence" not in detail
        row = {"id": "job", "output": str(wav)}
        save_job(c, "job", detail, None)
        assert not verify_cached(c, row)
        c.execute("UPDATE job_provenance SET output_hash=?", (digest(wav),))
        assert verify_cached(c, row)
        wav.write_bytes(b"broken")
        assert not verify_cached(c, row)
