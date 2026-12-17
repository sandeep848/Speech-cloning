"""Versioned metric caches. A failed scorer never creates a zero or an imputed result."""

import math
import os
import re

import numpy as np

from . import audio
from .storage import (
    checked_clip,
    code_id,
    digest,
    environment,
    freeze,
    identity,
    locked,
    manifest,
    read,
    write,
)

PROFILES = ("acoustic", "paper", "studio")
LARGE_V3 = "e5b1a55b89c1367dacf97e3e19bfd829a01529dbfdeefa8caeb59b3f1b81dadb"


def accuracy(target, hypothesis):
    import jiwer

    def normalize(text):
        return " ".join(re.sub("[^0-9a-zäöüß ]", " ", text.lower()).split())

    target, hypothesis = normalize(target), normalize(hypothesis)
    if not target:
        raise ValueError("Empty normalized target")
    result = jiwer.process_words(target, hypothesis)
    return {
        "wer": result.wer,
        "cer": jiwer.cer(target, hypothesis),
        "review": result.wer > 0.15,
        "reference_words": len(target.split()),
        "substitutions": result.substitutions,
        "insertions": result.insertions,
        "deletions": result.deletions,
    }


def paper_scorer(checkpoint):
    import torch
    import whisper
    from evaluator import Evaluator
    from resemblyzer import VoiceEncoder, preprocess_wav

    if not torch.cuda.is_available():
        raise RuntimeError(
            "The paper profile needs CUDA and Whisper large-v3. Use acoustic for CPU checks."
        )
    asr = whisper.load_model(str(checkpoint), device="cuda")
    speaker = VoiceEncoder(device="cpu")
    # Dedicated CLI process. Reuse Studio's robust SCOREQ loader only.
    os.environ.update(
        ENABLE_ECAPA="0",
        ENABLE_DNSMOS="0",
        ENABLE_WHISPER="0",
        ENABLE_SCOREQ="1",
        SCOREQ_DOMAIN="natural",
    )
    quality = Evaluator().scoreq
    if quality is None:
        raise RuntimeError("SCOREQ initialization failed")
    anchors = {}

    def score(wav, ref, target, elapsed, anchor):
        if not anchor.exists():
            raise ValueError("Install a separate speaker anchor during preparation")
        if anchor not in anchors:
            anchors[anchor] = speaker.embed_utterance(preprocess_wav(anchor))
        voice = speaker.embed_utterance(preprocess_wav(wav))
        y = audio.mono(wav, 16000).astype("float32")
        hypothesis = asr.transcribe(
            y,
            language="de",
            temperature=0.0,
            beam_size=5,
            fp16=True,
            condition_on_previous_text=False,
            verbose=None,
        )["text"]
        predicted = quality.predict(test_path=str(wav), ref_path=None)
        return {
            **accuracy(target, hypothesis),
            "secs": float(np.dot(voice, anchors[anchor])),
            "scoreq": float(np.asarray(predicted).reshape(-1)[0]),
        }

    return score


def studio_scorer():
    from evaluator import Evaluator

    evaluator = Evaluator()

    def score(wav, ref, target, elapsed, anchor):
        results = evaluator.evaluate(str(wav), str(ref), target, elapsed)
        if evaluator.errors:
            raise RuntimeError(
                "Studio metrics failed: " + ", ".join(sorted(evaluator.errors))
            )
        return {"studio_" + name: float(value) for name, value, _ in results}

    return score


def cached(run, record, profile):
    folder = run / "scores" / profile
    output = folder / (record["id"] + ".json")
    if not output.is_file():
        return None
    data = read(output)
    if (
        data["source"] != identity(record)
        or data["protocol"] != identity(read(folder / "protocol.json"))
        or identity(data["values"]) != data["checksum"]
    ):
        raise ValueError("Stale metric record")
    return data["values"]


def evaluate(run, profile="acoustic", checkpoint=None, limit=None):
    if profile not in PROFILES or (limit is not None and limit <= 0):
        raise ValueError("Invalid metric profile or limit")
    if profile == "paper" and (not checkpoint or digest(checkpoint) != LARGE_V3):
        raise ValueError("Provide the verified large-v3.pt file via --checkpoint")
    with locked(run):
        plan = manifest(run)
        folder = run / "scores" / profile
        config = environment(
            [
                "numpy",
                "scipy",
                "soundfile",
                "praat-parselmouth",
                "torch",
                "jiwer",
                "openai-whisper",
                "scoreq",
                "resemblyzer",
                "onnxruntime",
                "speechbrain",
            ]
        )
        config.update(
            profile=profile,
            code=code_id(__file__, audio.__file__),
            target_lufs=-23,
            peak_cap=0.98,
        )
        if profile == "paper":
            config.update(
                whisper=LARGE_V3,
                device="cuda",
                precision="fp16",
                language="de",
                temperature=0.0,
                beam_size=5,
                condition_on_previous_text=False,
                identity="Resemblyzer",
                quality="SCOREQ NR natural",
            )
        if profile == "studio":
            config["settings"] = {
                k: os.getenv(k)
                for k in (
                    "WHISPER_MODEL",
                    "EVAL_DEVICE",
                    "SCOREQ_DOMAIN",
                    "ENABLE_WHISPER",
                    "ENABLE_SCOREQ",
                    "ENABLE_ECAPA",
                    "ENABLE_DNSMOS",
                )
            }
        freeze(folder / "protocol.json", config)
        count = 0
        scorer = None
        inputs = run / "inputs"
        for case in plan["design"]["cases"]:
            if limit is not None and count >= limit:
                break
            record = checked_clip(run, plan, case)
            if not record or cached(run, record, profile) is not None:
                continue
            key = record["id"]
            ref = inputs / (case["reference"] + ".wav")
            anchor = inputs / (
                "anchor.wav" if case["stage"] != 4 else case["speaker"] + "_anchor.wav"
            )
            target = (inputs / (case["text"] + ".txt")).read_text(encoding="utf-8")
            clip = run / "clips" / key
            values = audio.measure(clip / "comparison.wav")
            values["rtf"] = record["elapsed_s"] / record["duration_s"]
            reference_metrics = audio.measure(ref)
            for name in (
                "median_f0_st",
                "pitch_spread_st",
                "pause_prop",
                "speech_rate",
                "articulation_rate",
            ):
                values["ref_" + name] = reference_metrics[name]
            if profile != "acoustic":
                if scorer is None:
                    scorer = (
                        paper_scorer(checkpoint)
                        if profile == "paper"
                        else studio_scorer()
                    )
                values.update(
                    scorer(
                        clip / "evaluation.wav",
                        ref,
                        target,
                        record["elapsed_s"],
                        anchor,
                    )
                )
            if any(not math.isfinite(v) for v in values.values() if v is not None):
                raise ValueError("Non-finite score")
            write(
                folder / (key + ".json"),
                {
                    "source": identity(record),
                    "protocol": identity(config),
                    "checksum": identity(values),
                    "values": values,
                },
            )
            count += 1
        return {"scored_now": count, "profile": profile}
