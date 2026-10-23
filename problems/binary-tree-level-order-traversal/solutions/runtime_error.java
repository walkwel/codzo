class Solution {
    public List<List<Integer>> levelOrder(TreeNode root) {
        // Bug: enqueues missing children and then dereferences them (NullPointerException).
        List<List<Integer>> out = new ArrayList<>();
        Queue<TreeNode> queue = new LinkedList<>();
        queue.add(root);
        while (!queue.isEmpty()) {
            int size = queue.size();
            List<Integer> level = new ArrayList<>();
            for (int i = 0; i < size; i++) {
                TreeNode node = queue.poll();
                level.add(node.val);
                queue.add(node.left);
                queue.add(node.right);
            }
            out.add(level);
        }
        return out;
    }
}
