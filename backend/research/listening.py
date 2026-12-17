"""Invite-only listening. Audio is copied to an isolated set, never served from a user path."""

import hashlib
import secrets
import time
from collections import defaultdict
from statistics import mean

from app.db.connection import connect
from app.services.agreement import pairwise

from .storage import checked_clip, digest, identity, locked, manifest

CATEGORIES = ("naturalness", "similarity", "intelligibility")


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS invites (
              participant TEXT PRIMARY KEY, digest TEXT UNIQUE, study TEXT, expires REAL, consent REAL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS assignments (
              item TEXT PRIMARY KEY, participant TEXT, position INTEGER, clip TEXT, anchor TEXT,
              trial TEXT, model TEXT, condition TEXT, stage INTEGER, completed REAL,
              naturalness INTEGER, similarity INTEGER, intelligibility INTEGER,
              UNIQUE(participant,position))""")
    c.execute(
        "CREATE TABLE IF NOT EXISTS audit (event TEXT, participant TEXT, created REAL)"
    )


def invite(run, root, number, limit, days, *, consented=False, stage=1):
    if (
        not consented
        or not 1 <= number <= 200
        or not 1 <= limit <= 100
        or not 1 <= days <= 90
    ):
        raise ValueError(
            "Confirm permission to share with listeners and provide bounded counts"
        )
    root.mkdir(exist_ok=True, parents=True)
    media = root / "media"
    media.mkdir(exist_ok=True)
    with locked(run):
        plan = manifest(run)
        available = defaultdict(list)
        for case in plan["design"]["cases"]:
            if case["stage"] == stage:
                record = checked_clip(run, plan, case)
                if record:
                    available[case["model"]].append(record)
        if sum(map(len, available.values())) < limit:
            raise ValueError(
                "The chosen stage needs more generated clips. Reduce --items."
            )
        # Choose one shared subset, balanced across available engines, then independently shuffle per participant.
        rng = secrets.SystemRandom()
        for records in available.values():
            rng.shuffle(records)
        subset = []
        while len(subset) < limit:
            models = list(available)
            rng.shuffle(models)
            for model in models:
                if available[model] and len(subset) < limit:
                    subset.append(available[model].pop())

        def store(path):
            from app.services.audio import atomic_write

            key = digest(path)
            target = media / (key + ".wav")
            if not target.exists():
                atomic_write(target, path.read_bytes())
            if digest(target) != key:
                raise ValueError("Corrupt listening asset")
            return key

        entries = []
        for item in subset:
            case = item["case"]
            anchor = (
                run
                / "inputs"
                / ("anchor.wav" if stage != 4 else case["speaker"] + "_anchor.wav")
            )
            if not anchor.exists():
                raise ValueError("Listening requires a fixed speaker anchor")
            entries.append(
                (
                    store(run / "clips" / item["id"] / "evaluation.wav"),
                    store(anchor),
                    item["id"],
                    case["model"],
                    case["condition"],
                    stage,
                )
            )
        tokens = []
        with connect(root / "listening.sqlite3") as c:
            migrate(c)
            for _ in range(number):
                participant = secrets.token_hex(12)
                token = secrets.token_urlsafe(32)
                c.execute(
                    "INSERT INTO invites VALUES (?,?,?,?,NULL)",
                    (
                        participant,
                        token_hash(token),
                        identity([plan["id"], [e[2] for e in entries]]),
                        time.time() + days * 86400,
                    ),
                )
                c.execute(
                    "INSERT INTO audit VALUES ('invite',?,?)",
                    (participant, time.time()),
                )
                for index, entry in enumerate(rng.sample(entries, len(entries))):
                    c.execute(
                        """INSERT INTO assignments (item,participant,position,clip,anchor,trial,model,condition,stage)
                              VALUES (?,?,?,?,?,?,?,?,?)""",
                        (secrets.token_hex(16), participant, index, *entry),
                    )
                tokens.append({"participant": participant, "code": token})
        return tokens


def results(root):
    with connect(root / "listening.sqlite3") as c:
        migrate(c)
        rows = c.execute("""SELECT study,participant,position,trial,model,condition,stage,naturalness,similarity,intelligibility
                          FROM assignments JOIN invites USING(participant) WHERE completed IS NOT NULL""").fetchall()
    groups = defaultdict(list)
    for row in rows:
        groups[row["study"]].append(dict(row))
    output = []
    for study, records in groups.items():
        by_group = defaultdict(list)
        for row in records:
            by_group[(row["model"], row["condition"])].append(row)
        means = []
        for (model, condition), scores in by_group.items():
            means.append(
                {
                    "model": model,
                    "condition": condition,
                    "items": len(scores),
                    "listeners": len({r["participant"] for r in scores}),
                    **{k: mean(r[k] for r in scores) for k in CATEGORIES},
                }
            )
        pairs = {
            key: pairwise(
                [
                    {"job_id": r["trial"], "rater": r["participant"], "rating": r[key]}
                    for r in records
                ]
            )
            for key in CATEGORIES
        }
        output.append(
            {"study": study, "ratings": records, "summary": means, "agreement": pairs}
        )
    return output


def expire(root, participant=None, *, delete=False):
    """Revoke one participant or remove expired responses and unreferenced media offline."""
    with connect(root / "listening.sqlite3") as c:
        migrate(c)
        if participant:
            cursor = c.execute(
                "UPDATE invites SET expires=0 WHERE participant=?", (participant,)
            )
            if not cursor.rowcount:
                raise ValueError("Unknown participant")
            c.execute(
                "INSERT INTO audit VALUES ('revoke',?,?)", (participant, time.time())
            )
        if delete:
            c.execute(
                "DELETE FROM assignments WHERE participant IN (SELECT participant FROM invites WHERE expires<=?)",
                (time.time(),),
            )
            c.execute("DELETE FROM invites WHERE expires<=?", (time.time(),))
            c.execute(
                "DELETE FROM audit WHERE participant NOT IN (SELECT participant FROM invites)"
            )
            keep = {
                r[0]
                for r in c.execute(
                    "SELECT clip FROM assignments UNION SELECT anchor FROM assignments"
                )
            }
    if delete:
        for path in (root / "media").glob("*.wav"):
            if path.stem not in keep:
                path.unlink()
