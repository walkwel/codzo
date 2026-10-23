/* Sort indices by value, then walk two pointers inwards. */
static int* g_nums;

static int cmp_index(const void* a, const void* b) {
    int x = g_nums[*(const int*)a], y = g_nums[*(const int*)b];
    return (x > y) - (x < y);
}

int* twoSum(int* nums, int numsSize, int target, int* returnSize) {
    int* idx = malloc(sizeof(int) * numsSize);
    for (int i = 0; i < numsSize; i++) idx[i] = i;
    g_nums = nums;
    qsort(idx, numsSize, sizeof(int), cmp_index);
    int lo = 0, hi = numsSize - 1;
    int* ans = malloc(sizeof(int) * 2);
    *returnSize = 0;
    while (lo < hi) {
        long long sum = (long long)nums[idx[lo]] + nums[idx[hi]];
        if (sum == target) {
            ans[0] = idx[lo];
            ans[1] = idx[hi];
            *returnSize = 2;
            break;
        }
        if (sum < target) lo++;
        else hi--;
    }
    free(idx);
    return ans;
}
