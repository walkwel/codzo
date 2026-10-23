"""Hidden tests for two-sum. Each case has exactly one valid pair by construction:
filler values are multiples of 4, the answer values are 1 and 2 (mod 4), so the only pair
whose sum is 3 (mod 4) is the answer."""

SEED = 101


def _case(rng, n, i=None, j=None):
    filler = [rng.randrange(-250_000_000, 250_000_000) * 4 for _ in range(n)]
    a = rng.randrange(-124_000_000, 124_000_000) * 4 + 1
    b = rng.randrange(-124_000_000, 124_000_000) * 4 + 2
    if i is None:
        i, j = sorted(rng.sample(range(n), 2))
    filler[i], filler[j] = a, b
    return {"nums": filler, "target": a + b}


def generate(rng):
    yield "min-n", {"nums": [1, 2], "target": 3}
    yield "negatives", {"nums": [-3, 4, 3, 90], "target": 0}
    yield "duplicate-values", {"nums": [1, 3, 3, 8], "target": 6}
    yield "zeros", {"nums": [0, 4, 3, 0], "target": 0}
    yield "extremes", {"nums": [1000000000, -1000000000, 7], "target": 0}
    yield "small-random", _case(rng, 50)
    yield "medium-random", _case(rng, 5_000)
    yield "large-answer-at-end", _case(rng, 100_000, 99_998, 99_999)
    yield "large-random", _case(rng, 100_000)
    yield "large-far-apart", _case(rng, 100_000, 0, 99_999)
