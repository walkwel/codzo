class Solution {
public:
    vector<int> findOrder(int numCourses, vector<vector<int>>& prerequisites) {
        vector<vector<int>> graph(numCourses);
        vector<int> indegree(numCourses, 0);
        for (auto& p : prerequisites) {
            graph[p[1]].push_back(p[0]);
            indegree[p[0]]++;
        }
        vector<int> order;
        order.reserve(numCourses);
        for (int i = 0; i < numCourses; i++)
            if (indegree[i] == 0) order.push_back(i);
        for (size_t head = 0; head < order.size(); head++)
            for (int v : graph[order[head]])
                if (--indegree[v] == 0) order.push_back(v);
        if ((int)order.size() != numCourses) return {};
        return order;
    }
};
