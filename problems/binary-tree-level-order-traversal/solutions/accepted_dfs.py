class Solution:
    def levelOrder(self, root: Optional[TreeNode]) -> List[List[int]]:
        # Recursive DFS: 10^5 frames deep on the chain-shaped tests.
        out = []

        def dfs(node, depth):
            if node is None:
                return
            if depth == len(out):
                out.append([])
            out[depth].append(node.val)
            dfs(node.left, depth + 1)
            dfs(node.right, depth + 1)

        dfs(root, 0)
        return out
