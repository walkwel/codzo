class Solution {
    public int[] topKFrequent(int[] nums, int k) {
        // Bug: a frequency table for every possible 32-bit value (2 GB) -> OutOfMemoryError.
        long[] count = new long[1 << 28];
        for (int x : nums) count[x & ((1 << 28) - 1)]++;
        return new int[k];
    }
}
