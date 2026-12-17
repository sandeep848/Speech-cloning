"""Convert authorized local inputs to a frozen, versioned study. No archive code is executed."""

import re
import shutil

import soundfile as sf

from . import audio, protocol
from .storage import code_id, digest, directory, environment, identity, read, write


def study_root(source):
    for root in (source / "prosody-experiments", source / "prosody_pilot", source):
        if (root / "stage1" / "texts").is_dir():
            return root
    return source


def text_file(path):
    value = path.read_text(encoding="utf-8-sig").strip()
    if not value or len(value) > 2000:
        raise ValueError(f"{path.name} must contain 1–2000 characters")
    return value


def targets(source):
    path = study_root(source) / "stage1" / "texts"
    if not path.is_dir():
        path = source / "texts"
    return {name: text_file(path / (name + ".txt")) for name in protocol.TEXTS}


def holdout(source, development):
    held = source / "heldout"
    speakers = sorted(p.stem for p in (held / "speakers").glob("*.wav"))
    prompts = sorted(p.stem for p in (held / "texts").glob("*.txt"))
    if (
        not speakers
        or not prompts
        or any(not re.fullmatch("P[0-9]{2,4}", s) for s in speakers)
        or any(not re.fullmatch("H[0-9]{2,4}", s) for s in prompts)
    ):
        raise ValueError(
            "Use P01.wav and P01.txt for speakers, H01.txt for held-out prompts"
        )
    seen = {" ".join(t.casefold().split()) for t in development.values()}
    texts = {}
    for key in prompts:
        value = text_file(held / "texts" / (key + ".txt"))
        normalized = " ".join(value.casefold().split())
        if normalized in seen:
            raise ValueError(
                "Held-out prompts must be distinct from development and each other"
            )
        texts[key] = value
        seen.add(normalized)
    return texts, {
        "speakers": speakers,
        "held_texts": prompts,
        "selected": read(held / "selection.json"),
    }


def prepare(source, run, stages, *, consented=False, nested=False, cache=False):
    if not consented:
        raise ValueError("Confirm permission to process these voices with --consent")
    development = targets(source)
    texts = development.copy() if set(stages) - {4} else {}
    extra = {}
    if 4 in stages:
        held, extra = holdout(source, development)
        texts.update(held)
    items = [case.record() for case in protocol.cases(stages, **extra)]
    if not items:
        raise ValueError("No trials selected")
    with directory(run) as tmp:
        folder = tmp / "inputs"
        folder.mkdir()
        for key, value in texts.items():
            (folder / f"{key}.txt").write_text(value, encoding="utf-8")
        sources = {}

        def add(key, path, transcript, *, prepared=False, alpha=None):
            if not path.is_file():
                raise FileNotFoundError(f"Missing research input {path}. Provide the original file for this stage.")
            destination = folder / f"{key}.wav"
            if prepared:
                info = sf.info(path)
                if (
                    info.samplerate != 24000
                    or info.channels != 1
                    or info.subtype != "PCM_16"
                ):
                    raise ValueError("Prepared references must be mono 24 kHz PCM16")
                audio.mono(path)
                shutil.copyfile(path, destination)
            else:
                y = audio.normalized(audio.mono(path), 24000)
                if alpha is not None:
                    y = audio.scale_pitch(y, alpha)
                audio.save(destination, y, 24000)
            if transcript:
                (folder / f"{key}.txt").write_text(
                    text_file(transcript), encoding="utf-8"
                )
            sources[key] = {
                "source_sha256": digest(path),
                "duration_s": sf.info(destination).duration,
                "precomputed": prepared,
                "alpha": alpha,
            }

        refs = source / "refs"
        if 1 in stages:
            for name in ("unedited", *protocol.PITCH):
                original = source / "ref_5s.wav"
                if cache:
                    original = (
                        study_root(source)
                        / "refs_edited"
                        / ("seg_base.wav" if name == "unedited" else f"seg_{name}.wav")
                    )
                add(
                    name,
                    original,
                    refs / "ref_5s.txt",
                    prepared=cache,
                    alpha=protocol.PITCH.get(name),
                )
        if {2, 3}.intersection(stages):
            required = protocol.LENGTHS if 2 in stages else ("ref_5s", "ref_15s")
            for key in required:
                add(key, refs / f"{key}.wav", refs / f"{key}.txt")
            if nested:
                import numpy as np

                full = audio.mono(refs / "ref_15s.wav")
                for key in required[:-1]:
                    part = audio.mono(refs / f"{key}.wav")
                    if len(part) >= len(full) or not np.allclose(
                        part, full[: len(part)], atol=1e-4
                    ):
                        raise ValueError(
                            "Nested references must be exact prefixes of the longest recording"
                        )
        if "speakers" in extra:
            for speaker in extra["speakers"]:
                base = source / "heldout" / "speakers" / speaker
                add(speaker, base.with_suffix(".wav"), base.with_suffix(".txt"))
                anchor = base.with_name(speaker + "_anchor").with_suffix(".flac")
                if anchor.is_file():
                    add(speaker + "_anchor", anchor, None)
        if (refs / "ref_20s.wav").is_file() and set(stages) - {4}:
            add("anchor", refs / "ref_20s.wav", None)
        design = {
            "protocol": protocol.PROTOCOL,
            "consent_confirmed": True,
            "code": code_id(__file__, audio.__file__, protocol.__file__),
            "environment": environment(
                ["praat-parselmouth", "numpy", "pyloudnorm", "scipy", "soundfile"]
            ),
            "files": {p.name: digest(p) for p in folder.iterdir()},
            "sources": sources,
            "nested": nested,
            "cases": items,
        }
        write(tmp / "plan.json", {"id": identity(design), "design": design})
    return len(items)


def audit_legacy(source):
    """Read-only metadata check. Never fill gaps with new or synthetic trials."""
    root = study_root(source)
    aliases = {"qwen3": "qwen3tts", "xtts-v2": "xtts", "cosyvoice3": "cosyvoice3"}
    counts = {"verified_audio_and_text": 0, "missing": 0, "invalid": 0, "historical": 0}
    for case in protocol.cases():
        model = aliases[case.model]
        folder = root / f"stage{case.stage}"
        name = f"{model}_{case.text}_{case.condition}_seed{case.seed}"
        path = folder / "outputs" / model / case.text / (name + ".wav")
        if not path.exists():
            counts["missing"] += 1
            continue
        try:
            row = read(path.with_suffix(".json"))
            sig = row["signature"]
            expected = {
                "model": model,
                "text_id": case.text,
                "seed": case.seed,
                "condition": case.condition,
                "text_sha256": digest(folder / "texts" / f"{case.text}.txt"),
            }
            if (
                any(sig.get(k) != v for k, v in expected.items())
                or digest(path) != row["sha256"]
            ):
                raise ValueError("Signature mismatch")
            if sf.info(path).frames <= 0:
                raise ValueError("Empty clip")
            counts["verified_audio_and_text"] += 1
            counts["historical"] += int("historical" in row.get("origin", "").lower())
        except (ValueError, TypeError, KeyError, OSError, RuntimeError, AttributeError):
            counts["invalid"] += 1
    return counts
