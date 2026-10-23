import string

SEED = 303


def _word(rng, lo, hi):
    return "".join(rng.choice(string.ascii_lowercase) for _ in range(rng.randint(lo, hi)))


def _shuffled(rng, w):
    letters = list(w)
    rng.shuffle(letters)
    return "".join(letters)


def _corpus(rng, n, bases, lo, hi):
    roots = [_word(rng, lo, hi) for _ in range(bases)]
    return [_shuffled(rng, rng.choice(roots)) for _ in range(n)]


def generate(rng):
    yield "empty-strings", {"strs": ["", "", "b", ""]}
    yield "duplicates", {"strs": ["ab", "ba", "ab", "abc", "cab", "ab"]}
    yield "no-anagrams", {"strs": ["abc", "abd", "abe", "xyz"]}
    yield "same-letters-different-counts", {"strs": ["aab", "abb", "bab", "aba"]}
    yield "small-random", {"strs": _corpus(rng, 100, 20, 1, 5)}
    yield "one-big-group", {"strs": [_shuffled(rng, "abcdefghij") for _ in range(10_000)]}
    yield "all-distinct", {"strs": list(dict.fromkeys(_word(rng, 10, 30) for _ in range(20_000)))}
    yield "large-random", {"strs": _corpus(rng, 20_000, 3_000, 1, 30)}
    yield "large-short-words", {"strs": _corpus(rng, 20_000, 500, 1, 4)}
