"""TCM prescription mining helpers: frequencies and association rules.

Importing this module is stdlib-only; pandas is imported lazily inside each
function so the Skill loader can compile-check the sidecar without the science
stack. All functions take already-queried DataFrames (from ``host.his.query``)
so large aggregation stays in SQL and only summaries cross the wire.
"""

from __future__ import annotations

from collections import Counter
from itertools import combinations
from math import ceil


def _pd():
    try:
        import pandas as pd
    except ImportError as exc:
        raise RuntimeError(
            "pandas is required in the active kernel environment "
            "(the OpenAI4S science extra provides it)."
        ) from exc
    return pd


def herb_frequencies(frame, herb_col="herb_name_std", top_n=50):
    """Per-herb visit coverage: count, share of visits, mean dose.

    ``frame`` is a prescription_herb-shaped DataFrame. Counts are distinct
    visits per herb, not rows, so a duplicated line item never double-counts.
    """
    pd = _pd()
    df = frame.dropna(subset=[herb_col])
    n_visits = max(int(df["visit_key"].nunique()), 1)
    grouped = df.groupby(herb_col)
    out = grouped["visit_key"].nunique().rename("visit_count").to_frame()
    out["visit_share"] = out["visit_count"] / n_visits
    if "dose_value" in df.columns:
        out["mean_dose"] = grouped["dose_value"].apply(
            lambda s: pd.to_numeric(s, errors="coerce").mean()
        )
    return out.sort_values("visit_count", ascending=False).head(top_n).reset_index()


def _transactions(frame, group_col, item_col):
    """One frozenset of distinct items per group, skipping empty groups."""
    grouped = {}
    for group, item in zip(frame[group_col], frame[item_col]):
        if item is None or (isinstance(item, float) and item != item):
            continue
        grouped.setdefault(group, set()).add(str(item))
    return [frozenset(items) for items in grouped.values() if items]


def association_rules(
    frame,
    group_col="visit_key",
    item_col="herb_name_std",
    min_support=0.03,
    min_confidence=0.3,
    max_rules=200,
    bidirectional=True,
):
    """Two-item association rules over co-occurrence transactions.

    Each transaction is the set of distinct items of one group (one visit's
    herbs). ``min_support`` is a fraction in (0, 1]; ``bidirectional`` emits
    both A->B and B->A for symmetric item pairs. Returns a pandas DataFrame
    with antecedent/consequent/count/support/confidence/lift, sorted by
    support then confidence. Co-occurrence is not efficacy or causation.
    """
    pd = _pd()
    transactions = _transactions(frame, group_col, item_col)
    n = len(transactions)
    columns = ["antecedent", "consequent", "count", "support", "confidence", "lift"]
    if not n:
        return pd.DataFrame(columns=columns)
    item_counts: Counter = Counter()
    pair_counts: Counter = Counter()
    for items in transactions:
        item_counts.update(items)
        for a, b in combinations(sorted(items), 2):
            pair_counts[(a, b)] += 1
    support_count = ceil(min_support * n) if min_support <= 1 else int(min_support)
    rows = []
    for (a, b), count in pair_counts.items():
        if count < support_count:
            continue
        support = count / n
        directions = [(a, b), (b, a)] if bidirectional else [(a, b)]
        for left, right in directions:
            confidence = count / item_counts[left]
            if confidence < min_confidence:
                continue
            rows.append(
                {
                    "antecedent": left,
                    "consequent": right,
                    "count": count,
                    "support": round(support, 6),
                    "confidence": round(confidence, 6),
                    "lift": round(confidence / (item_counts[right] / n), 6),
                }
            )
    rules = pd.DataFrame(rows, columns=columns)
    if rules.empty:
        return rules
    return (
        rules.sort_values(["support", "confidence", "lift"], ascending=False)
        .head(max_rules)
        .reset_index(drop=True)
    )


def cross_association_rules(
    left,
    right,
    group_col="visit_key",
    left_col="name_std",
    right_col="herb_name_std",
    min_support=0.03,
    min_confidence=0.3,
    max_rules=200,
):
    """Directional rules between two item spaces over shared groups.

    ``left`` and ``right`` are DataFrames keyed by the same ``group_col``
    (e.g. syndrome rows and prescription_herb rows of one visit); only
    left -> right directions are emitted. Both frames should be pre-filtered
    in SQL (e.g. ``is_stage = false``) to the cohort under study.
    """
    pd = _pd()
    left_by_group = dict(zip(left[group_col], left[left_col].astype(str)))
    right_by_group = dict(zip(right[group_col], right[right_col].astype(str)))
    left_sets: dict = {}
    for group, item in left_by_group.items():
        left_sets.setdefault(group, set()).add(item)
    right_sets: dict = {}
    for group, item in right_by_group.items():
        right_sets.setdefault(group, set()).add(item)
    shared = [g for g in left_sets if right_sets.get(g)]
    n = len(shared)
    columns = ["antecedent", "consequent", "count", "support", "confidence", "lift"]
    if not n:
        return pd.DataFrame(columns=columns)
    left_counts: Counter = Counter()
    right_counts: Counter = Counter()
    pair_counts: Counter = Counter()
    for group in shared:
        for item in left_sets[group]:
            left_counts[item] += 1
        for item in right_sets[group]:
            right_counts[item] += 1
        for a in left_sets[group]:
            for b in right_sets[group]:
                pair_counts[(a, b)] += 1
    support_count = ceil(min_support * n) if min_support <= 1 else int(min_support)
    rows = []
    for (a, b), count in pair_counts.items():
        if count < support_count:
            continue
        confidence = count / left_counts[a]
        if confidence < min_confidence:
            continue
        rows.append(
            {
                "antecedent": a,
                "consequent": b,
                "count": count,
                "support": round(count / n, 6),
                "confidence": round(confidence, 6),
                "lift": round(confidence / (right_counts[b] / n), 6),
            }
        )
    rules = pd.DataFrame(rows, columns=columns)
    if rules.empty:
        return rules
    return (
        rules.sort_values(["support", "confidence", "lift"], ascending=False)
        .head(max_rules)
        .reset_index(drop=True)
    )


def formula_match_summary(frame, top_n=30):
    """Classic-formula matching overview from a prescription-shaped DataFrame.

    Reports per-matched-formula prescription counts and mean match_score, plus
    the unmatched share, so a "经典方使用情况" paragraph can cite exact numbers.
    """
    df = frame
    total = int(len(df))
    matched = df[df["matched_formula"].notna() & (df["matched_formula"] != "")]
    summary = (
        matched.groupby("matched_formula")
        .agg(
            prescriptions=("rx_key", "count"),
            mean_match_score=("match_score", "mean"),
        )
        .sort_values("prescriptions", ascending=False)
        .head(top_n)
        .reset_index()
    )
    summary["mean_match_score"] = summary["mean_match_score"].round(4)
    summary.attrs["total_prescriptions"] = total
    summary.attrs["unmatched_share"] = (
        round(1 - len(matched) / total, 4) if total else None
    )
    return summary


def _as_item_sets(records, features=None):
    """Normalize ``records`` to a list of frozensets plus a shared vocabulary.

    ``records`` is either a list of item sets (one per prescription/visit) or a
    two-column DataFrame of (record id, item) pairs. ``features`` restricts the
    vocabulary: an int keeps the top-N items by frequency, a sequence keeps
    exactly those items. Records left empty after filtering are dropped.
    """
    if hasattr(records, "columns"):
        frame = records.dropna()
        record_col, item_col = frame.columns[0], frame.columns[1]
        grouped = {}
        for record_id, item in zip(frame[record_col], frame[item_col]):
            grouped.setdefault(record_id, set()).add(str(item))
        sets = [items for items in grouped.values() if items]
    else:
        sets = [frozenset(str(item) for item in items) for items in records]
        sets = [items for items in sets if items]
    if features is None:
        return sets
    if isinstance(features, int):
        counts: Counter = Counter()
        for items in sets:
            counts.update(items)
        keep = {item for item, _ in counts.most_common(features)}
    else:
        keep = {str(item) for item in features}
    return [items & keep for items in sets if items & keep]


def jaccard_kmedoids(records, features=None, k=5, seed=42, max_iter=100):
    """K-medoids-style clustering over Jaccard distance, numpy/pandas only.

    Works for prescription herb sets and visit symptom sets alike: ``records``
    is a list of item sets or a two-column (record id, item) DataFrame;
    ``features`` limits the vocabulary (int = top-N by frequency, or an
    explicit item list). Deterministic for a fixed ``seed`` — k-medoids++
    style seeding on the distance matrix, then assign/update sweeps until the
    medoids stop moving.

    Returns a summary DataFrame with one row per cluster: ``cluster``,
    ``size``, ``medoid`` (row index into the normalized records), and
    ``top_items`` ("item(share)" strings, share = in-cluster proportion). The
    per-record assignment list rides on ``summary.attrs["assignments"]``.

    The pairwise distance matrix is O(n^2) memory: sample or cap records
    (a few thousand) before calling on a full cohort.
    """
    pd = _pd()
    try:
        import numpy as np
    except ImportError as exc:
        raise RuntimeError(
            "numpy is required in the active kernel environment "
            "(the OpenAI4S science extra provides it)."
        ) from exc
    sets = _as_item_sets(records, features)
    n = len(sets)
    columns = ["cluster", "size", "medoid", "top_items"]
    if n < 2:
        return pd.DataFrame(columns=columns)
    k = max(1, min(int(k), n))
    intersections = np.zeros((n, n), dtype=float)
    sizes = np.array([len(items) for items in sets], dtype=float)
    for i in range(n):
        for j in range(i + 1, n):
            shared = len(sets[i] & sets[j])
            intersections[i, j] = intersections[j, i] = shared
    unions = sizes[:, None] + sizes[None, :] - intersections
    with np.errstate(divide="ignore", invalid="ignore"):
        similarity = np.where(unions > 0, intersections / unions, 0.0)
    distance = 1.0 - similarity

    rng = np.random.default_rng(seed)
    medoids = [int(rng.integers(n))]
    while len(medoids) < k:
        nearest = distance[:, medoids].min(axis=1)
        total = float(nearest.sum())
        if total <= 0:
            candidates = [i for i in range(n) if i not in medoids]
            medoids.append(int(candidates[int(rng.integers(len(candidates)))]))
            continue
        medoids.append(int(rng.choice(n, p=nearest / total)))
    medoids = np.array(medoids)

    assignments = distance[:, medoids].argmin(axis=1)
    for _ in range(int(max_iter)):
        new_medoids = medoids.copy()
        for cluster in range(k):
            members = np.flatnonzero(assignments == cluster)
            if not len(members):
                continue
            subtotal = distance[np.ix_(members, members)].sum(axis=1)
            new_medoids[cluster] = members[int(subtotal.argmin())]
        if np.array_equal(new_medoids, medoids):
            break
        medoids = new_medoids
        assignments = distance[:, medoids].argmin(axis=1)

    rows = []
    for cluster in range(k):
        members = np.flatnonzero(assignments == cluster)
        if not len(members):
            continue
        counts: Counter = Counter()
        for index in members:
            counts.update(sets[int(index)])
        top_items = ", ".join(
            f"{item}({round(count / len(members), 4)})"
            for item, count in counts.most_common(10)
        )
        rows.append(
            {
                "cluster": cluster,
                "size": int(len(members)),
                "medoid": int(medoids[cluster]),
                "top_items": top_items,
            }
        )
    summary = pd.DataFrame(rows, columns=columns)
    if not summary.empty:
        summary = summary.sort_values("size", ascending=False).reset_index(drop=True)
    summary.attrs["assignments"] = [int(value) for value in assignments]
    return summary
