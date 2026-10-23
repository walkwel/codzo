SEED = 404


def _values(rng, n):
    return [rng.randint(-5000, 5000) for _ in range(n)]


def generate(rng):
    yield "empty", {"head": []}
    yield "single", {"head": [42]}
    yield "two", {"head": [-1, 1]}
    yield "duplicates", {"head": [7, 7, 7, 3, 7]}
    yield "small-random", {"head": _values(rng, 100)}
    yield "medium-random", {"head": _values(rng, 5_000)}
    yield "large-sorted", {"head": list(range(-5000, 5000)) * 20}
    yield "large-random", {"head": _values(rng, 200_000)}
