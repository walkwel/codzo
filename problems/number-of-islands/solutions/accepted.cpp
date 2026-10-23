class Solution {
public:
    int numIslands(vector<vector<char>>& grid) {
        int m = grid.size(), n = grid[0].size(), count = 0;
        vector<int> stack;
        stack.reserve(m * n);
        for (int r = 0; r < m; r++) {
            for (int c = 0; c < n; c++) {
                if (grid[r][c] != '1') continue;
                count++;
                grid[r][c] = '0';
                stack.push_back(r * n + c);
                while (!stack.empty()) {
                    int cell = stack.back(), i = cell / n, j = cell % n;
                    stack.pop_back();
                    if (i > 0 && grid[i - 1][j] == '1') { grid[i - 1][j] = '0'; stack.push_back(cell - n); }
                    if (i + 1 < m && grid[i + 1][j] == '1') { grid[i + 1][j] = '0'; stack.push_back(cell + n); }
                    if (j > 0 && grid[i][j - 1] == '1') { grid[i][j - 1] = '0'; stack.push_back(cell - 1); }
                    if (j + 1 < n && grid[i][j + 1] == '1') { grid[i][j + 1] = '0'; stack.push_back(cell + 1); }
                }
            }
        }
        return count;
    }
};
