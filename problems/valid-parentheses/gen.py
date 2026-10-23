SEED = 202
PAIRS = {"(": ")", "[": "]", "{": "}"}


def _valid(rng, n):
    """Random valid bracket string of even length n."""
    out, stack = [], []
    while len(out) < n:
        remaining = n - len(out)
        if stack and (remaining == len(stack) or rng.random() < 0.45):
            out.append(PAIRS[stack.pop()])
        else:
            c = rng.choice("([{")
            stack.append(c)
            out.append(c)
    return "".join(out)


def generate(rng):
    yield "single-pair", {"s": "()"}
    yield "single-open", {"s": "("}
    yield "single-close", {"s": "]"}
    yield "nested", {"s": "{[()()]}"}
    yield "interleaved", {"s": "{[(])}"}
    yield "close-first", {"s": "))(("}
    yield "medium-valid", {"s": _valid(rng, 2_000)}
    opens = [rng.choice("([{") for _ in range(500_000)]
    yield "large-deep-nesting", {"s": "".join(opens) + "".join(PAIRS[c] for c in reversed(opens))}
    yield "large-valid-random", {"s": _valid(rng, 1_000_000)}
    s = list(_valid(rng, 1_000_000))
    s[-1] = {")": "]", "]": "}", "}": ")"}[s[-1]]  # break the very last bracket
    yield "large-invalid-last", {"s": "".join(s)}
    yield "large-unbalanced", {"s": _valid(rng, 999_998) + "(("}
