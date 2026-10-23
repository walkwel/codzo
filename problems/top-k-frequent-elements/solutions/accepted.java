class Solution {
    // Bucket sort by frequency: O(n).
    public int[] topKFrequent(int[] nums, int k) {
        Map<Integer, Integer> count = new HashMap<>();
        for (int x : nums) count.merge(x, 1, Integer::sum);
        List<List<Integer>> buckets = new ArrayList<>();
        for (int i = 0; i <= nums.length; i++) buckets.add(null);
        for (Map.Entry<Integer, Integer> e : count.entrySet()) {
            int f = e.getValue();
            if (buckets.get(f) == null) buckets.set(f, new ArrayList<>());
            buckets.get(f).add(e.getKey());
        }
        int[] out = new int[k];
        int idx = 0;
        for (int f = nums.length; f > 0 && idx < k; f--) {
            if (buckets.get(f) == null) continue;
            for (int x : buckets.get(f)) if (idx < k) out[idx++] = x;
        }
        return out;
    }
}
