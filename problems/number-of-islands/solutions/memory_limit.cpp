class Solution {
public:
    int numIslands(vector<vector<char>>& grid) {
        // Bug: a fixed 400 MB "visited" table instead of one sized to the grid.
        vector<int> visited(100'000'000, 0);
        int m = grid.size(), n = grid[0].size(), count = 0;
        for (int r = 0; r < m; r++)
            for (int c = 0; c < n; c++)
                if (grid[r][c] == '1' && !visited[r * n + c]) {
                    count++;
                    vector<int> stack{r * n + c};
                    visited[r * n + c] = 1;
                    while (!stack.empty()) {
                        int cell = stack.back(), i = cell / n, j = cell % n;
                        stack.pop_back();
                        int nbr[4][2] = {{i + 1, j}, {i - 1, j}, {i, j + 1}, {i, j - 1}};
                        for (auto& p : nbr)
                            if (p[0] >= 0 && p[1] >= 0 && p[0] < m && p[1] < n && grid[p[0]][p[1]] == '1' && !visited[p[0] * n + p[1]]) {
                                visited[p[0] * n + p[1]] = 1;
                                stack.push_back(p[0] * n + p[1]);
                            }
                    }
                }
        return count;
    }
};
