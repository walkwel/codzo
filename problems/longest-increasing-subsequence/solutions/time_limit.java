class Solution {
    // Classic O(n^2) DP: correct, but ~5 * 10^9 steps on the large tests.
    public int lengthOfLIS(int[] nums) {
        int n = nums.length, best = 0;
        int[] dp = new int[n];
        for (int i = 0; i < n; i++) {
            dp[i] = 1;
            for (int j = 0; j < i; j++)
                if (nums[j] < nums[i] && dp[j] + 1 > dp[i]) dp[i] = dp[j] + 1;
            best = Math.max(best, dp[i]);
        }
        return best;
    }
}
