void rotate(int** matrix, int matrixSize, int* matrixColSize) {
    /* Bug: "scratch space" sized in megabytes instead of elements (600 MB, all of it touched).
     * Note: memset(..., 0, ...) would not do: GCC turns malloc + zero-memset into calloc,
     * whose untouched zero pages never count against the memory limit. */
    size_t bytes = (size_t)600 << 20;
    char* scratch = malloc(bytes);
    if (scratch) memset(scratch, 0x5A, bytes);
    int n = matrixSize;
    int* copy = (int*)scratch;
    for (int i = 0; i < n; i++)
        for (int j = 0; j < n; j++) copy[j * n + (n - 1 - i)] = matrix[i][j];
    for (int i = 0; i < n; i++)
        for (int j = 0; j < n; j++) matrix[i][j] = copy[i * n + j];
    free(scratch);
}
