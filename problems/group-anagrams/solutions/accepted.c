/* Sort every word's letters to get its key, sort (key, index) pairs, then cut runs of equal keys. */
typedef struct {
    char* key;
    int idx;
} KeyIdx;

static int cmp_char(const void* a, const void* b) { return *(const char*)a - *(const char*)b; }

static int cmp_key(const void* a, const void* b) {
    const KeyIdx* x = a;
    const KeyIdx* y = b;
    int c = strcmp(x->key, y->key);
    return c ? c : x->idx - y->idx;
}

char*** groupAnagrams(char** strs, int strsSize, int* returnSize, int** returnColumnSizes) {
    KeyIdx* items = malloc(sizeof(KeyIdx) * strsSize);
    for (int i = 0; i < strsSize; i++) {
        size_t len = strlen(strs[i]);
        items[i].key = malloc(len + 1);
        memcpy(items[i].key, strs[i], len + 1);
        qsort(items[i].key, len, 1, cmp_char);
        items[i].idx = i;
    }
    qsort(items, strsSize, sizeof(KeyIdx), cmp_key);

    char*** groups = malloc(sizeof(char**) * strsSize);
    int* sizes = malloc(sizeof(int) * strsSize);
    int count = 0;
    for (int i = 0; i < strsSize;) {
        int j = i;
        while (j < strsSize && strcmp(items[j].key, items[i].key) == 0) j++;
        groups[count] = malloc(sizeof(char*) * (j - i));
        for (int k = i; k < j; k++) groups[count][k - i] = strs[items[k].idx];
        sizes[count++] = j - i;
        i = j;
    }
    for (int i = 0; i < strsSize; i++) free(items[i].key);
    free(items);
    *returnSize = count;
    *returnColumnSizes = sizes;
    return groups;
}
