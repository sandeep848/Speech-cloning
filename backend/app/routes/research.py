"""Safe study review for trusted Studio users and narrowly scoped listening invitations."""

import json
import os
import re
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

from app.db.connection import connect
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from research.listening import token_hash
from research.protocol import MODELS, NOTES, cases, choices
from research.storage import digest


class Scores(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    naturalness: int = Field(ge=1, le=5)
    similarity: int = Field(ge=1, le=5)
    intelligibility: int = Field(ge=1, le=5)


def routes(data):
    router = APIRouter(prefix="/api")

    def enabled():
        return os.getenv("ENABLE_RESEARCH") == "1"

    def directory():
        return Path(os.getenv("RESEARCH_DIR", data / "research")).resolve()

    def listening():
        return directory() / "listening"

    @router.get("/features")
    def features():
        return {"research": enabled()}

    def ensure_enabled():
        if not enabled():
            raise HTTPException(404, "Research is disabled")

    def archive(run, profile):
        ensure_enabled()
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", run) or profile not in (
            "acoustic",
            "studio",
            "paper",
        ):
            raise HTTPException(404, "Unknown report")
        path = directory() / run / (profile + ".zip")
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
            raise HTTPException(404, "Unknown report")
        return path

    @router.get("/research")
    def dashboard():
        ensure_enabled()
        from collections import Counter

        counts = Counter(c.stage for c in cases())
        stages = [
            {"number": n, "expected": counts.get(n), "note": note}
            for n, note in NOTES.items()
        ]
        reports = []
        if directory().is_dir():
            for folder in sorted(directory().iterdir()):
                if not folder.is_dir() or folder.is_symlink():
                    continue
                for profile in ("acoustic", "paper", "studio"):
                    if not (folder / (profile + ".zip")).is_file():
                        continue
                    try:
                        with zipfile.ZipFile(archive(folder.name, profile)) as z:
                            if z.getinfo("summary.json").file_size > 4_000_000:
                                continue
                            summary = json.loads(z.read("summary.json"))
                        reports.append(
                            {
                                "name": folder.name,
                                **{
                                    k: summary[k]
                                    for k in (
                                        "id",
                                        "expected",
                                        "counts",
                                        "complete",
                                        "metrics",
                                        "generation",
                                        "groups",
                                    )
                                },
                            }
                        )
                    except (
                        HTTPException,
                        OSError,
                        zipfile.BadZipFile,
                        ValueError,
                        KeyError,
                    ):
                        continue
        return {
            "stages": stages,
            "reports": reports,
            "models": [{"model": m, "decoding": choices(m)} for m in MODELS],
        }

    @router.get("/research/{run}/{profile}/export")
    def export(run: str, profile: str):
        path = archive(run, profile)
        return FileResponse(
            path, media_type="application/zip", filename=f"{run}-{profile}.zip"
        )

    @contextmanager
    def participant(request: Request):
        ensure_enabled()
        token = request.headers.get("authorization", "")
        db = listening() / "listening.sqlite3"
        if not re.fullmatch(r"Listen [A-Za-z0-9_-]{43}", token) or not db.is_file():
            raise HTTPException(401, "Invalid or expired invitation")
        with connect(db) as c:
            row = c.execute(
                "SELECT participant,consent FROM invites WHERE digest=? AND expires>?",
                (token_hash(token[7:]), time.time()),
            ).fetchone()
            if not row:
                raise HTTPException(401, "Invalid or expired invitation")
            yield c, row

    def current(auth):
        c, user = auth
        if not user["consent"]:
            raise HTTPException(403, "Confirm consent first")
        return c.execute(
            "SELECT * FROM assignments WHERE participant=? AND completed IS NULL ORDER BY position LIMIT 1",
            (user["participant"],),
        ).fetchone()

    @router.post("/listen/consent")
    def consent(request: Request):
        with participant(request) as auth:
            c, user = auth
            if not user["consent"]:
                c.execute(
                    "UPDATE invites SET consent=? WHERE participant=?",
                    (time.time(), user["participant"]),
                )
                c.execute(
                    "INSERT INTO audit VALUES ('consent',?,?)",
                    (user["participant"], time.time()),
                )
            return {"accepted": True}

    @router.get("/listen/next")
    def next_item(request: Request):
        with participant(request) as auth:
            c, user = auth
            row = current(auth)
            if not row:
                return {"done": True}
            total = c.execute(
                "SELECT COUNT(*) FROM assignments WHERE participant=?",
                (user["participant"],),
            ).fetchone()[0]
            return {
                "done": False,
                "number": row["position"] + 1,
                "total": total,
                "item": row["item"],
            }

    @router.get("/listen/{item}/{kind}")
    def sound(item: str, kind: str, request: Request):
        with participant(request) as auth:
            row = current(auth)
            if not row or row["item"] != item or kind not in ("clip", "anchor"):
                raise HTTPException(404, "Sample unavailable")
            key = row[kind]
            if not re.fullmatch("[0-9a-f]{64}", key):
                raise HTTPException(404, "Sample unavailable")
            path = listening() / "media" / (key + ".wav")
            if path.is_symlink() or not path.is_file() or digest(path) != key:
                raise HTTPException(404, "Sample unavailable")
            return FileResponse(path, media_type="audio/wav")

    @router.post("/listen/{item}/rate")
    def rate(item: str, body: Scores, request: Request):
        with participant(request) as auth:
            c, user = auth
            row = current(auth)
            if not row or row["item"] != item:
                raise HTTPException(409, "This assignment is no longer active")
            changed = c.execute(
                """UPDATE assignments SET naturalness=?,similarity=?,intelligibility=?,completed=?
                WHERE item=? AND participant=? AND completed IS NULL""",
                (
                    body.naturalness,
                    body.similarity,
                    body.intelligibility,
                    time.time(),
                    item,
                    user["participant"],
                ),
            )
            if changed.rowcount != 1:
                raise HTTPException(409, "Rating already saved")
            c.execute(
                "INSERT INTO audit VALUES ('rate',?,?)",
                (user["participant"], time.time()),
            )
            return {"saved": True}

    return router
