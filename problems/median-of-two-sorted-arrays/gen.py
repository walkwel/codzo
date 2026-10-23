SEED = 1212
M = 10**6


def _sorted(rng, n, lo=-M, hi=M):
    return sorted(rng.randint(lo, hi) for _ in range(n))


def generate(rng):
    yield "first-empty", {"nums1": [], "nums2": [1]}
    yield "second-empty-even", {"nums1": [2, 3], "nums2": []}
    yield "negatives", {"nums1": [-5, -3, -1], "nums2": [-2]}
    yield "all-equal", {"nums1": [4, 4, 4], "nums2": [4, 4]}
    yield "disjoint-ranges", {"nums1": [1, 2, 3], "nums2": [10, 11, 12, 13]}
    yield "extremes", {"nums1": [-M, M], "nums2": [-M, M - 1]}
    yield "small-random", {"nums1": _sorted(rng, 20), "nums2": _sorted(rng, 31)}
    yield "large-balanced", {"nums1": _sorted(rng, 500_000), "nums2": _sorted(rng, 500_000)}
    yield "large-unbalanced", {"nums1": _sorted(rng, 3), "nums2": _sorted(rng, 499_999)}
    yield "large-one-empty", {"nums1": [], "nums2": _sorted(rng, 400_001)}
    yield "large-interleaved-odd", {"nums1": list(range(-M, M, 4)), "nums2": list(range(-M + 1, M, 4))}
