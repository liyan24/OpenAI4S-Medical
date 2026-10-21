"""RWS statistics helpers: two-group composition comparison.

Importing this module is stdlib-only; pandas is imported lazily so the Skill
loader can compile-check the sidecar without the science stack. Functions take
already-queried DataFrames (from ``host.his.query``) — aggregate in SQL, then
compare here.
"""

from __future__ import annotations


def _pd():
    try:
        import pandas as pd
    except ImportError as exc:
        raise RuntimeError(
            "pandas is required in the active kernel environment "
            "(the OpenAI4S science extra provides it)."
        ) from exc
    return pd


def group_compare(
    frame,
    group_col,
    item_col,
    groups,
    id_col="visit_key",
):
    """Composition comparison between exactly two groups (e.g. departments).

    ``frame`` holds one row per (group, item, id) observation — e.g. diagnosis
    or syndrome rows keyed by visit. For each item the result carries the
    distinct-``id_col`` count within each group, the within-group share (count
    over the group's distinct-id total), and the share difference (group A
    minus group B). ``groups`` is a two-element sequence of the group labels in
    comparison order. Returns a DataFrame sorted by share_a then share_diff,
    with the group totals in ``result.attrs["group_totals"]``.

    Descriptive only: a share difference is not a significance test and not a
    treatment effect.
    """
    pd = _pd()
    labels = list(groups)
    if len(labels) != 2:
        raise ValueError("group_compare compares exactly two groups")
    label_a, label_b = labels
    df = frame.dropna(subset=[group_col, item_col, id_col])
    grouped = {label: part for label, part in df.groupby(df[group_col].astype(str))}
    part_a = grouped.get(str(label_a))
    part_b = grouped.get(str(label_b))
    total_a = int(part_a[id_col].nunique()) if part_a is not None else 0
    total_b = int(part_b[id_col].nunique()) if part_b is not None else 0

    def _counts(part):
        if part is None:
            return pd.Series(dtype=int)
        return part.groupby(part[item_col].astype(str))[id_col].nunique()

    counts_a = _counts(part_a)
    counts_b = _counts(part_b)
    items = sorted(set(counts_a.index) | set(counts_b.index))
    rows = []
    for item in items:
        n_a = int(counts_a.get(item, 0))
        n_b = int(counts_b.get(item, 0))
        share_a = round(n_a / total_a, 6) if total_a else None
        share_b = round(n_b / total_b, 6) if total_b else None
        rows.append(
            {
                "item": item,
                "n_a": n_a,
                "n_b": n_b,
                "share_a": share_a,
                "share_b": share_b,
                "share_diff": (
                    round(share_a - share_b, 6)
                    if share_a is not None and share_b is not None
                    else None
                ),
            }
        )
    result = pd.DataFrame(
        rows,
        columns=["item", "n_a", "n_b", "share_a", "share_b", "share_diff"],
    )
    if not result.empty:
        result = result.sort_values(
            ["share_a", "share_diff"], ascending=False
        ).reset_index(drop=True)
    result.attrs["group_totals"] = {str(label_a): total_a, str(label_b): total_b}
    result.attrs["group_labels"] = [str(label_a), str(label_b)]
    return result
