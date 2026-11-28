"""Coqui XTTS-v2 model loader and voice cloning inference."""

from __future__ import annotations
import os
import re
from pathlib import Path

WEIGHTS_DIR = Path(__file__).resolve().parent / "weights"
MODEL_NAME = os.getenv("XTTS_MODEL", "tts_models/multilingual/multi-dataset/xtts_v2")

_engine = None
_latent_cache: dict[tuple[str, float], tuple[object, object]] = {}


def _configure_weights_dir() -> None:
    os.environ.setdefault("COQUI_TOS_AGREED", "1")
    os.environ.setdefault("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", "1")
    cache_base = Path(
        os.getenv("VOICE_STUDIO_MODEL_CACHE", str(Path.home() / ".cache/voice-studio"))
    ).expanduser()
    cache_tts = (cache_base / "tts").resolve()
    default_tts_home = str(cache_tts if cache_base.is_dir() else WEIGHTS_DIR)
    tts_home = Path(os.getenv("TTS_HOME", default_tts_home)).resolve()
    hf_home = Path(os.getenv("HF_HOME", str(cache_base / "hf"))).resolve()
    hf_snapshots = hf_home / "hub/models--tts-hub--XTTS-v2/snapshots"
    hf_model = None
    if hf_snapshots.is_dir():
        snaps = sorted(
            [p for p in hf_snapshots.iterdir() if (p / "model.pth").is_file()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if snaps:
            hf_model = snaps[0]
    default_tts = (
        Path.home()
        / ".local/share/tts/tts_models--multilingual--multi-dataset--xtts_v2"
    )
    cache_model = cache_tts / "tts/tts_models--multilingual--multi-dataset--xtts_v2"
    local_model = tts_home / "tts/tts_models--multilingual--multi-dataset--xtts_v2"
    if local_model.is_symlink() or local_model.is_dir():
        if not (local_model / "model.pth").is_file():
            try:
                if local_model.is_symlink():
                    local_model.unlink()
            except OSError:
                pass
    for source_dir in (hf_model, cache_model, default_tts):
        if source_dir is not None and not (local_model / "model.pth").is_file() and (source_dir / "model.pth").is_file():
            local_model.parent.mkdir(parents=True, exist_ok=True)
            try:
                if local_model.is_symlink():
                    local_model.unlink()
                local_model.symlink_to(source_dir, target_is_directory=True)
                break
            except OSError:
                pass
    tts_home.mkdir(parents=True, exist_ok=True)
    os.environ["TTS_HOME"] = str(tts_home)


def load():
    global _engine
    if _engine is not None:
        return _engine
    _configure_weights_dir()
    from models import select_device
    from TTS.tts.models.xtts import Xtts  # noqa: F401
    from TTS.api import TTS

    device = select_device("MODEL_DEVICE")
    _engine = TTS(model_name=MODEL_NAME).to(device)
    return _engine


def _prepare_clause_text(text: str) -> str:
    """Ensure clause chunks end with terminal punctuation so XTTS does not babble or repeat after commas."""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return cleaned
    cleaned = re.sub(r"[,;:]+([\"'”’»)]*)$", r".\1", cleaned)
    if cleaned[-1] not in ".!?\"'”’»)":
        cleaned += "."
    return cleaned


def _expand_long_xtts_plan(plan, max_sent_chars: int = 135, min_clause_chars: int = 45):
    """Split only overly long sentences (>135 chars) at a balanced midpoint comma so XTTS never sees tiny fragments or 200-char sentences."""
    from models.pacing import SpeechChunk

    comma_pause = float(os.getenv("COMMA_PAUSE_MS", "120"))
    expanded = []
    for item in plan:
        queue = [item]
        while queue:
            cur = queue.pop(0)
            txt = cur.text.strip()
            if len(txt) <= max_sent_chars:
                expanded.append(cur)
                continue
            mid = len(txt) // 2
            candidates = [
                m.start()
                for m in re.finditer(r"(?<!\d),(?=\s)", txt)
                if min_clause_chars <= m.start() <= len(txt) - min_clause_chars
            ]
            if not candidates:
                expanded.append(cur)
                continue
            split_idx = min(candidates, key=lambda pos: abs(pos - mid))
            left = txt[: split_idx + 1].strip()
            right = txt[split_idx + 1 :].strip()
            queue.insert(0, SpeechChunk(right, cur.pause_after_ms))
            queue.insert(0, SpeechChunk(left, comma_pause))
    return expanded


def _trim_runaway_tail(chunk, rate: int, expected_s: float, max_s: float):
    """If XTTS fails to emit EOS and babbles past max_s, cut at the quietest valley after expected_s."""
    import numpy as np

    if chunk.size <= int(rate * max_s):
        return chunk
    win = max(1, int(rate * 0.02))
    start_win = max(1, int(expected_s * rate * 0.85) // win)
    end_win = min(chunk.size // win, int(max_s * rate) // win)
    if end_win <= start_win + 2:
        return chunk[: int(rate * max_s)].copy()
    rms = np.sqrt(np.mean(chunk[: end_win * win].reshape(end_win, win) ** 2, axis=1))
    best_win = start_win + int(np.argmin(rms[start_win:end_win]))
    cut_sample = min(chunk.size, (best_win + 1) * win)
    return chunk[:cut_sample].copy()


def _normalize_audio(samples):
    """Normalize XTTS output loudness to match reference and sibling models (~-24 dBFS RMS)."""
    import numpy as np

    samples = np.asarray(samples, dtype=np.float32).reshape(-1)
    if not samples.size or not np.isfinite(samples).all():
        return samples
    target_rms = float(os.getenv("XTTS_TARGET_RMS", "0.064"))
    max_peak = float(os.getenv("XTTS_MAX_PEAK", "0.85"))
    active = samples[np.abs(samples) > 0.005]
    rms = float(np.sqrt(np.mean((active if active.size else samples) ** 2)))
    if rms > 1e-6 and target_rms > 0:
        samples = samples * (target_rms / rms)
    peak = float(np.max(np.abs(samples)))
    if peak > max_peak > 0:
        samples = samples * (max_peak / peak)
    return samples.astype(np.float32)


def synthesize(
    text: str,
    reference: Path,
    transcript: str,
    target_samples: int | None = None,
):
    import numpy as np
    from models import (
        assemble_speech_waveform,
        generation_language,
        mark_first_audio,
        plan_speech,
        get_speech_rate,
    )

    engine = load()
    lang = generation_language()
    aliases = {"German": "de", "English": "en", "Auto": "de"}
    lang = aliases.get(lang, lang)
    ref_resolved = reference.resolve()
    ref_str = str(ref_resolved)
    cache_key = (ref_str, ref_resolved.stat().st_mtime)

    model = engine.synthesizer.tts_model
    if cache_key not in _latent_cache:
        cond_paths = [ref_str]
        gpt_cond_latent, speaker_embedding = model.get_conditioning_latents(
            audio_path=cond_paths,
            gpt_cond_len=30,
            gpt_cond_chunk_len=6,
            sound_norm_refs=True,
        )
        _latent_cache[cache_key] = (gpt_cond_latent, speaker_embedding)
    else:
        gpt_cond_latent, speaker_embedding = _latent_cache[cache_key]

    clean_text = text.strip()
    plan = _expand_long_xtts_plan(plan_speech(clean_text))
    sents = [item.text for item in plan]
    rate = int(engine.synthesizer.output_sample_rate)

    wav_chunks = []
    speed_val = float(os.getenv("XTTS_SPEED", "1.00")) * get_speech_rate("xtts-v2")
    if not 0.5 <= speed_val <= 1.5:
        raise ValueError("Combined XTTS_SPEED and XTTS_SPEECH_RATE must be between 0.5 and 1.5")
    temp_val = float(os.getenv("XTTS_TEMPERATURE", "0.65"))
    rep_val = float(os.getenv("XTTS_REPETITION_PENALTY", "10.0"))
    top_k_val = int(os.getenv("XTTS_TOP_K", "50"))
    top_p_val = float(os.getenv("XTTS_TOP_P", "0.85"))

    for sent in sents:
        infer_text = _prepare_clause_text(sent)
        char_len = max(1, len(infer_text))
        expected_s = max(0.8, char_len / 13.5) / speed_val
        min_s = (0.35 if char_len < 30 else max(0.8, (char_len / 22.0) - 0.3)) / speed_val
        max_s = max(3.2, (char_len / 9.5) + 1.5) / speed_val

        best_chunk = None
        for attempt, attempt_temp in enumerate((temp_val, max(0.45, temp_val - 0.15))):
            out = model.inference(
                text=infer_text,
                language=lang,
                gpt_cond_latent=gpt_cond_latent,
                speaker_embedding=speaker_embedding,
                temperature=attempt_temp,
                length_penalty=1.0,
                repetition_penalty=rep_val,
                top_k=top_k_val,
                top_p=top_p_val,
                speed=speed_val,
                enable_text_splitting=False,
            )
            if attempt == 0:
                mark_first_audio()
            chunk = np.asarray(out["wav"], dtype=np.float32).reshape(-1)
            if chunk.size == 0:
                continue
            dur_s = chunk.size / rate
            if min_s <= dur_s <= max_s:
                best_chunk = chunk
                break
            if best_chunk is None or abs(dur_s - expected_s) < abs((best_chunk.size / rate) - expected_s):
                best_chunk = chunk
        if best_chunk is not None and best_chunk.size > 0:
            best_chunk = _trim_runaway_tail(best_chunk, rate, expected_s, max_s)
            wav_chunks.append(best_chunk)

    if not wav_chunks:
        raise RuntimeError("XTTS-v2 returned no audio")
    samples = assemble_speech_waveform(wav_chunks, rate=rate, texts=sents,
            pauses_ms=[item.pause_after_ms for item in plan],
            speech_rate=1.0)
    samples = _normalize_audio(samples)
    return samples, rate
