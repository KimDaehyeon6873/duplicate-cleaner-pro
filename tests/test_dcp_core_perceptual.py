from __future__ import annotations

import threading

import pytest

from dcp_core import ScanCanceled, _cluster_similar_hashes


def _quadratic_clusters(values: list[int], threshold: int) -> set[frozenset[int]]:
    parent = list(range(len(values)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i, left in enumerate(values):
        for j in range(i + 1, len(values)):
            if (left ^ values[j]).bit_count() <= threshold:
                union(i, j)

    groups: dict[int, list[int]] = {}
    for i in range(len(values)):
        groups.setdefault(find(i), []).append(i)
    return {frozenset(group) for group in groups.values() if len(group) > 1}


def test_bktree_clusters_match_quadratic_reference():
    values = [
        0b00000000,
        0b00000001,
        0b00000011,
        0b11110000,
        0b11110001,
        0b10101010,
    ]

    clusters = _cluster_similar_hashes(values, threshold=1)
    actual = {frozenset(group) for group in clusters.values() if len(group) > 1}

    assert actual == _quadratic_clusters(values, threshold=1)


def test_bktree_clusters_support_single_link_chains():
    values = [0b0000, 0b0001, 0b0011]

    clusters = _cluster_similar_hashes(values, threshold=1)
    actual = {frozenset(group) for group in clusters.values() if len(group) > 1}

    assert actual == {frozenset({0, 1, 2})}


def test_bktree_clustering_honors_cancellation():
    stop_evt = threading.Event()
    stop_evt.set()

    with pytest.raises(ScanCanceled):
        _cluster_similar_hashes([1, 2, 3], threshold=1, stop_evt=stop_evt)
