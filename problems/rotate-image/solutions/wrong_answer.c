void rotate(int** matrix, int matrixSize, int* matrixColSize) {
    /* Bug: transposes but forgets to mirror the rows (a reflection, not a rotation). */
    for (int i = 0; i < matrixSize; i++)
        for (int j = i + 1; j < matrixSize; j++) {
            int t = matrix[i][j];
            matrix[i][j] = matrix[j][i];
            matrix[j][i] = t;
        }
}
