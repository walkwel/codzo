class Solution {
public:
    vector<int> topKFrequent(vector<int>& nums, int k) {
        unordered_map<int, int> count;
        for (int x : nums) count[x]++;
        vector<int> out = count;  // type error: no conversion from unordered_map to vector
        return out;
    }
};
