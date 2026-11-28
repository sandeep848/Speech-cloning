"""Strict PCM validation and atomic files shared by uploads and inference."""
import io
import os
import tempfile
import wave
from pathlib import Path


def validate_pcm(content, minimum=0.25, maximum=120):
    with wave.open(io.BytesIO(content), 'rb') as reader:
        rate, frames = reader.getframerate(), reader.getnframes()
        channels, width = reader.getnchannels(), reader.getsampwidth()
        if rate < 8000 or rate > 192000 or channels not in (1, 2) or width not in (1, 2, 3, 4):
            raise ValueError('Unsupported PCM format')
        if not minimum <= frames / rate <= maximum:
            raise ValueError('Invalid recording duration')
        if len(reader.readframes(frames)) != frames * channels * width:
            raise ValueError('Truncated PCM data')
    return rate, frames


def atomic_write(path, content):
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def adjust_silent_pauses(path: Path, target_seconds: float) -> bytes | None:
    """Change only runs of digital silence. Keep the original if the target cannot be reached."""
    import numpy as np

    with wave.open(str(path), "rb") as original:
        channels = original.getnchannels()
        rate = original.getframerate()
        frames = original.getnframes()
        target = round(target_seconds * rate)
        max_frames = (16 * 1024 * 1024) // (2 * channels)
        if original.getsampwidth() != 2 or not 0 < min(frames, target) <= max(frames, target) <= max_frames:
            return None
        if frames == target:
            return None
        pcm = original.readframes(frames)
    if len(pcm) != frames * channels * 2:
        return None

    silent = np.all(np.frombuffer(pcm, dtype="<i2").reshape(frames, channels) == 0, axis=1)
    edges = np.flatnonzero(np.diff(silent, prepend=False, append=False))
    min_pause = max(1, round(0.08 * rate))
    pauses = [(int(start), int(end)) for start, end in zip(edges[::2], edges[1::2])
              if end - start >= min_pause]
    if not pauses:
        return None

    remaining = abs(target - frames)
    changed = []
    bytes_per_frame = 2 * channels
    cursor = 0
    for start, end in pauses:
        length = end - start
        # Retain at least 80 ms when shortening. At most double each pause when extending.
        capacity = length - min_pause if target < frames else length
        adjustment = min(remaining, capacity)
        if not adjustment:
            continue
        replacement_frames = length - adjustment if target < frames else length + adjustment
        changed.extend((pcm[cursor * bytes_per_frame:start * bytes_per_frame],
                        bytes(replacement_frames * bytes_per_frame)))
        cursor = end
        remaining -= adjustment
        if remaining == 0:
            break
    if remaining:
        return None

    changed.append(pcm[cursor * bytes_per_frame:])
    result = io.BytesIO()
    with wave.open(result, "wb") as preview:
        preview.setparams((channels, 2, rate, target, "NONE", "not compressed"))
        preview.writeframes(b"".join(changed))
    return result.getvalue()
