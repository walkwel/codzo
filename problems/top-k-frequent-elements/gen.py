SEED = 808


def _case(rng, n, distinct, k):
    """n numbers over `distinct` values whose top-k frequencies are strictly separated."""
    values = rng.sample(range(-10_000, 10_001), distinct)
    weights = sorted((rng.random() ** 3 for _ in range(distinct)), reverse=True)
    counts = [max(1, int(w / sum(weights) * n)) for w in weights]
    for i in range(k):  # make the k-th most frequent strictly beat the (k+1)-th
        counts[i] += k - i + 1
    nums = [v for v, c in zip(values, counts) for _ in range(c)]
    rng.shuffle(nums)
    return {"nums": nums, "k": k}


def generate(rng):
    yield "single", {"nums": [5], "k": 1}
    yield "all-distinct-k-all", {"nums": [4, -1, 9, 0], "k": 4}
    yield "negatives", {"nums": [-1, -1, -2, -2, -2, 3], "k": 2}
    yield "small-random", _case(rng, 200, 30, 5)
    yield "medium-random", _case(rng, 10_000, 1_000, 50)
    yield "large-k1", _case(rng, 100_000, 5_000, 1)
    yield "large-k10", _case(rng, 100_000, 5_000, 10)
    yield "large-k-many", _case(rng, 100_000, 20_001, 300)
