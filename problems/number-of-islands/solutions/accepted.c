int numIslands(char** grid, int gridSize, int* gridColSize) {
    int m = gridSize, n = gridColSize[0], count = 0;
    int* stack = malloc(sizeof(int) * (size_t)m * n);
    for (int r = 0; r < m; r++) {
        for (int c = 0; c < n; c++) {
            if (grid[r][c] != '1') continue;
            count++;
            grid[r][c] = '0';
            int top = 0;
            stack[top++] = r * n + c;
            while (top > 0) {
                int cell = stack[--top], i = cell / n, j = cell % n;
                if (i > 0 && grid[i - 1][j] == '1') { grid[i - 1][j] = '0'; stack[top++] = cell - n; }
                if (i + 1 < m && grid[i + 1][j] == '1') { grid[i + 1][j] = '0'; stack[top++] = cell + n; }
                if (j > 0 && grid[i][j - 1] == '1') { grid[i][j - 1] = '0'; stack[top++] = cell - 1; }
                if (j + 1 < n && grid[i][j + 1] == '1') { grid[i][j + 1] = '0'; stack[top++] = cell + 1; }
            }
        }
    }
    free(stack);
    return count;
}
