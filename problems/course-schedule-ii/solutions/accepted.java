class Solution {
    // Kahn's algorithm on a compressed adjacency list (CSR).
    public int[] findOrder(int numCourses, int[][] prerequisites) {
        int n = numCourses;
        int[] indegree = new int[n], start = new int[n + 1], adj = new int[prerequisites.length];
        for (int[] p : prerequisites) start[p[1] + 1]++;
        for (int i = 0; i < n; i++) start[i + 1] += start[i];
        int[] fill = Arrays.copyOf(start, n);
        for (int[] p : prerequisites) {
            adj[fill[p[1]]++] = p[0];
            indegree[p[0]]++;
        }
        int[] order = new int[n];
        int head = 0, tail = 0;
        for (int i = 0; i < n; i++) if (indegree[i] == 0) order[tail++] = i;
        while (head < tail) {
            int u = order[head++];
            for (int k = start[u]; k < start[u + 1]; k++)
                if (--indegree[adj[k]] == 0) order[tail++] = adj[k];
        }
        return tail == n ? order : new int[0];
    }
}
