"""Non-sensitive job identity and content checks for new Studio cache entries."""

import hashlib
import json
import os
import time
from pathlib import Path


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS job_provenance (
        job_id TEXT PRIMARY KEY, detail TEXT NOT NULL, reused_from TEXT, output_hash TEXT)""")
    c.execute("INSERT OR IGNORE INTO schema_versions VALUES (2,?)", (time.time(),))


def checksum(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def job_identity(model, reference, text, transcript, language):
    # Include the complete inference environment by hash, never export paths or tokens.
    keys = {
        "MAX_INTERNAL_PAUSE_MS",
        "MODEL_DEVICE",
        "SPEECH_RATE",
        "COMMA_PAUSE_MS",
        "SENTENCE_PAUSE_MS",
        "SPLIT_ON_COMMA",
        "PARAGRAPH_PAUSE_MS",
        "CONTINUATION_PAUSE_MS",
        "VOICE_STUDIO_MODEL_CACHE",
        "TTS_HOME",
        "HF_HOME",
        "COSYVOICE_SOURCE",
    }
    settings = {
        k: v
        for k, v in os.environ.items()
        if k.startswith(("QWEN_", "XTTS_", "COSY_")) or k in keys
    }
    record = {
        "profile": "studio-v9",
        "model": model,
        "reference_sha256": reference,
        "language": language,
        "text_sha256": checksum(text),
        "transcript_sha256": checksum(transcript),
        "settings_sha256": checksum(json.dumps(settings, sort_keys=True)),
        "cache_version": os.getenv("MODEL_CACHE_VERSION", "13"),
    }
    encoded = json.dumps(record, sort_keys=True)
    return checksum(encoded), encoded


def verify_cached(c, row):
    item = c.execute(
        "SELECT output_hash FROM job_provenance WHERE job_id=?", (row["id"],)
    ).fetchone()
    if not item or not item[0]:
        return False
    try:
        with Path(row["output"]).open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == item[0]
    except OSError:
        return False


def save_job(c, job_id, detail, source):
    c.execute(
        """INSERT INTO job_provenance VALUES (?,?,?,
        (SELECT output_hash FROM job_provenance WHERE job_id=?))""",
        (job_id, detail, source, source),
    )
