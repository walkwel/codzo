SEED = 707


def _dag(rng, n, m):
    """m distinct edges [a, b] meaning b before a, consistent with a hidden random order."""
    order = list(range(n))
    rng.shuffle(order)
    edges = set()
    while len(edges) < m:
        i, j = rng.randrange(n), rng.randrange(n)
        if i == j:
            continue
        lo, hi = min(i, j), max(i, j)
        edges.add((order[hi], order[lo]))  # order[lo] must be taken before order[hi]
    edges = [list(e) for e in edges]
    edges.sort()
    rng.shuffle(edges)
    return edges


def _with_cycle(rng, n, m, cycle_len):
    edges = _dag(rng, n, m)
    nodes = rng.sample(range(n), cycle_len)
    present = {tuple(e) for e in edges}
    for k in range(cycle_len):
        e = (nodes[(k + 1) % cycle_len], nodes[k])
        if e not in present:
            edges.append(list(e))
            present.add(e)
    rng.shuffle(edges)
    return edges


def generate(rng):
    yield "single-course", {"numCourses": 1, "prerequisites": []}
    yield "two-cycle", {"numCourses": 2, "prerequisites": [[1, 0], [0, 1]]}
    yield "self-loop", {"numCourses": 3, "prerequisites": [[0, 0]]}
    yield "no-prerequisites", {"numCourses": 6, "prerequisites": []}
    yield "chain", {"numCourses": 6, "prerequisites": [[i + 1, i] for i in range(5)]}
    yield "small-dag", {"numCourses": 30, "prerequisites": _dag(rng, 30, 60)}
    yield "small-cycle", {"numCourses": 30, "prerequisites": _with_cycle(rng, 30, 40, 4)}
    yield "medium-dag", {"numCourses": 2_000, "prerequisites": _dag(rng, 2_000, 5_000)}
    yield "large-dag", {"numCourses": 100_000, "prerequisites": _dag(rng, 100_000, 200_000)}
    yield "large-long-chain", {"numCourses": 100_000, "prerequisites": [[i + 1, i] for i in range(99_999)]}
    yield "large-cycle", {"numCourses": 100_000, "prerequisites": _with_cycle(rng, 100_000, 150_000, 50_000)}
    yield "large-isolated", {"numCourses": 100_000, "prerequisites": []}
