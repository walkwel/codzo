/* Values are in [-10^4, 10^4]: count them directly, then bucket values by frequency. */
#define OFFSET 10000
#define RANGE 20001

int* topKFrequent(int* nums, int numsSize, int k, int* returnSize) {
    int* count = calloc(RANGE, sizeof(int));
    for (int i = 0; i < numsSize; i++) count[nums[i] + OFFSET]++;
    int* head = malloc(sizeof(int) * (numsSize + 1));
    int* next = malloc(sizeof(int) * RANGE);
    for (int f = 0; f <= numsSize; f++) head[f] = -1;
    for (int v = 0; v < RANGE; v++)
        if (count[v]) {
            next[v] = head[count[v]];
            head[count[v]] = v;
        }
    int* out = malloc(sizeof(int) * k);
    int n = 0;
    for (int f = numsSize; f > 0 && n < k; f--)
        for (int v = head[f]; v != -1 && n < k; v = next[v]) out[n++] = v - OFFSET;
    free(count);
    free(head);
    free(next);
    *returnSize = n;
    return out;
}
