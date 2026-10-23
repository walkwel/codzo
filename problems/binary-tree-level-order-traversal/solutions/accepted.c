int** levelOrder(struct TreeNode* root, int* returnSize, int** returnColumnSizes) {
    *returnSize = 0;
    *returnColumnSizes = NULL;
    if (!root) return NULL;

    int cap = 1024, head = 0, tail = 0;
    struct TreeNode** queue = malloc(sizeof(*queue) * cap);
    queue[tail++] = root;

    int levelsCap = 64, count = 0;
    int** levels = malloc(sizeof(int*) * levelsCap);
    int* sizes = malloc(sizeof(int) * levelsCap);

    while (head < tail) {
        int size = tail - head;
        if (count == levelsCap) {
            levelsCap *= 2;
            levels = realloc(levels, sizeof(int*) * levelsCap);
            sizes = realloc(sizes, sizeof(int) * levelsCap);
        }
        levels[count] = malloc(sizeof(int) * size);
        sizes[count] = size;
        for (int i = 0; i < size; i++) {
            struct TreeNode* node = queue[head++];
            levels[count][i] = node->val;
            struct TreeNode* kids[2] = {node->left, node->right};
            for (int k = 0; k < 2; k++) {
                if (!kids[k]) continue;
                if (tail == cap) {
                    cap *= 2;
                    queue = realloc(queue, sizeof(*queue) * cap);
                }
                queue[tail++] = kids[k];
            }
        }
        count++;
    }
    free(queue);
    *returnSize = count;
    *returnColumnSizes = sizes;
    return levels;
}
