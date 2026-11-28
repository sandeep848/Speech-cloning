"""Qwen3-TTS model loader and voice cloning inference."""

from __future__ import annotations
from collections import deque
import os
import re
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parent / "weights"
REPO_ID = os.getenv("QWEN_MODEL", "Qwen/Qwen3-TTS-12Hz-1.7B-Base")

_engine = None
_prompt_cache: dict[tuple[str, float, str], object] = {}


def _is_valid_weights_dir(d: Path) -> bool:
    if not (d / "config.json").is_file():
        return False
    return any((d / cp).is_file() for cp in ("model.safetensors", "pytorch_model.bin"))


def _resolve_weights_dir() -> str:
    env_dir = os.getenv("QWEN_MODEL_DIR")
    cache_base = Path(
        os.getenv("VOICE_STUDIO_MODEL_CACHE", str(Path.home() / ".cache/voice-studio"))
    ).expanduser()
    candidates = []
    if env_dir:
        candidates.append(Path(env_dir).resolve())
    candidates.extend([
        (cache_base / "qwen3").resolve(),
        MODEL_DIR.resolve(),
    ])
    for cand in candidates:
        if _is_valid_weights_dir(cand):
            return str(cand)

    # Check local HuggingFace cache (respecting HF_HOME)
    hf_home = Path(os.getenv("HF_HOME", str(cache_base / "hf"))).resolve()
    for search_dir in (
        hf_home / "hub" / f"models--{REPO_ID.replace('/', '--')}" / "snapshots",
        Path.home() / ".cache/huggingface/hub" / f"models--{REPO_ID.replace('/', '--')}" / "snapshots",
    ):
        if search_dir.is_dir():
            snapshots = sorted(
                [p for p in search_dir.iterdir() if _is_valid_weights_dir(p)],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if snapshots:
                return str(snapshots[0])

    # First-time deployment: download weights into target
    from huggingface_hub import snapshot_download

    target = Path(env_dir).resolve() if env_dir else (cache_base / "qwen3").resolve()
    if target.is_symlink() and not target.exists():
        target.unlink()

    target.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo_id=REPO_ID, local_dir=str(target))
    return str(target)


def _force_submodel_attn(module, attn_impl: str) -> None:
    """Propagate attn_implementation to nested talker, code_predictor, and speech_tokenizer configs."""
    if module is None:
        return
    cfg = getattr(module, "config", None)
    if cfg is not None:
        cfg._attn_implementation = attn_impl
    for child in getattr(module, "modules", lambda: ())():
        c_cfg = getattr(child, "config", None)
        if c_cfg is not None:
            c_cfg._attn_implementation = attn_impl


def load():
    global _engine
    if _engine is not None:
        return _engine
    import torch
    from models import select_device
    from qwen_tts import Qwen3TTSModel
    from qwen_tts.inference.qwen3_tts_tokenizer import Qwen3TTSTokenizer

    device = select_device("MODEL_DEVICE")
    dtype = (
        torch.bfloat16
        if device.startswith("cuda") and torch.cuda.is_bf16_supported()
        else torch.float16
        if device.startswith("cuda")
        else torch.float32
    )
    weights_path = _resolve_weights_dir()
    attn_impl = os.getenv("QWEN_ATTN_IMPLEMENTATION") or (
        "sdpa" if hasattr(torch.nn.functional, "scaled_dot_product_attention") else "eager"
    )
    if attn_impl not in ("eager", "sdpa", "flash_attention_2"):
        raise ValueError("QWEN_ATTN_IMPLEMENTATION must be eager, sdpa or flash_attention_2")

    orig_tok_from_pretrained = Qwen3TTSTokenizer.from_pretrained

    @classmethod
    def _patched_tok_from_pretrained(cls, pretrained_model_name_or_path: str, *args, **kwargs):
        kwargs.setdefault("attn_implementation", attn_impl)
        return orig_tok_from_pretrained.__func__(cls, pretrained_model_name_or_path, *args, **kwargs)

    Qwen3TTSTokenizer.from_pretrained = _patched_tok_from_pretrained
    try:
        _engine = Qwen3TTSModel.from_pretrained(
            weights_path,
            device_map=device,
            dtype=dtype,
            attn_implementation=attn_impl,
        )
    finally:
        Qwen3TTSTokenizer.from_pretrained = orig_tok_from_pretrained

    _force_submodel_attn(getattr(_engine, "model", None), attn_impl)
    _force_submodel_attn(getattr(getattr(_engine, "model", None), "speech_tokenizer", None), attn_impl)
    return _engine


def synthesize(
    text: str,
    reference: Path,
    transcript: str,
    target_samples: int | None = None,
):
    import numpy as np
    import torch
    from models import (
        assemble_speech_waveform,
        generation_language,
        mark_first_audio,
        plan_speech,
        get_speech_rate,
    )

    engine = load()
    lang = generation_language()
    ref_resolved = reference.resolve()
    ref_str = str(ref_resolved)
    ref_mtime = ref_resolved.stat().st_mtime
    clean_transcript = re.sub(r"\s+", " ", transcript).strip()
    plan = plan_speech(text)
    chunks = [item.text for item in plan]
    rate = 24000

    with torch.inference_mode():
        prompt_item = None
        if clean_transcript and hasattr(engine, "create_voice_clone_prompt"):
            cache_key = (ref_str, ref_mtime, clean_transcript)
            if cache_key not in _prompt_cache:
                items = engine.create_voice_clone_prompt(
                    ref_audio=ref_str,
                    ref_text=clean_transcript,
                    x_vector_only_mode=False,
                )
                _prompt_cache[cache_key] = items[0]
            prompt_item = _prompt_cache[cache_key]

        wav_parts = []
        # Batch subsequent phrases on CUDA; keep the first phrase separate so
        # a larger batch does not delay the first completed audio observation.
        device = str(getattr(getattr(engine, "model", None), "device", "cpu"))
        batch_size = int(os.getenv("QWEN_BATCH_SIZE", "2" if device.startswith("cuda") else "1"))
        if not 1 <= batch_size <= 8:
            raise ValueError("QWEN_BATCH_SIZE must be between 1 and 8")
        gen_kwargs = {
            "temperature": float(os.getenv("QWEN_TEMPERATURE", "0.75")),
            "top_p": float(os.getenv("QWEN_TOP_P", "0.90")),
            "top_k": int(os.getenv("QWEN_TOP_K", "40")),
            "repetition_penalty": float(os.getenv("QWEN_REPETITION_PENALTY", "1.08")),
            "subtalker_temperature": float(os.getenv("QWEN_SUBTALKER_TEMP", "0.75")),
            "subtalker_top_p": float(os.getenv("QWEN_SUBTALKER_TOP_P", "0.90")),
            "subtalker_top_k": int(os.getenv("QWEN_SUBTALKER_TOP_K", "40")),
        }
        non_streaming = os.getenv("QWEN_NON_STREAMING_MODE", "0").lower() in ("1", "true", "yes")
        groups = deque([chunks[:1]] + [chunks[i:i + batch_size] for i in range(1, len(chunks), batch_size)])
        output_rate = None
        while groups:
            group = groups.popleft()
            if not group:
                continue
            batched = len(group) > 1
            max_chars_in_group = max(len(t) for t in group)
            # At 12.5 Hz codec rate, ~2.5 tokens/char + 96 buffer (~8s margin) prevents runaway 170s silence decoding on missed EOS
            default_max_tokens = min(2048, max(160, int(max_chars_in_group * 2.5) + 96))
            max_new_tokens = int(os.getenv("QWEN_MAX_NEW_TOKENS", str(default_max_tokens)))
            opts = {
                "text": group if batched else group[0],
                "language": lang,
                "non_streaming_mode": non_streaming,
                "max_new_tokens": max_new_tokens,
                **gen_kwargs,
            }
            if prompt_item is not None:
                opts["voice_clone_prompt"] = [prompt_item] * len(group)
            else:
                opts["ref_audio"] = [ref_str] * len(group) if batched else ref_str
                opts["ref_text"] = [clean_transcript] * len(group) if batched else clean_transcript
                if not clean_transcript:
                    opts["x_vector_only_mode"] = True
            out_of_memory = False
            try:
                wavs, rate = engine.generate_voice_clone(**opts)
            except getattr(torch, "OutOfMemoryError", ()):
                if not batched:
                    raise
                out_of_memory = True
            if out_of_memory:
                # Leave the exception scope before freeing cached allocations.
                # Never retry unrelated decoder failures or a single-phrase OOM.
                torch.cuda.empty_cache()
                groups = deque([[item] for pending in [group, *groups] for item in pending])
                print("[qwen3] GPU batch exceeded memory; retrying remaining phrases individually", flush=True)
                continue
            mark_first_audio()
            rate = int(rate)
            if len(wavs) != len(group):
                raise RuntimeError("Qwen returned a different number of audio chunks than input phrases")
            if output_rate is not None and output_rate != rate:
                raise RuntimeError("Qwen changed sample rate between phrase batches")
            output_rate = rate
            wav_parts.extend(np.asarray(wav, dtype=np.float32).reshape(-1) for wav in wavs)

        samples = assemble_speech_waveform(wav_parts, rate=rate, texts=chunks,
            pauses_ms=[item.pause_after_ms for item in plan],
            speech_rate=get_speech_rate("qwen3"))
        try:
            import soundfile as sf
            ref_wav, _ = sf.read(ref_str, dtype="float32", always_2d=True)
            ref_mono = ref_wav.mean(axis=1)
            ref_act = ref_mono[np.abs(ref_mono) > 0.005]
            target_rms = float(np.sqrt(np.mean((ref_act if ref_act.size else ref_mono) ** 2)))
        except Exception:
            target_rms = 0.0
        if target_rms > 1e-4 and samples.size:
            act = samples[np.abs(samples) > 0.005]
            cur_rms = float(np.sqrt(np.mean((act if act.size else samples) ** 2)))
            if cur_rms > 1e-6:
                samples = samples * (target_rms / cur_rms)
                peak = float(np.max(np.abs(samples)))
                if peak > 0.92:
                    samples = samples * (0.92 / peak)
                samples = samples.astype(np.float32)
        return samples, int(rate)
