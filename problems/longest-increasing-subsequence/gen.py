SEED = 909
BIG = 10**9


def _rand(rng, n, lo=-BIG, hi=BIG):
    return [rng.randint(lo, hi) for _ in range(n)]


def generate(rng):
    yield "single", {"nums": [5]}
    yield "two-increasing", {"nums": [-1, 1]}
    yield "two-equal", {"nums": [3, 3]}
    yield "extremes", {"nums": [BIG, -BIG, 0, BIG]}
    yield "small-random", {"nums": _rand(rng, 100, -50, 50)}
    yield "medium-random", {"nums": _rand(rng, 2_500)}
    yield "large-increasing", {"nums": list(range(-50_000, 50_000))}
    yield "large-decreasing", {"nums": list(range(50_000, -50_000, -1))}
    yield "large-random", {"nums": _rand(rng, 100_000)}
    yield "large-few-values", {"nums": _rand(rng, 100_000, 0, 100)}
    # long increasing run hidden in noise
    noisy = [i * 1000 + rng.randint(-1500, 1500) for i in range(100_000)]
    yield "large-noisy-trend", {"nums": noisy}
