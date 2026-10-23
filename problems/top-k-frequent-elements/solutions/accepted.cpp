class Solution {
public:
    // Size-k min-heap of (frequency, value): O(n log k).
    vector<int> topKFrequent(vector<int>& nums, int k) {
        unordered_map<int, int> count;
        for (int x : nums) count[x]++;
        priority_queue<pair<int, int>, vector<pair<int, int>>, greater<>> heap;
        for (auto& [value, freq] : count) {
            heap.emplace(freq, value);
            if ((int)heap.size() > k) heap.pop();
        }
        vector<int> out;
        while (!heap.empty()) {
            out.push_back(heap.top().second);
            heap.pop();
        }
        return out;
    }
};
