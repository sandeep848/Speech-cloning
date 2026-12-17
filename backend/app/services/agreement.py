"""Pairwise Cohen agreement on overlapping items, including every rater pair."""

from collections import Counter, defaultdict
from itertools import combinations


def pairwise(rows):
    data = defaultdict(dict)
    for row in rows:
        data[row["rater"]][row["job_id"]] = row["rating"]
    results = []
    for a, b in combinations(sorted(data), 2):
        overlap = sorted(data[a].keys() & data[b].keys())
        if len(overlap) < 2:
            continue
        left = [data[a][key] for key in overlap]
        right = [data[b][key] for key in overlap]

        def kappa(weight, left=left, right=right):
            observed = sum(weight(x, y) for x, y in zip(left, right))
            expected = sum(
                weight(x, y) * n * m
                for x, n in Counter(left).items()
                for y, m in Counter(right).items()
            ) / len(left)
            return 1 - observed / expected if expected else None

        results.append(
            {
                "raters": [a, b],
                "items": len(overlap),
                "kappa": kappa(lambda x, y: int(x != y)),
                "weighted_kappa": kappa(lambda x, y: (x - y) ** 2),
            }
        )
    return results


def agreement(rows):
    if len({r["rater"] for r in rows}) < 2:
        return {"status": "insufficient_raters", "kappa": None, "pairs": []}
    pairs = pairwise(rows)
    if not pairs:
        return {"status": "insufficient_shared_items", "kappa": None, "pairs": []}
    # Preserve the legacy pair in the top-level response whenever it has overlap.
    first = pairs[0]
    return {
        **first,
        "status": "completed" if first["kappa"] is not None else "undefined",
        "pairs": pairs,
    }
