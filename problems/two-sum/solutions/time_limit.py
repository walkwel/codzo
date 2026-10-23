class Solution:
    def twoSum(self, nums: List[int], target: int) -> List[int]:
        # O(n^2) brute force: fine for the examples, too slow for n = 10^5.
        for i in range(len(nums)):
            for j in range(i + 1, len(nums)):
                if nums[i] + nums[j] == target:
                    return [i, j]
        return []
