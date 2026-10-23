import string

SEED = 1010


def _names(rng, count):
    names = set()
    while len(names) < count:
        names.add("".join(rng.choice(string.ascii_lowercase) for _ in range(rng.randint(1, 12))))
    return sorted(names)


def _txns(rng, n, people, max_amount):
    out = []
    for _ in range(n):
        a, b = rng.sample(people, 2)
        out.append({"sender": a, "receiver": b, "amount": rng.randint(1, max_amount)})
    return out


def generate(rng):
    yield "single", {"transactions": [{"sender": "a", "receiver": "b", "amount": 1}]}
    yield "cycle-cancels", {
        "transactions": [
            {"sender": "x", "receiver": "y", "amount": 7},
            {"sender": "y", "receiver": "z", "amount": 7},
            {"sender": "z", "receiver": "x", "amount": 7},
        ]
    }
    yield "repeat-pair", {"transactions": [{"sender": "p", "receiver": "q", "amount": 5}] * 4}
    people = _names(rng, 40)
    yield "small-random", {"transactions": _txns(rng, 200, people, 1000)}
    people = _names(rng, 2_000)
    yield "large-random", {"transactions": _txns(rng, 100_000, people, 1_000_000)}
    # balances overflow 32-bit integers: one person receives ~10^5 * 10^9
    whale = [{"sender": p, "receiver": "whale", "amount": 1_000_000_000} for p in _names(rng, 1_000) for _ in range(50)]
    rng.shuffle(whale)
    yield "large-overflow", {"transactions": whale}
    people = _names(rng, 10)
    yield "large-few-people", {"transactions": _txns(rng, 100_000, people, 1_000_000_000)}
