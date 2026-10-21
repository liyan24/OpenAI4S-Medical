"""TCM syndrome analysis helpers: co-occurrence networks and sequence transitions.

Importing this module is stdlib-only; pandas/numpy/networkx are imported lazily
inside each function so the Skill loader can compile-check the sidecar without
the science stack. All functions take already-queried DataFrames (from
``host.his.query``) — pull the detail rows into the kernel once, then compute
here; never loop per pair over ``his_query``.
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


def cooccurrence_edges(
    frame,
    group_col="visit_key",
    item_col="name",
    kind_col="kind",
    min_count=5,
):
    """Build a weighted co-occurrence edge table with pandas alone.

    ``frame`` holds one row per (group, item) observation — e.g. stacked
    syndrome/symptom/herb rows of the cohort with a ``kind`` column — and each
    pair of distinct items sharing a group contributes one co-occurrence.
    Returns an edge DataFrame (``item_a``, ``item_b``, ``kind_a``, ``kind_b``,
    ``weight``) filtered to ``weight >= min_count`` and sorted by weight.
    """
    _pd()  # fail fast with the standard message when pandas is absent
    df = frame[[group_col, item_col] + ([kind_col] if kind_col in frame else [])]
    df = df.dropna().drop_duplicates()
    merged = df.merge(df, on=group_col)
    merged = merged[merged[f"{item_col}_x"] < merged[f"{item_col}_y"]]
    group_keys = [f"{item_col}_x", f"{item_col}_y"]
    if kind_col in frame:
        group_keys += [f"{kind_col}_x", f"{kind_col}_y"]
    edges = merged.groupby(group_keys).size().rename("weight").reset_index()
    rename = {
        f"{item_col}_x": "item_a",
        f"{item_col}_y": "item_b",
        f"{kind_col}_x": "kind_a",
        f"{kind_col}_y": "kind_b",
    }
    edges = edges.rename(columns=rename)
    edges = edges[edges["weight"] >= int(min_count)]
    return edges.sort_values("weight", ascending=False).reset_index(drop=True)


def network_communities(edges, weight_col="weight", seed=42):
    """Louvain communities over a co-occurrence edge table.

    Returns a DataFrame (``item``, ``community``, ``degree``). When networkx is
    not importable in the active kernel, the fallback is a degree-ranked node
    table with ``community`` set to -1 and ``result.attrs["method"]`` equal to
    ``"degree_fallback"`` (versus ``"louvain"``) — callers must say in the
    reply that community detection was NOT performed.
    """
    pd = _pd()
    degrees = (
        pd.concat(
            [
                edges[["item_a", weight_col]].rename(columns={"item_a": "item"}),
                edges[["item_b", weight_col]].rename(columns={"item_b": "item"}),
            ]
        )
        .groupby("item")[weight_col]
        .sum()
        .rename("degree")
    )
    try:
        import networkx as nx
    except ImportError:
        result = degrees.sort_values(ascending=False).reset_index()
        result["community"] = -1
        result.attrs["method"] = "degree_fallback"
        return result
    graph = nx.Graph()
    for row in edges.itertuples(index=False):
        graph.add_edge(row.item_a, row.item_b, weight=int(getattr(row, weight_col)))
    communities = nx.community.louvain_communities(
        graph, weight=weight_col, seed=int(seed)
    )
    membership = {
        node: index for index, community in enumerate(communities) for node in community
    }
    result = degrees.reset_index()
    result["community"] = result["item"].map(membership).fillna(-1).astype(int)
    result = result.sort_values(["community", "degree"], ascending=[True, False])
    result.attrs["method"] = "louvain"
    return result.reset_index(drop=True)


def syndrome_transitions(
    frame,
    patient_col="patient_key",
    seq_col="visit_seq",
    syndrome_col="name_std",
):
    """Syndrome sequence transitions over visit-level rows.

    ``frame`` carries one row per (patient, visit, syndrome); multiple
    syndromes of one visit merge into a single lexicographically sorted
    combination joined with "+" (the convention adopted in practice). Only
    patients with at least two visits contribute transitions.

    Returns a dict:
      ``patients_multi``    patients with >= 2 visits;
      ``patients_changed``  of those, whose combination changed at least once;
      ``transitions``       adjacent (len-2) counts: from_combo, to_combo, n;
      ``paths3``            len-3 path counts: combo_1, combo_2, combo_3, n.
    """
    pd = _pd()
    combo = (
        frame.dropna(subset=[syndrome_col])
        .groupby([patient_col, seq_col])[syndrome_col]
        .apply(lambda items: "+".join(sorted({str(item) for item in items})))
        .reset_index()
        .sort_values([patient_col, seq_col])
    )
    per_patient = combo.groupby(patient_col)[syndrome_col].apply(list)
    multi = per_patient[per_patient.apply(len) >= 2]
    patients_multi = int(len(multi))
    patients_changed = int(sum(1 for seqs in multi if len(set(seqs)) >= 2))
    transition_counts: dict[tuple, int] = {}
    path3_counts: dict[tuple, int] = {}
    for seqs in multi:
        for index in range(len(seqs) - 1):
            pair = (seqs[index], seqs[index + 1])
            transition_counts[pair] = transition_counts.get(pair, 0) + 1
        for index in range(len(seqs) - 2):
            triple = (seqs[index], seqs[index + 1], seqs[index + 2])
            path3_counts[triple] = path3_counts.get(triple, 0) + 1
    transitions = (
        pd.DataFrame(
            [
                {"from_combo": a, "to_combo": b, "n": count}
                for (a, b), count in transition_counts.items()
            ],
            columns=["from_combo", "to_combo", "n"],
        )
        .sort_values("n", ascending=False)
        .reset_index(drop=True)
    )
    paths3 = (
        pd.DataFrame(
            [
                {"combo_1": a, "combo_2": b, "combo_3": c, "n": count}
                for (a, b, c), count in path3_counts.items()
            ],
            columns=["combo_1", "combo_2", "combo_3", "n"],
        )
        .sort_values("n", ascending=False)
        .reset_index(drop=True)
    )
    return {
        "patients_multi": patients_multi,
        "patients_changed": patients_changed,
        "transitions": transitions,
        "paths3": paths3,
    }
