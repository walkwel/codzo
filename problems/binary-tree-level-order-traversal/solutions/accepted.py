class Solution:
    def levelOrder(self, root: Optional[TreeNode]) -> List[List[int]]:
        if not root:
            return []
        out, level = [], [root]
        while level:
            out.append([node.val for node in level])
            level = [child for node in level for child in (node.left, node.right) if child]
        return out
