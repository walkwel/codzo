SEED = 1111


def _matrix(rng, n):
    return [[rng.randint(-1000, 1000) for _ in range(n)] for _ in range(n)]


def generate(rng):
    yield "one", {"matrix": [[-7]]}
    yield "two", {"matrix": [[1, 2], [3, 4]]}
    yield "small-random", {"matrix": _matrix(rng, 7)}
    yield "medium-random", {"matrix": _matrix(rng, 100)}
    yield "medium-odd", {"matrix": _matrix(rng, 301)}
    yield "large-random", {"matrix": _matrix(rng, 1000)}
