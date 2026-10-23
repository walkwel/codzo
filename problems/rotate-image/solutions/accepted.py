class Solution:
    def rotate(self, matrix: List[List[int]]) -> None:
        """
        Do not return anything, modify matrix in-place instead.
        """
        n = len(matrix)
        for i in range(n):  # transpose
            row = matrix[i]
            for j in range(i + 1, n):
                row[j], matrix[j][i] = matrix[j][i], row[j]
        for row in matrix:  # mirror every row
            row.reverse()
