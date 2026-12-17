"""Report measured coverage and within-model paired differences, never invented findings."""

import csv
import io
import zipfile
from collections import Counter, defaultdict

import numpy as np
from app.services.audio import atomic_write

from .evaluate import PROFILES, cached
from .protocol import NOTES
from .storage import checked_clip, encode, identity, locked, manifest, read

DRAWS = 4000
MEASURES = (
    "pitch_spread_st",
    "median_f0_st",
    "speech_rate",
    "articulation_rate",
    "pause_prop",
    "secs",
    "scoreq",
    "wer",
    "cer",
    "rtf",
    "studio_wer",
    "studio_ecapa_similarity",
    "studio_scoreq",
    "studio_dnsmos_ovrl",
)


def csv_data(rows):
    buffer = io.StringIO()
    columns = list(dict.fromkeys(k for row in rows for k in row))
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def crossed(values):
    """Exploratory paired 95% interval. Refuse incomplete or one-dimensional grids."""
    texts = sorted({t for t, s in values})
    seeds = sorted({s for t, s in values})
    if min(len(texts), len(seeds)) < 2 or len(values) != len(texts) * len(seeds):
        return {}
    a = np.array([[values[t, s] for s in seeds] for t in texts])
    rng = np.random.default_rng(1234)
    t = rng.integers(len(texts), size=(DRAWS, len(texts), 1))
    s = rng.integers(len(seeds), size=(DRAWS, 1, len(seeds)))
    stats = a[t, s].mean(axis=(1, 2))
    lo, hi = np.percentile(stats, [2.5, 97.5])
    return {"lower_95": float(lo), "upper_95": float(hi)}


def summarize(rows):
    groups = defaultdict(list)
    controls = {}
    for row in rows:
        key = (row["stage"], row["model"], row["speaker"])
        groups[(*key, row["condition"])].append(row)
        if row["condition"] == row["baseline"]:
            controls[(*key, row["text"], row["seed"])] = row
    summaries = []
    contrasts = []
    for (stage, model, speaker, condition), group in sorted(groups.items()):
        label = {
            "stage": stage,
            "model": model,
            "speaker": speaker,
            "condition": condition,
            "baseline": group[0]["baseline"],
        }
        summary = {
            **label,
            "expected": len(group),
            "scored": sum(r["status"] == "scored" for r in group),
            "review": sum(bool(r.get("review")) for r in group),
        }
        for key in ("reference_words", "substitutions", "deletions", "insertions"):
            summary[key] = sum(row[key] for row in group if key in row)
        if summary["reference_words"]:
            summary["corpus_wer"] = (
                sum(summary[k] for k in ("substitutions", "deletions", "insertions"))
                / summary["reference_words"]
            )
        for metric in MEASURES:
            points = [r[metric] for r in group if r.get(metric) is not None]
            if not points:
                continue
            summary["mean_" + metric] = float(np.mean(points))
            summary["n_" + metric] = len(points)
            if condition == label["baseline"]:
                continue
            deltas = {}
            for r in group:
                idx = (r["text"], r["seed"])
                control = controls.get((stage, model, speaker, *idx), {})
                if r.get(metric) is not None and control.get(metric) is not None:
                    deltas[idx] = r[metric] - control[metric]
            if deltas:
                contrasts.append(
                    {
                        **label,
                        "metric": metric,
                        "pairs": len(deltas),
                        "mean_delta": float(np.mean(list(deltas.values()))),
                        **(crossed(deltas) if len(deltas) == len(group) else {}),
                    }
                )
        summaries.append(summary)
    return summaries, contrasts


def inventory(run, plan, profile):
    rows = []
    for case in plan["design"]["cases"]:
        key = identity(case)
        row = {k: v for k, v in case.items() if k != "decoding"}
        row.update(
            id=key,
            status="failed"
            if (run / "failures" / (key + ".json")).exists()
            else "missing",
        )
        clip = checked_clip(run, plan, case)
        if clip:
            row.update(
                status="generated",
                sha256=clip["audio"]["comparison.wav"],
                runtime=clip["runtime"],
                elapsed_s=clip["elapsed_s"],
                source=clip["origin"],
            )
            metrics = cached(run, clip, profile)
            if metrics is not None:
                row.update(status="scored", **metrics)
        rows.append(row)
    return rows


def report(run, profile="acoustic", strict=False):
    if profile not in PROFILES:
        raise ValueError("Invalid metric profile")
    with locked(run):
        plan = manifest(run)
        rows = inventory(run, plan, profile)
        counts = Counter(r["status"] for r in rows)
        summaries, contrasts = summarize(rows)
        complete = counts["scored"] == len(rows)
        if strict and not complete:
            raise ValueError(
                f"Only {counts['scored']}/{len(rows)} scored. Omit --strict for a partial report."
            )
        stages = sorted({r["stage"] for r in rows})
        protocol = run / "scores" / profile / "protocol.json"
        generation = (
            read(run / "profile.json")["profile"]
            if (run / "profile.json").exists()
            else "unstarted"
        )
        result = {
            "id": plan["id"],
            "expected": len(rows),
            "counts": dict(counts),
            "complete": complete,
            "generation": generation,
            "metrics": profile,
            "groups": summaries,
            "notes": [NOTES[s] for s in stages],
            "bootstrap_draws": DRAWS,
        }
        status = "Complete" if complete else "INCOMPLETE"
        lines = [
            f"# {status} · {profile} | {generation}",
            "",
            (
                f"{counts['scored']} scored out of {len(rows)} planned. "
                f"{counts['generated']} generated but unscored, {counts['missing']} missing, {counts['failed']} generation failures."
            ),
            "",
            *result["notes"],
            "",
            "Crossed 95% bootstrap intervals use 4,000 draws over paired texts and seeds within speaker.",
            "These exploratory intervals do not establish population effects. Positive deltas mean condition minus baseline.",
            "Corpus WER uses summed word counts. Clip WER above 15% triggers review and remains included.",
            "SCOREQ predicts quality. SECS and ECAPA are separate speaker encoders. RTF excludes model loading.",
            "Check hardware and checkpoint revisions before comparing runtimes. Human ratings are separate.",
            "",
            "|Stage|Model|Speaker|Condition|Scored / planned|Mean pitch spread (st)|Corpus WER|",
            "|---|---|---|---|---|---|---|",
        ]
        for g in summaries:
            pitch = (
                f"{g['mean_pitch_spread_st']:.3f}"
                if "mean_pitch_spread_st" in g
                else "—"
            )
            wer = f"{g['corpus_wer']:.2%}" if "corpus_wer" in g else "—"
            lines.append(
                f"|{g['stage']}|{g['model']}|{g['speaker']}|{g['condition']}|{g['scored']} / {g['expected']}|{pitch}|{wer}|"
            )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("summary.json", encode(result))
            z.writestr("trials.csv", csv_data(rows))
            z.writestr("conditions.csv", csv_data(summaries))
            z.writestr("paired.csv", csv_data(contrasts))
            z.writestr(
                "review.csv",
                csv_data(
                    [r for r in rows if r.get("review") or r["status"] != "scored"]
                ),
            )
            z.writestr("report.md", "\n".join(lines) + "\n")
            z.writestr("plan.json", encode(plan))
            if protocol.exists():
                z.writestr("metrics.json", encode(read(protocol)))
            for model in {r["model"] for r in rows}:
                if (run / f"{model}.json").exists():
                    z.writestr(model + ".json", encode(read(run / f"{model}.json")))
        atomic_write(run / (profile + ".zip"), buffer.getvalue())
        return {k: v for k, v in result.items() if k != "groups"}
