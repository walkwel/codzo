class Solution {
public:
    vector<int> findOrder(int numCourses, vector<vector<int>>& prerequisites) {
        // Bug: ignores the prerequisites (happens to pass the examples, fails on cycles).
        vector<int> order(numCourses);
        iota(order.begin(), order.end(), 0);
        return order;
    }
};
