/* Kahn's algorithm on a compressed adjacency list (CSR). */
int* findOrder(int numCourses, int** prerequisites, int prerequisitesSize, int* prerequisitesColSize, int* returnSize) {
    int n = numCourses;
    int* indegree = calloc(n, sizeof(int));
    int* start = calloc(n + 1, sizeof(int));
    int* adj = malloc(sizeof(int) * (prerequisitesSize ? prerequisitesSize : 1));
    for (int i = 0; i < prerequisitesSize; i++) start[prerequisites[i][1] + 1]++;
    for (int i = 0; i < n; i++) start[i + 1] += start[i];
    int* fill = malloc(sizeof(int) * n);
    memcpy(fill, start, sizeof(int) * n);
    for (int i = 0; i < prerequisitesSize; i++) {
        int a = prerequisites[i][0], b = prerequisites[i][1];
        adj[fill[b]++] = a;
        indegree[a]++;
    }
    int* order = malloc(sizeof(int) * n);
    int head = 0, tail = 0;
    for (int i = 0; i < n; i++)
        if (indegree[i] == 0) order[tail++] = i;
    while (head < tail) {
        int u = order[head++];
        for (int k = start[u]; k < start[u + 1]; k++)
            if (--indegree[adj[k]] == 0) order[tail++] = adj[k];
    }
    free(indegree);
    free(start);
    free(adj);
    free(fill);
    *returnSize = tail == n ? n : 0;
    return order;
}
