Given the `root` of a binary tree, return *the level order traversal of its nodes' values* (i.e., from left to right, level by level).

Trees are written in level order with `null` for missing children, e.g. `[3,9,20,null,null,15,7]`:

```
    3
   / \
  9  20
    /  \
   15   7
```

**Constraints**

- The number of nodes in the tree is in the range `[0, 10^5]`.
- `-1000 <= Node.val <= 1000`
- The tree can be very unbalanced (depth up to `10^5`).
