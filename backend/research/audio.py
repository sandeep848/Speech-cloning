"""Offline analysis only. The live playback and generation paths are unchanged."""

from math import gcd

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly


def mono(path, rate=24000):
    signal, sr = sf.read(path, always_2d=True, dtype="float64")
    y = signal.mean(axis=1)
    if sr != rate:
        factor = gcd(sr, rate)
        y = resample_poly(y, rate // factor, sr // factor)
    if len(y) < 0.4 * rate or not np.isfinite(y).all() or not np.any(y):
        raise ValueError("Expected finite non-silent audio of at least 400 ms")
    return y


def normalized(y, sr):
    import pyloudnorm

    loudness = pyloudnorm.Meter(sr).integrated_loudness(y)
    if not np.isfinite(loudness):
        raise ValueError("Cannot measure integrated loudness")
    return y * min(10 ** ((-23.0 - loudness) / 20), 0.98 / np.max(np.abs(y)))


def scale_pitch(y, alpha):
    """Scale deviations around the voiced median in semitones, even for the PSOLA control."""
    import parselmouth
    from parselmouth.praat import call

    sound = parselmouth.Sound(y, sampling_frequency=24000)
    hz = sound.to_pitch(pitch_floor=60.0, pitch_ceiling=500.0).selected_array[
        "frequency"
    ]
    if not (hz > 0).any():
        raise ValueError("No voiced frames in pitch reference")
    center = np.median(hz[hz > 0])
    manipulation = call(sound, "To Manipulation", 0.01, 60.0, 500.0)
    tier = call(manipulation, "Extract pitch tier")
    for idx in range(1, call(tier, "Get number of points") + 1):
        instant = call(tier, "Get time from index", idx)
        value = call(tier, "Get value at index", idx)
        call(tier, "Remove point", idx)
        call(tier, "Add point", instant, float(center * (value / center) ** alpha))
    call([manipulation, tier], "Replace pitch tier")
    output = call(manipulation, "Get resynthesis (overlap-add)").values[0].copy()
    return output / max(1.0, np.max(np.abs(output)) / 0.999)


def save(path, y, rate, *, raw=False):
    data = np.asarray(y, dtype=np.float32).squeeze()
    if (
        data.ndim != 1
        or data.size == 0
        or not np.isfinite(data).all()
        or not np.any(data)
    ):
        raise ValueError("Expected finite non-silent mono audio")
    if rate < 8000 or rate > 192000 or (not raw and np.max(np.abs(data)) > 1):
        raise ValueError("Invalid sample rate or PCM clipping")
    sf.write(path, data, rate, subtype="FLOAT" if raw else "PCM_16")


def measure(path):
    """Robust pitch summary, interior pauses and voiced intensity-peak rate estimates."""
    import parselmouth

    snd = parselmouth.Sound(str(path))
    duration = float(snd.duration)
    pitch = snd.to_pitch(pitch_floor=60.0, pitch_ceiling=500.0)
    hz = pitch.selected_array["frequency"]
    voiced = hz[hz > 0]
    st = 12 * np.log2(voiced / 100)
    intensity = snd.to_intensity(minimum_pitch=50.0)
    values = intensity.values.ravel()
    threshold = max(np.percentile(values, 99) - 25, np.percentile(values, 1))
    breaks = np.flatnonzero(np.diff(values <= threshold, prepend=False, append=False))
    pauses = [
        (end - start) * intensity.dx
        for start, end in zip(breaks[::2], breaks[1::2])
        if start > 0 and end < len(values) and (end - start) * intensity.dx >= 0.1
    ]
    candidates = (
        np.where(
            (values[1:-1] > values[:-2])
            & (values[1:-1] >= values[2:])
            & (values[1:-1] > threshold + 2)
        )[0]
        + 1
    )
    peaks = []
    times = intensity.xs()
    pitch_times = pitch.xs()
    for i in candidates:
        if hz[np.argmin(abs(pitch_times - times[i]))] <= 0:
            continue
        if (
            peaks
            and min(values[i], values[peaks[-1]]) - values[peaks[-1] : i + 1].min() < 2
        ):
            if values[i] > values[peaks[-1]]:
                peaks[-1] = i
        else:
            peaks.append(i)
    silence = float(sum(pauses))
    return {
        "duration_s": duration,
        "median_f0_st": float(np.median(st)) if st.size else None,
        "pitch_spread_st": float(np.ptp(np.percentile(st, [10, 90])))
        if st.size
        else None,
        "voiced_fraction": voiced.size / max(hz.size, 1),
        "pause_count": len(pauses),
        "pause_prop": silence / duration,
        "mean_pause_s": silence / len(pauses) if pauses else 0.0,
        "estimated_syllables": len(peaks),
        "speech_rate": len(peaks) / duration,
        "articulation_rate": len(peaks) / max(duration - silence, 1e-6),
    }
