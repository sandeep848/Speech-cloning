"""Small, portable and tamper-evident run directories. Never trust server paths from HTTP."""

import hashlib
import importlib.metadata
import json
import os
import platform
import tempfile
from contextlib import contextmanager
from pathlib import Path

from app.services.audio import atomic_write


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def encode(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


def identity(value):
    return hashlib.sha256(encode(value)).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, encode(value) + b"\n")


def freeze(path, value):
    if path.exists():
        if read(path) != value:
            raise ValueError(
                f"{path.name} changed. Use a fresh directory to preserve the original run."
            )
    else:
        write(path, value)


def environment(packages):
    versions = {}
    for package in packages:
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            continue
    return {
        "python": platform.python_version(),
        "platform": platform.system(),
        "packages": versions,
    }


def code_id(*paths):
    return identity([digest(p) for p in paths])


@contextmanager
def locked(run):
    """Single writer per run, released by the OS even when a process dies."""
    import filelock

    run.mkdir(parents=True, exist_ok=True)
    try:
        with filelock.FileLock(str(run / ".lock"), timeout=0):
            yield
    except filelock.Timeout as error:
        raise RuntimeError("Run is busy. Wait for the active writer.") from error


@contextmanager
def directory(destination):
    """Publish a complete folder or leave no visible record."""
    destination.parent.mkdir(exist_ok=True, parents=True)
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".partial-") as tmp:
        yield Path(tmp)
        os.rename(tmp, destination)


def manifest(run):
    plan = read(run / "plan.json")
    if identity(plan["design"]) != plan["id"]:
        raise ValueError("Run plan hash mismatch")
    for name, checksum in plan["design"]["files"].items():
        source = (run / "inputs" / name).resolve()
        if (
            not source.is_relative_to((run / "inputs").resolve())
            or digest(source) != checksum
        ):
            raise ValueError(f"Input hash mismatch: {name}")
    return plan


def checked_clip(run, plan, case):
    key = identity(case)
    path = run / "clips" / key
    if not path.exists():
        return None
    data = read(path / "record.json")
    if (
        data["id"] != key
        or data["plan"] != plan["id"]
        or data["case"] != case
        or data["runtime"] != identity(read(run / f"{case['model']}.json"))
    ):
        raise ValueError("Incompatible generation record")
    for name in ("raw.wav", "comparison.wav", "evaluation.wav"):
        if digest(path / name) != data["audio"][name]:
            raise ValueError(f"Audio hash mismatch for {key} {name}")
    return data
