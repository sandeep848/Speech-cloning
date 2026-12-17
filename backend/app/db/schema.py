"""Idempotent, additive migration of Studio workspaces."""

from app.repositories import jobs as job_repository
from app.services.provenance import migrate


def initialize(c):
    c.execute(
        "CREATE TABLE IF NOT EXISTS references_audio (id TEXT PRIMARY KEY, sha256 TEXT, filename TEXT, path TEXT, created REAL)"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS batches (id TEXT PRIMARY KEY, text TEXT, reference_id TEXT, created REAL)"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, batch_id TEXT, model_id TEXT, status TEXT, output TEXT, error TEXT, created REAL, updated REAL, cache_key TEXT)"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS metrics (job_id TEXT, name TEXT, value REAL, evaluator TEXT, PRIMARY KEY(job_id,name))"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS evaluation_runs (job_id TEXT PRIMARY KEY, status TEXT, error TEXT, updated REAL)"
    )
    for column in ("started_at", "runtime_seconds"):
        existing_columns = {r["name"] for r in c.execute("PRAGMA table_info(jobs)")}
        if column not in existing_columns:
            c.execute(f"ALTER TABLE jobs ADD COLUMN {column} REAL")
    job_repository.migrate(c)
    c.execute(
        "CREATE TABLE IF NOT EXISTS generation_requests (key TEXT PRIMARY KEY, fingerprint TEXT, response TEXT)"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS reference_profiles (id INTEGER PRIMARY KEY CHECK(id=1), reference_id TEXT, transcript TEXT NOT NULL DEFAULT '', updated REAL)"
    )
    c.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    c.execute(
        "CREATE TABLE IF NOT EXISTS human_ratings (job_id TEXT, rater TEXT, category TEXT, rating INTEGER, PRIMARY KEY(job_id,rater,category))"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS evaluation_errors (job_id TEXT, name TEXT, reason TEXT, PRIMARY KEY(job_id,name))"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS batch_runs (id TEXT PRIMARY KEY, params TEXT, created REAL)"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS batch_generations (batch_id TEXT, generation_id TEXT, PRIMARY KEY(batch_id,generation_id))"
    )
    migrate(c)
