# Run, release and recover

Use `main` and your `qwen3` environment. The full model environment has not been validated here. Install runtime requirements in that environment only; investigate resolution failures rather than creating model services.

```bash
cd Speech-cloning
git switch main
conda activate qwen3
python -m pip install -r backend/requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
```

Configure backend/.env from backend/.env.example with a private random API_TOKEN and persistent absolute VOICE_STUDIO_DATA and REFERENCE_DIR paths. The application login uses that shared access token. Do not put tokens in VITE variables. For an explicitly local, token-free development session:

```bash
export STUDIO_ENV=development
export ALLOW_INSECURE_LOCAL=1
export PRELOAD_MODELS=0
cd backend
python -m uvicorn backend:app --host 127.0.0.1 --port 8000 --workers 1
```

PRELOAD_MODELS=0 delays model loading until generation; it does not disable models. The built frontend is served by the same backend after restart. For a GPU host, keep the same command and environment, configure MODEL_DEVICE=cuda:0 and enable preload if desired. GPU execution and model compatibility must pass the real-hardware gate before release.

For staging/production use STUDIO_ENV=staging or production, remove ALLOW_INSECURE_LOCAL, provide API_TOKEN of at least 32 characters, COOKIE_SECURE=1, WEB_CONCURRENCY=1 and explicit HTTPS CORS_ORIGINS. Bind the backend to loopback behind the TLS proxy. Adapt deploy/Caddyfile and deploy/voice-studio.service; increase TimeoutStopSec for real inference duration. Never run multiple backend instances against the same data directory. HTTPS termination and access restrictions must be verified on the actual host.

GitHub Pages requires VITE_API_URL set at frontend build time to the backend's HTTPS origin. CORS_ORIGINS contains the frontend origin, e.g. https://sandeep848.github.io, without the repository path. Check browser cookie policy for cross-site hosting. Models, reference audio and the database are never hosted by Pages.

## Release prerequisites

Run **GitHub Pages frontend** manually from `main`. It builds and publishes after central CI passes on GitHub-hosted runners. Set the repository Actions variable `VITE_API_URL` to the backend’s HTTPS origin before running the workflow. When a temporary tunnel URL changes, update the variable and run the workflow again.

Run **Real model release validation** from `main` before releasing backend or model changes. In GitHub Actions it uses a trusted Linux x64 GPU runner labeled `voice-studio-models` and reads the `model-validation` environment without creating a deployment record. Configure environment reviewers and the reference-file variables, and install the full model runtime and `pip-audit` on the runner.

You can also run the same validation directly on the UTN GPU host from the repository root in the `qwen3` environment. Use the actual paths to a consented German reference WAV and matching transcript on that host.

```bash
MODEL_DEVICE=cuda:0 ENABLE_WHISPER=1 ENABLE_ECAPA=1 ENABLE_SCOREQ=1 ENABLE_DNSMOS=1 \
SMOKE_REFERENCE_AUDIO=/absolute/path/to/reference.wav \
SMOKE_REFERENCE_TEXT=/absolute/path/to/reference.txt \
python scripts/model_smoke.py --report model-smoke.json
python -m pip_audit --format cyclonedx-json --output runtime-sbom.json
```

Routine CI uses hosted CPU runners. It does not execute expensive TTS inference. Review the exact SHA's Final checks, model-smoke report, full installed-runtime audit/SBOM, static/security findings, staging evidence and backup before approving a release. No backend target or automatic backend production deployment is configured.

## Offline backup and restoration

Stop admissions, wait for inference/evaluation to finish, and stop the API. The --service-stopped flag is an operator assertion; the script cannot prove that no other process is writing. Keep snapshots private and outside Git.

```bash
python scripts/backup.py backup /srv/voice-studio/data /srv/backups/voice-studio-2026-11-21 --service-stopped
python scripts/backup.py restore /srv/backups/voice-studio-2026-11-21 /srv/voice-studio/restored-data --service-stopped
```

Backup uses SQLite's backup API and copies referenced immutable audio with checksums. Restore verifies checksums/integrity, refuses an existing destination, and relocates stored reference/output paths. Separately protect backend/.env, external reference-directory audio/transcript pairs, checkpoint versions and runtime lock/provenance. Snapshots include private data and session state; secure permissions and retention are operator responsibilities. No automatic deletion policy was introduced.

## Staging and rollback rehearsal

Provision isolated staging with synthetic/authorized data, HTTPS and its own token/data paths. Test readiness, login/logout/replay, references, all models, metrics, audio downloads, exports, ratings, duplicate submissions, restart and backup restore. Readiness returns 503 until all three actual model engines are loaded; importability alone does not count as loaded. It is protected by API authentication and is not a voice-quality test.

Record the previous release SHA, Python/package and checkpoint versions, database/audio snapshot and frontend artifact. To roll back: stop admissions, drain/stop the API, restore the previous code and environment; when schema/data compatibility requires it, restore the matching database/audio snapshot into a new directory and switch VOICE_STUDIO_DATA. Rebuild/restore the previous frontend artifact if its contract changed. Verify readiness and an authorized real generation before reopening access. Reverting code does not undo migrations. No live staging or rollback rehearsal was possible in this environment.
