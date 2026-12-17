"""One model and one process at a time. Never seed the web server's global RNG."""

import os
import random
import time
from pathlib import Path

import numpy as np

from . import audio, protocol
from .storage import (
    checked_clip,
    code_id,
    directory,
    environment,
    freeze,
    identity,
    locked,
    manifest,
    write,
)


def synthesize(engine, case, target, reference, transcript):
    model = case["model"]
    kwargs = protocol.decoding(model, case["condition"])
    if kwargs != case["decoding"]:
        raise ValueError("Frozen decoding differs from the installed protocol")
    if model == "qwen3":
        if kwargs:
            resolver = getattr(engine, "_merge_generate_kwargs", None)
            if not resolver:
                raise RuntimeError(
                    "Cannot verify Qwen sampling options on this wrapper version"
                )
            resolved = resolver(**kwargs)
            if any(resolved.get(k) != v for k, v in kwargs.items()):
                raise ValueError("Qwen wrapper changed the requested decoding")
        waves, rate = engine.generate_voice_clone(
            text=target,
            language="German",
            ref_audio=str(reference),
            ref_text=transcript,
            x_vector_only_mode=False,
            **kwargs,
        )
        if len(waves) != 1:
            raise ValueError("Unexpected Qwen batch size")
        return waves[0], rate
    if model == "cosyvoice3":
        chunks = engine.inference_zero_shot(
            tts_text=target,
            prompt_text="You are a helpful assistant.<|endofprompt|>" + transcript,
            prompt_wav=str(reference),
            stream=False,
            text_frontend=False,
        )
        pieces = []
        for chunk in chunks:
            data = chunk["tts_speech"]
            if hasattr(data, "detach"):
                data = data.detach().cpu().numpy()
            pieces.append(np.asarray(data).reshape(-1))
        if not pieces:
            raise ValueError("CosyVoice yielded no chunks")
        return np.concatenate(pieces), engine.sample_rate
    from models import split_speech_sentences

    xtts = engine.synthesizer.tts_model
    latent, embedding = xtts.get_conditioning_latents(
        audio_path=[str(reference)], **protocol.CONDITIONING
    )
    pieces = [
        xtts.inference(
            text=sentence,
            language="de",
            gpt_cond_latent=latent,
            speaker_embedding=embedding,
            **kwargs,
        )["wav"]
        for sentence in split_speech_sentences(target)
    ]
    return np.concatenate(pieces), engine.synthesizer.output_sample_rate


def real_engine(model, revision, profile):
    import models
    import torch
    from models import ADAPTERS, get_engine, select_device

    engine = get_engine(model)
    device = select_device()
    runtime = environment(
        [
            "torch",
            "numpy",
            "torchaudio",
            "qwen-tts",
            "coqui-tts",
            "TTS",
            "transformers",
            "scipy",
            "pyloudnorm",
            "soundfile",
            "librosa",
        ]
    )
    settings = {
        k: v
        for k, v in os.environ.items()
        if k.startswith(("XTTS_", "QWEN_", "COSY_"))
        and not any(
            word in k for word in ("SECRET", "TOKEN", "KEY", "PASSWORD", "DIR", "PATH")
        )
    }
    runtime.update(
        model=model,
        profile=profile,
        declared_revision=revision,
        device=device,
        gpu=torch.cuda.get_device_name(device) if device.startswith("cuda") else None,
        cuda=torch.version.cuda,
        settings_hash=identity(settings),
        code=code_id(
            __file__,
            protocol.__file__,
            audio.__file__,
            models.__file__,
            ADAPTERS[model].__file__,
            Path(models.__file__).parent / "pacing.py",
        ),
        conditioning=protocol.CONDITIONING
        if model == "xtts-v2" and profile == "paper"
        else None,
        seed_policy="Reset Python, NumPy and torch before each clip",
    )

    def render(case, text, ref, transcript):
        seed = case["seed"]
        random.seed(seed)
        np.random.seed(seed)
        torch.manual_seed(seed)
        with torch.inference_mode():
            if profile == "studio":
                token = models._request_language.set("German")
                try:
                    samples, rate = ADAPTERS[model].synthesize(text, ref, transcript)
                    return models._postprocess_audio(samples, int(rate)), rate
                finally:
                    models._request_language.reset(token)
            return synthesize(engine, case, text, ref, transcript)

    return runtime, render


def generate(run, model, revision, *, profile="paper", limit=None, loader=real_engine):
    if (
        model not in protocol.MODELS
        or profile not in ("paper", "studio")
        or not revision.strip()
    ):
        raise ValueError("Specify a model, profile and checkpoint revision")
    if limit is not None and limit < 1:
        raise ValueError("Limit must be positive")
    with locked(run):
        plan = manifest(run)
        cases = [c for c in plan["design"]["cases"] if c["model"] == model]
        if not cases:
            raise ValueError("No matching trials in this plan")
        if profile == "studio" and any(c["stage"] > 2 for c in cases):
            raise ValueError("Studio ablation requires a separate stage 1 or 2 run")
        freeze(run / "profile.json", {"profile": profile})
        pending = [c for c in cases if not checked_clip(run, plan, c)]
        from .storage import read

        saved = run / f"{model}.json"
        if saved.exists() and read(saved)["declared_revision"] != revision:
            raise ValueError("Checkpoint changed. Use a new run.")
        if not pending:
            return {"generated": 0, "remaining": 0}
        runtime, render = loader(model, revision, profile)
        freeze(saved, runtime)
        completed = 0
        for case in pending[:limit]:
            inputs = run / "inputs"
            key = identity(case)
            reference = inputs / (case["reference"] + ".wav")
            target = (inputs / (case["text"] + ".txt")).read_text(encoding="utf-8")
            transcript = reference.with_suffix(".txt").read_text(encoding="utf-8")
            failure = run / "failures" / (key + ".json")
            try:
                start = time.perf_counter()
                samples, rate = render(case, target, reference, transcript)
                elapsed = time.perf_counter() - start
                samples = np.asarray(samples, dtype=np.float32).reshape(-1)
                rate = int(rate)
                with directory(run / "clips" / key) as dest:
                    audio.save(dest / "raw.wav", samples, rate, raw=True)
                    comparison = (
                        audio.normalized(samples, rate)
                        if model == "xtts-v2" and profile == "paper"
                        else samples
                    )
                    audio.save(dest / "comparison.wav", comparison, rate)
                    evaluation = audio.normalized(
                        audio.mono(dest / "comparison.wav", rate), rate
                    )
                    audio.save(dest / "evaluation.wav", evaluation, rate)
                    from .storage import digest

                    record = {
                        "id": key,
                        "case": case,
                        "plan": plan["id"],
                        "runtime": identity(runtime),
                        "profile": profile,
                        "effective_decoding": case["decoding"]
                        if profile == "paper"
                        else None,
                        "origin": "fresh",
                        "sample_rate": rate,
                        "duration_s": len(samples) / rate,
                        "elapsed_s": elapsed,
                        "audio": {f.name: digest(f) for f in dest.glob("*.wav")},
                    }
                    write(dest / "record.json", record)
                failure.unlink(missing_ok=True)
                completed += 1
                print(f"{model} {key[:12]} {completed}/{len(pending)}", flush=True)
            except Exception as exc:
                write(
                    failure,
                    {"id": key, "error": type(exc).__name__, "time": time.time()},
                )
                raise
        return {"generated": completed, "remaining": len(pending) - completed}
