class Solution {
    private char[][] g;
    private int m, n;

    public int numIslands(char[][] grid) {
        g = grid;
        m = grid.length;
        n = grid[0].length;
        int count = 0;
        for (int r = 0; r < m; r++)
            for (int c = 0; c < n; c++)
                if (g[r][c] == '1') {
                    count++;
                    sink(r, c);
                }
        return count;
    }

    // Recursive flood fill: up to 2.5 * 10^5 frames deep on the all-land/snake tests.
    private void sink(int r, int c) {
        if (r < 0 || c < 0 || r >= m || c >= n || g[r][c] != '1') return;
        g[r][c] = '0';
        sink(r + 1, c);
        sink(r - 1, c);
        sink(r, c + 1);
        sink(r, c - 1);
    }
}
