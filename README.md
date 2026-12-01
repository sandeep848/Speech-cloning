# Voice Comparison Studio

The `issues-and-fixes` branch uses one backend process, database-backed in-process jobs, explicit authentication configuration and revocable shared-workspace sessions. See [implementation status](docs/IMPLEMENTATION_STATUS.md), [architecture](docs/ARCHITECTURE.md), [security](docs/SECURITY.md), [tests](docs/TESTING.md), [current audit](docs/AUDIT_CURRENT.md) and [deployment/restore commands](docs/DEPLOYMENT.md). Real-model compatibility and production readiness require the outstanding verification in those documents.

Voice Comparison Studio is a unified single-environment benchmarking and evaluation platform for comparing three zero-shot voice-cloning Text-to-Speech (TTS) models side-by-side:

- **[Qwen3-TTS 12Hz 1.7B Base](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base)** (`qwen3`)
- **[Fun-CosyVoice3 0.5B](https://huggingface.co/FunAudioLLM/Fun-CosyVoice3-0.5B-2512)** (`cosyvoice3`)
- **[Coqui XTTS-v2](https://huggingface.co/coqui/XTTS-v2)** (`xtts-v2`)

It includes a FastAPI backend, a React + TypeScript frontend, punctuation-aware speech pacing, automated objective evaluation across 12 metrics, blind A/B/X subjective MOS testing, system hardware profiling (`system.json`), and a 15-script (5 Small, 5 Medium, 5 Long) CPU vs. GPU benchmark suite.

---

## Key Features

- **Unified Single-Environment Runtime**: Runs all 3 TTS engines and all metric evaluators in a single Python environment.
- **Natural Speech Pacing & Pause Control**:
  - Preserves full sentences by default and adds pauses at sentence endings (`260 ms`), paragraphs (`450 ms`), and long-phrase continuations (`90 ms`) while protecting decimal numbers (`1,85`), thousands separators (`65.000`), titles (`Dr.`, `Prof.`), and abbreviations.
  - Preserves native sample rates (`24 kHz`) and accounts for existing edge silence so pauses are never doubled.
- **Stabilized XTTS-v2 Cloning & Audio Normalization**:
  - Converts trailing clause commas/semicolons into clean terminal stops before GPT inference to reduce babbling and repeated phrases at clause boundaries. The adapter retries implausible chunks before returning an error.
  - Uses stable sampling defaults (`XTTS_TEMPERATURE=0.65`, `XTTS_TOP_P=0.85`, `XTTS_TOP_K=50`, `XTTS_REPETITION_PENALTY=10.0`).
  - Normalizes XTTS-v2 active-speech loudness to `0.064` RMS (`~-23.9 dBFS`, peak cap `0.85`) to match the reference voice and sibling models.
- **12 Non-Repeating Automated Comparison Metrics**:
  1. **Character Error Rate (`cer`)** — Whisper ASR + `jiwer` character accuracy
  2. **Word Error Rate (`wer`)** — Whisper ASR + `jiwer` word accuracy
  3. **Real-Time Factor (`rtf`)** — Synthesis time divided by audio duration (`< 1.0` is faster than real-time)
  4. **Inverse RTF (`rtfx`)** — Speed multiplier over real-time playback (`duration / latency`)
  5. **Time to First Audio Chunk (`first_audio_ms`)** — Latency until the first completed synthesis chunk
  6. **Speaker Similarity (`ecapa_similarity`)** — SpeechBrain ECAPA-TDNN cosine similarity against the reference speaker
  7. **ScoreQ Quality (`scoreq`)** — Neural no-reference perceptual MOS prediction
  8. **DNSMOS Overall (`dnsmos_ovrl`)** — ITU-T P.835 overall quality score
  9. **DNSMOS Signal (`dnsmos_sig`)** — ITU-T P.835 speech signal quality score
  10. **DNSMOS Background (`dnsmos_bak`)** — ITU-T P.835 background cleanliness score
  11. **Pitch & Prosody Similarity (`prosody_similarity`)** — Voiced $F_0$ pitch register, inflection spread, and dynamic energy contour similarity to the reference voice
  12. **Loudness Deviation (`loudness_diff_db`)** — Active-speech loudness deviation ($\Delta\text{dB}$) from the reference recording
- **Optional pause adjustment for comparison playback**. The player changes only runs of digital silence and falls back to the original when the target cannot be reached. Downloads, exports, and blind ratings use original audio.
- **15-Script Tiered CPU vs. GPU Benchmark & System Profiler**:
  - Evaluates **5 Small**, **5 Medium**, and **5 Long** scripts across GPU and CPU, saving generated WAVs, computing all 12 evaluation metrics, comparing GPU speedup/time saved, and logging system hardware and configuration to `system.json`.

---

## Project Structure

```text
Voice-Comparison-Studio-Final-Windows/
├── start.py                    # Single-command launcher (installs deps, builds UI, preloads models, starts server)
├── system_profile.py           # Hardware & runtime configuration inspector + isolated worker benchmark -> system.json
├── system.json                 # Generated system hardware, package, configuration, and benchmark report
├── backend/
│   ├── backend.py              # FastAPI server, SQLite persistence, job queue, and export APIs
│   ├── benchmark.py            # 15-script (5 Small, 5 Medium, 5 Long) CPU vs. GPU benchmark runner
│   ├── direct_inference.py     # Direct in-process synthesis interface
│   ├── doctor.py               # Non-destructive reference audio and model diagnostics
│   ├── evaluator.py            # Automated evaluation pipeline (Whisper, ECAPA, ScoreQ, DNSMOS, Prosody, Loudness)
│   ├── requirements.txt        # Production Python dependencies
│   ├── requirements-test.txt   # Lightweight CI test dependencies
│   ├── app/                    # Extracted config, DB connection, job repository, schemas, security, and audio/backup services
│   ├── models/
│   │   ├── __init__.py         # Model registry, silence trimming, waveform assembly, and timing logger
│   │   ├── pacing.py           # Punctuation-aware phrasing and speech-rate control
│   │   ├── qwen3/model.py      # Qwen3-TTS 1.7B adapter
│   │   ├── cosyvoice3/model.py # Fun-CosyVoice3 0.5B adapter
│   │   └── xtts_v2/model.py    # Coqui XTTS-v2 adapter with clause normalization & RMS leveling
│   ├── reference/              # Reference speaker audio (reference.wav) and transcript (reference.txt)
│   └── tests/                  # Pytest unit, boundary, pacing, performance, and API regression suite
├── frontend/
│   ├── src/App.tsx             # React + TypeScript comparison workspace, benchmark matrix, and blind MOS test
│   ├── src/api/                # Typed API client and shared response models
│   ├── src/components/         # AudioPlayer and ErrorBoundary components
│   ├── src/features/           # Evaluation metric definitions and generation presets
│   ├── src/style.css           # Studio styles
│   ├── tests/responsive.cjs    # Playwright responsive UI verification across 320px–1440px viewports
│   └── package.json            # Frontend build and test configuration
├── scripts/                    # Offline backup/restore, contract/structure checks, and real-model smoke gate
├── docs/                       # Architecture, security, testing, deployment, and audit documentation
└── deploy/                     # Production Caddyfile and systemd service templates
```

---

## Quick Start & Commands

Run all commands from the project root directory:

### 1. Start the Web Application
```bash
python start.py
```
Opens **http://127.0.0.1:8000** (use `python start.py --no-browser` on headless servers or `--port 8001` for a custom port).

### 2. Check System Configuration & Log to `system.json`
```bash
python system_profile.py
```
Inspects OS, CPU cores/threads, RAM, disk space, PyTorch/CUDA build, GPU model and VRAM, installed package versions, and active TTS settings, saving the report to `system.json`.

### 3. Run the 15-Script Benchmark (5 Small, 5 Medium, 5 Long) on GPU & CPU
```bash
# Benchmark all 3 models across all 15 German scripts on GPU and CPU:
python backend/benchmark.py --language German --devices gpu cpu --repetitions 1

# Benchmark all 3 models across all 15 English scripts on GPU and CPU:
python backend/benchmark.py --language English --devices gpu cpu --repetitions 1

# Benchmark a single model (e.g., XTTS-v2) on GPU and CPU:
python backend/benchmark.py --models xtts-v2 --devices gpu cpu --repetitions 1
```
- Saves all generated `.wav` files and `results.json` to `backend/data/benchmarks/<timestamp>/`.
- Logs per-generation timings to `backend/data/generation_timings.csv`.
- Updates `system.json` with the full benchmark records and CPU vs. GPU comparison summary.

### 4. Run Diagnostics & Automated Tests
```bash
# Check reference audio health and model availability:
python3 backend/doctor.py

# Run all backend unit and regression tests:
pytest backend/tests -q

# Check Python contract baselines and repository module boundaries:
python3 scripts/check_contracts.py && python3 scripts/check_structure.py

# Build, type-check, and run Playwright responsive UI tests:
npm --prefix frontend run build && npm --prefix frontend run test:responsive

# Run the real-model + evaluator smoke gate (requires weights & reference):
SMOKE_REFERENCE_AUDIO=backend/reference/reference.wav \
SMOKE_REFERENCE_TEXT=backend/reference/reference.txt \
python3 scripts/model_smoke.py --report /tmp/model-smoke.json
```

---

## Configuration Reference

Environment variables can be set in `backend/.env` or exported in the shell:

| Variable | Default | Description |
| --- | --- | --- |
| `GENERATION_LANGUAGE` | `German` | Default synthesis language (`German` or `English`) |
| `MODEL_DEVICE` | `auto` (`cuda:0` / `cpu`) | Target PyTorch device for TTS models |
| `EVAL_DEVICE` | `cpu` | Device used for evaluation models (`cpu`, `cuda:0`, or `auto`) |
| `SPLIT_ON_COMMA` | `0` | Split clauses at commas and insert `COMMA_PAUSE_MS` pause |
| `COMMA_PAUSE_MS` | `120` | Pause duration at commas, semicolons, and colons (ms) |
| `SENTENCE_PAUSE_MS` | `260` | Pause duration at sentence endings (`.`, `!`, `?`) (ms) |
| `PARAGRAPH_PAUSE_MS` | `450` | Pause duration between paragraphs (ms) |
| `CONTINUATION_PAUSE_MS` | `90` | Pause duration at word-bounded long-clause splits (ms) |
| `MAX_INTERNAL_PAUSE_MS` | `650` | Maximum internal silence gap retained inside a chunk (ms) |
| `XTTS_TEMPERATURE` | `0.65` | XTTS-v2 autoregressive GPT sampling temperature |
| `XTTS_TOP_P` | `0.85` | XTTS-v2 nucleus sampling threshold |
| `XTTS_TOP_K` | `50` | XTTS-v2 top-k sampling threshold |
| `XTTS_REPETITION_PENALTY` | `10.0` | XTTS-v2 token repetition penalty |
| `XTTS_TARGET_RMS` | `0.064` | Target active-speech RMS amplitude (`~-23.9 dBFS`) for XTTS-v2 |
| `XTTS_MAX_PEAK` | `0.85` | Peak amplitude ceiling for normalized XTTS-v2 audio |
| `QWEN_TEMPERATURE` | `0.75` | Qwen3-TTS sampling temperature |
| `QWEN_BATCH_SIZE` | `2` (CUDA) / `1` (CPU) | Phrase batch size for Qwen3-TTS after the first chunk |

---

## Reference Audio Guidelines

- **German default reference**: `backend/reference/reference.wav` and `backend/reference/reference.txt`
- **English reference**: `backend/reference/reference_en.wav` and `backend/reference/reference_en.txt`
- Use a clean, single-speaker mono or stereo PCM WAV clip (`0.25–120 seconds`, ideally `6–25 seconds`) with an exact word-for-word transcript.
