class Solution:
    def numIslands(self, grid: List[List[str]]) -> int:
        m, n = len(grid), len(grid[0])
        count = 0
        for r in range(m):
            for c in range(n):
                if grid[r][c] != "1":
                    continue
                count += 1
                grid[r][c] = "0"
                stack = [(r, c)]
                while stack:
                    i, j = stack.pop()
                    if i > 0 and grid[i - 1][j] == "1":
                        grid[i - 1][j] = "0"
                        stack.append((i - 1, j))
                    if i + 1 < m and grid[i + 1][j] == "1":
                        grid[i + 1][j] = "0"
                        stack.append((i + 1, j))
                    if j > 0 and grid[i][j - 1] == "1":
                        grid[i][j - 1] = "0"
                        stack.append((i, j - 1))
                    if j + 1 < n and grid[i][j + 1] == "1":
                        grid[i][j + 1] = "0"
                        stack.append((i, j + 1))
        return count
