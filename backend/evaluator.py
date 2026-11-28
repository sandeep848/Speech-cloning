"""Full measurement pipeline: Duration, Latency, RTF, Whisper WER/CER, SpeechBrain ECAPA similarity, and ScoreQ quality."""

from __future__ import annotations
import math
import os
import shutil
import wave
from pathlib import Path

EVAL_MODELS_DIR = Path(__file__).resolve().parent / "models" / "evaluators"


def _prosody_and_loudness_metrics(output: str, reference: str) -> list[tuple[str, float, str]]:
    """Compute non-redundant comparison metrics: Pitch & Prosody Similarity and Loudness Deviation (dB)."""
    import numpy as np
    import soundfile as sf

    out_wav, out_sr = sf.read(output, dtype="float32", always_2d=True)
    ref_wav, ref_sr = sf.read(reference, dtype="float32", always_2d=True)
    out_mono = out_wav.mean(axis=1)
    ref_mono = ref_wav.mean(axis=1)
    if not out_mono.size or not ref_mono.size:
        return []

    def _active_dbfs(sig):
        active = sig[np.abs(sig) > 0.005]
        pool = active if active.size else sig
        rms = float(np.sqrt(np.mean(pool ** 2)))
        return 20.0 * math.log10(max(rms, 1e-7))

    out_dbfs = _active_dbfs(out_mono)
    ref_dbfs = _active_dbfs(ref_mono)
    loudness_diff_db = float(round(abs(out_dbfs - ref_dbfs), 3))

    def _pitch_and_energy_stats(sig, sr):
        win = max(1, int(sr * 0.03))
        hop = max(1, int(sr * 0.015))
        if len(sig) < win:
            return None
        min_lag = max(1, int(sr / 400.0))
        max_lag = min(win - 1, int(sr / 75.0))
        if max_lag <= min_lag:
            return None
        f0s = []
        energies = []
        sig_rms = float(np.sqrt(np.mean(sig ** 2)))
        thresh = max(1e-4, sig_rms * 0.15)
        for start in range(0, len(sig) - win + 1, hop):
            frame = sig[start : start + win]
            f_rms = float(np.sqrt(np.mean(frame ** 2)))
            if f_rms < thresh:
                continue
            energies.append(f_rms)
            centered = frame - float(np.mean(frame))
            denom = float(np.sum(centered * centered))
            if denom <= 1e-9:
                continue
            ac = np.correlate(centered, centered, mode="full")[win - 1 :]
            search = ac[min_lag : max_lag + 1]
            if not search.size:
                continue
            best_idx = int(np.argmax(search))
            peak_corr = float(search[best_idx]) / denom
            if peak_corr >= 0.25:
                lag = min_lag + best_idx
                f0s.append(float(sr) / lag)
        if not f0s:
            return None
        f0_arr = np.asarray(f0s, dtype=np.float64)
        f0_med = float(np.median(f0_arr))
        if len(f0_arr) > 1:
            diffs = np.abs(np.diff(f0_arr)) / np.maximum(f0_arr[:-1], 1.0)
            smooth = float(np.mean(diffs < 0.08))
        else:
            smooth = 1.0
        total_frames = max(1, (len(sig) - win) // hop + 1)
        act_ratio = float(len(energies) / total_frames)
        return f0_med, smooth, act_ratio

    out_stats = _pitch_and_energy_stats(out_mono, out_sr)
    ref_stats = _pitch_and_energy_stats(ref_mono, ref_sr)
    if out_stats is not None and ref_stats is not None:
        out_f0, out_smooth, out_act = out_stats
        ref_f0, ref_smooth, ref_act = ref_stats
        smooth_sim = math.exp(-abs(out_smooth - ref_smooth) / 0.14)
        rhythm_sim = math.exp(-abs(out_act - ref_act) / 0.28)
        reg_sim = math.exp(-abs(out_f0 - ref_f0) / max(ref_f0, 180.0))
        prosody_sim = float(round(0.45 * smooth_sim + 0.40 * rhythm_sim + 0.15 * reg_sim, 3))
        return [
            ("prosody_similarity", prosody_sim, "f0-smoothness-activity-v2"),
            ("loudness_diff_db", loudness_diff_db, "active-rms-dbfs"),
        ]

    return [("loudness_diff_db", loudness_diff_db, "active-rms-dbfs")]


class Evaluator:
    def __init__(self):
        self.asr = None
        self.speaker = None
        self.scoreq = None
        self.errors = {}
        EVAL_MODELS_DIR.mkdir(parents=True, exist_ok=True)

        # Keep ASR/speaker scoring away from GPU synthesis unless explicitly
        # requested. Metric computation remains unchanged on either device.
        device = os.getenv("EVAL_DEVICE", "cpu")
        if device == "auto":
            from models import select_device
            device = select_device("MODEL_DEVICE")

        if os.getenv("ENABLE_WHISPER", "1") == "1":
            try:
                import whisper

                whisper_dir = EVAL_MODELS_DIR / "whisper"
                whisper_dir.mkdir(parents=True, exist_ok=True)
                model_name = os.getenv("WHISPER_MODEL", "base")
                user_cache = Path.home() / ".cache/whisper" / f"{model_name}.pt"
                local_pt = whisper_dir / f"{model_name}.pt"
                if not local_pt.is_file() and user_cache.is_file():
                    try:
                        local_pt.symlink_to(user_cache)
                    except OSError:
                        shutil.copy2(user_cache, local_pt)
                self.asr = whisper.load_model(
                    model_name, device=device, download_root=str(whisper_dir)
                )
            except Exception as e:
                self.errors["asr"] = str(e)

        if os.getenv("ENABLE_ECAPA", "1") == "1":
            try:
                from speechbrain.inference.speaker import EncoderClassifier

                ecapa_dir = Path(
                    os.getenv("ECAPA_CACHE", str(EVAL_MODELS_DIR / "ecapa"))
                )
                ecapa_dir.mkdir(parents=True, exist_ok=True)
                self.speaker = EncoderClassifier.from_hparams(
                    source="speechbrain/spkrec-ecapa-voxceleb",
                    savedir=str(ecapa_dir),
                    run_opts={"device": device},
                )
            except Exception as e:
                self.errors["ecapa"] = str(e)

        if os.getenv("ENABLE_SCOREQ", "1") == "1":
            try:
                import scoreq
                import soundfile as sf
                import torch
                from scipy.signal import resample_poly

                scoreq_dir = EVAL_MODELS_DIR / "scoreq"
                scoreq_dir.mkdir(parents=True, exist_ok=True)
                user_onnx_dir = Path.home() / ".cache/scoreq/onnx-models"
                user_onnx_dir.mkdir(parents=True, exist_ok=True)
                # Sync any bundled ONNX files between backend/models/evaluators/scoreq and ~/.cache/scoreq
                for src_dir, dst_dir in (
                    (user_onnx_dir, scoreq_dir),
                    (scoreq_dir, user_onnx_dir),
                ):
                    for onnx_file in src_dir.glob("*.onnx"):
                        target = dst_dir / onnx_file.name
                        if not target.exists():
                            try:
                                target.symlink_to(onnx_file)
                            except OSError:
                                shutil.copy2(onnx_file, target)

                domain = os.getenv("SCOREQ_DOMAIN", "natural")
                sq = scoreq.Scoreq(data_domain=domain, mode="nr", use_onnx=True)
                for onnx_file in user_onnx_dir.glob("*.onnx"):
                    target = scoreq_dir / onnx_file.name
                    if not target.exists():
                        try:
                            target.symlink_to(onnx_file)
                        except OSError:
                            shutil.copy2(onnx_file, target)

                # Use soundfile for reliable WAV loading across all torchaudio versions
                def _load_processing(filepath, target_sr=16000):
                    audio, sr = sf.read(filepath, dtype="float32", always_2d=True)
                    audio = audio.mean(axis=1)
                    if sr != target_sr:
                        g = math.gcd(sr, target_sr)
                        audio = resample_poly(
                            audio, target_sr // g, sr // g
                        ).astype("float32")
                    return torch.from_numpy(audio).unsqueeze(0)

                sq.load_processing = _load_processing
                self.scoreq = sq
            except Exception as e:
                self.errors["scoreq"] = str(e)

        self.dnsmos = None
        if os.getenv("ENABLE_DNSMOS", "1") == "1":
            try:
                import onnxruntime as ort

                dnsmos_dir = EVAL_MODELS_DIR / "dnsmos"
                dnsmos_dir.mkdir(parents=True, exist_ok=True)
                dnsmos_file = dnsmos_dir / "sig_bak_ovr.onnx"
                if not dnsmos_file.is_file():
                    from huggingface_hub import hf_hub_download

                    dl = hf_hub_download(
                        repo_id="anchor-flux/dnsmos-onnx",
                        filename="sig_bak_ovr.onnx",
                        local_dir=str(dnsmos_dir),
                    )
                    dnsmos_file = Path(dl)

                opts = ort.SessionOptions()
                opts.inter_op_num_threads = 2
                opts.intra_op_num_threads = 2
                self.dnsmos = ort.InferenceSession(
                    str(dnsmos_file),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
            except Exception as e:
                self.errors["dnsmos"] = str(e)

        self.initialization_errors = dict(self.errors)

    def evaluate(self, output: str, reference: str, text: str, elapsed: float, ttft_ms: float | None = None):
        self.errors = dict(self.initialization_errors)
        measures = []
        with wave.open(output, "rb") as w:
            duration = w.getnframes() / w.getframerate()
        measures.append(("duration_s", duration, "wav"))
        measures.append(("latency_s", elapsed, "clock"))
        if duration:
            measures.append(("rtf", elapsed / duration, "clock"))
            if elapsed > 0:
                measures.append(("rtfx", duration / elapsed, "clock"))

        try:
            measures.extend(_prosody_and_loudness_metrics(output, reference))
        except Exception:
            pass

        # Non-streaming engines do not expose token latency. Only report an
        # observed completed-audio-chunk time when the adapter recorded one.
        from models import get_timing
        first_audio = ttft_ms if ttft_ms is not None else get_timing(output, "first_audio_ms")
        if first_audio is not None:
            measures.append(("first_audio_ms", first_audio, "clock-first-audio-chunk"))

        if self.asr:
            try:
                import jiwer

                transcription = self.asr.transcribe(output, fp16=False).get("text", "")
                normalizer = jiwer.Compose(
                    [
                        jiwer.ToLowerCase(),
                        jiwer.RemovePunctuation(),
                        jiwer.RemoveMultipleSpaces(),
                        jiwer.Strip(),
                    ]
                )
                norm_text = normalizer(text)
                norm_trans = normalizer(transcription)
                measures.extend(
                    [
                        (
                            "wer",
                            float(jiwer.wer(norm_text, norm_trans)),
                            "whisper+jiwer",
                        ),
                        (
                            "cer",
                            float(jiwer.cer(norm_text, norm_trans)),
                            "whisper+jiwer",
                        ),
                    ]
                )
            except Exception as e:
                self.errors["accuracy"] = str(e)
        if self.speaker:
            try:
                import torch
                import soundfile
                from scipy.signal import resample_poly

                def embed(path):
                    a, s = soundfile.read(path, always_2d=True)
                    a = a.mean(axis=1)
                    if s != 16000:
                        g = math.gcd(s, 16000)
                        a = resample_poly(a, 16000 // g, s // g)
                    return self.speaker.encode_batch(
                        torch.tensor(
                            a, dtype=torch.float32, device=self.speaker.device
                        ).unsqueeze(0)
                    ).flatten()

                a = embed(output)
                b = embed(reference)
                measures.append(
                    (
                        "ecapa_similarity",
                        float(torch.nn.functional.cosine_similarity(a, b, dim=0)),
                        "speechbrain-ecapa",
                    )
                )
            except Exception as e:
                self.errors["speaker"] = str(e)

        # True FFE requires time-aligned recordings of the same utterance.
        # A cloning reference usually contains different words, so omit FFE.

        if self.scoreq:
            try:
                score = self.scoreq.predict(test_path=output, ref_path=None)
                if isinstance(score, (list, tuple)):
                    score = score[0]
                if hasattr(score, "item"):
                    score = score.item()
                measures.append(("scoreq", float(score), "scoreq"))
            except Exception as e:
                self.errors["scoreq_predict"] = str(e)

        if self.dnsmos:
            try:
                import soundfile as sf
                import librosa
                import numpy as np

                wav, sr = sf.read(output)
                if wav.ndim > 1:
                    wav = wav.mean(axis=1)
                if sr != 16000:
                    wav = librosa.resample(wav, orig_sr=sr, target_sr=16000)

                CHUNK = 144160
                if len(wav) < CHUNK:
                    padded = np.pad(wav, (0, CHUNK - len(wav)))
                    chunks = [padded]
                else:
                    hop = CHUNK // 2
                    chunks = []
                    for i in range(0, len(wav) - CHUNK + 1, hop):
                        chunks.append(wav[i : i + CHUNK])
                    if len(wav) % hop != 0:
                        chunks.append(wav[-CHUNK:])

                batch = np.array(chunks, dtype=np.float32)
                out = self.dnsmos.run(None, {self.dnsmos.get_inputs()[0].name: batch})[0]
                avg = out.mean(axis=0)
                measures.append(("dnsmos_sig", float(round(avg[0], 3)), "dnsmos-p835"))
                measures.append(("dnsmos_bak", float(round(avg[1], 3)), "dnsmos-p835"))
                measures.append(("dnsmos_ovrl", float(round(avg[2], 3)), "dnsmos-p835"))
            except Exception as e:
                self.errors["dnsmos_predict"] = str(e)

        return measures
