"""Markov chain for traffic levels.

Every reading is one of L (light), M (moderate) or H (heavy). The chain counts
how often one level was followed by another and turns those counts into
probabilities. Each row of the matrix adds up to one.

A small Laplace smoothing value is added so a transition we have never seen
does not get a probability of exactly zero.
"""

from __future__ import annotations

from collections import Counter
from typing import Iterable, Sequence

STATES = ("L", "M", "H")
STATE_NAMES = {"L": "Light", "M": "Moderate", "H": "Heavy"}


def transitions(states: Sequence[str]) -> Counter[tuple[str, str]]:
    """Count (current, next) pairs in a chronological list of states."""
    counts: Counter[tuple[str, str]] = Counter()
    clean = [s for s in states if s in STATES]
    for current, nxt in zip(clean, clean[1:]):
        counts[(current, nxt)] += 1
    return counts


def matrix(states: Sequence[str], smoothing: float = 0.5) -> dict:
    """Build the transition matrix plus the raw counts behind it."""
    counts = transitions(states)
    rows: dict[str, dict[str, float]] = {}
    raw: dict[str, dict[str, int]] = {}
    for a in STATES:
        raw[a] = {b: counts.get((a, b), 0) for b in STATES}
        total = sum(raw[a].values()) + smoothing * len(STATES)
        rows[a] = {b: round((raw[a][b] + smoothing) / total, 4) for b in STATES}
    return {
        "states": STATES,
        "names": STATE_NAMES,
        "matrix": rows,
        "counts": raw,
        "samples": sum(counts.values()),
        "smoothing": smoothing,
    }


def observed_states(readings: Iterable[dict]) -> list[str]:
    return [r["level"] for r in readings if r.get("level") in STATES]


def forecast(prob_matrix: dict[str, dict[str, float]], current: str,
             steps: int = 1) -> dict[str, float]:
    """Probability of each level after `steps` more readings."""
    if current not in STATES:
        current = "L"
    dist = {s: 0.0 for s in STATES}
    dist[current] = 1.0
    for _ in range(max(1, steps)):
        nxt = {s: 0.0 for s in STATES}
        for a in STATES:
            if dist[a] == 0.0:
                continue
            for b in STATES:
                nxt[b] += dist[a] * prob_matrix[a][b]
        total = sum(nxt.values()) or 1.0
        dist = {s: v / total for s, v in nxt.items()}
    return {s: round(dist[s], 4) for s in STATES}


def predict(prob_matrix: dict[str, dict[str, float]], current: str) -> dict:
    """Next-step forecast with the most likely level called out."""
    one = forecast(prob_matrix, current, 1)
    three = forecast(prob_matrix, current, 3)
    best = max(one, key=lambda s: one[s])
    return {
        "current": current,
        "next": one,
        "next_best": best,
        "next_best_name": STATE_NAMES[best],
        "in_three": three,
        "heavy_risk": one["H"],
        "confidence": round(max(one.values()), 3),
    }


def accuracy(states: Sequence[str], smoothing: float = 0.5) -> dict:
    """How often would the chain guess the next level correctly?

    For each step the matrix is built without that step's transition, so the
    test does not simply read back the data it was trained on.
    """
    clean = [s for s in states if s in STATES]
    if len(clean) < 4:
        return {"tested": 0, "correct": 0, "accuracy": None,
                "baseline": None, "per_state": {}}
    counts = transitions(clean)
    correct = 0
    tested = 0
    per_state = {s: {"tested": 0, "correct": 0} for s in STATES}
    level_hits = Counter(clean[:-1])
    baseline = level_hits.most_common(1)[0][1] / max(len(clean) - 1, 1)

    for i in range(len(clean) - 1):
        current, actual = clean[i], clean[i + 1]
        # Row of the matrix for `current`, with this one transition removed.
        row = {}
        for b in STATES:
            n = counts.get((current, b), 0)
            if b == actual and n > 0:
                n -= 1
            row[b] = n + smoothing
        guess = max(STATES, key=lambda s: row[s])
        tested += 1
        per_state[current]["tested"] += 1
        if guess == actual:
            correct += 1
            per_state[current]["correct"] += 1
    return {
        "tested": tested,
        "correct": correct,
        "accuracy": round(correct / tested, 3),
        "baseline": round(baseline, 3),
        "per_state": per_state,
    }
