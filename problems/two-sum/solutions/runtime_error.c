int* twoSum(int* nums, int numsSize, int target, int* returnSize) {
    /* Bug: writes the answer through a NULL pointer (segmentation fault). */
    int* ans = NULL;
    for (int i = 0; i < numsSize; i++)
        for (int j = i + 1; j < numsSize; j++)
            if (nums[i] + nums[j] == target) {
                ans[0] = i;
                ans[1] = j;
                *returnSize = 2;
                return ans;
            }
    *returnSize = 0;
    return ans;
}
