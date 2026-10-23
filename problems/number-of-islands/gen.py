SEED = 606


def _random(rng, m, n, p):
    return [["1" if rng.random() < p else "0" for _ in range(n)] for _ in range(m)]


def _snake(m, n):
    """One island shaped like a snake: every other row is land, joined at alternating ends."""
    g = [["0"] * n for _ in range(m)]
    for r in range(0, m, 2):
        g[r] = ["1"] * n
        if r + 1 < m:
            g[r + 1][n - 1 if (r // 2) % 2 == 0 else 0] = "1"
    return g


def generate(rng):
    yield "single-water", {"grid": [["0"]]}
    yield "single-land", {"grid": [["1"]]}
    yield "row", {"grid": [["1", "0", "1", "1", "0", "1"]]}
    yield "column", {"grid": [["1"], ["1"], ["0"], ["1"]]}
    yield "diagonal-not-connected", {"grid": [["1", "0"], ["0", "1"]]}
    yield "small-random", {"grid": _random(rng, 20, 30, 0.45)}
    yield "medium-random", {"grid": _random(rng, 150, 150, 0.5)}
    yield "large-all-land", {"grid": [["1"] * 500 for _ in range(500)]}
    yield "large-checkerboard", {"grid": [["1" if (r + c) % 2 == 0 else "0" for c in range(500)] for r in range(500)]}
    yield "large-snake", {"grid": _snake(500, 500)}
    yield "large-random-sparse", {"grid": _random(rng, 500, 500, 0.3)}
    yield "large-random-dense", {"grid": _random(rng, 500, 500, 0.6)}
    yield "long-strip", {"grid": [["1" if rng.random() < 0.7 else "0" for _ in range(250_000)]]}
