from codzo.codegen.runtime.cz_runtime import TreeNode, serialize_tree

SEED = 505


def _random_bst(rng, n):
    """Shape of a BST built from a random permutation (expected depth ~ 3 ln n)."""
    keys = list(range(n))
    rng.shuffle(keys)
    root = None
    for k in keys:
        node = TreeNode(rng.randint(-1000, 1000))
        node.key = k
        if root is None:
            root = node
            continue
        cur = root
        while True:
            if k < cur.key:
                if cur.left is None:
                    cur.left = node
                    break
                cur = cur.left
            else:
                if cur.right is None:
                    cur.right = node
                    break
                cur = cur.right
    return serialize_tree(root)


def _complete(rng, n):
    return [rng.randint(-1000, 1000) for _ in range(n)]


def _chain(rng, n, left):
    # level order of a left/right-leaning chain: [v, v, null, v, null, ...] or [v, null, v, null, v...]
    out = [rng.randint(-1000, 1000)]
    for _ in range(n - 1):
        out += [rng.randint(-1000, 1000), None] if left else [None, rng.randint(-1000, 1000)]
    while out and out[-1] is None:
        out.pop()
    return out


def generate(rng):
    yield "empty", {"root": []}
    yield "single", {"root": [0]}
    yield "left-only", {"root": [1, 2, None, 3]}
    yield "right-only", {"root": [1, None, 2, None, 3]}
    yield "small-random", {"root": _random_bst(rng, 50)}
    yield "medium-random", {"root": _random_bst(rng, 3_000)}
    yield "large-complete", {"root": _complete(rng, 2**17 - 1)}
    yield "large-random", {"root": _random_bst(rng, 100_000)}
    yield "large-left-chain", {"root": _chain(rng, 100_000, left=True)}
    yield "large-right-chain", {"root": _chain(rng, 100_000, left=False)}
