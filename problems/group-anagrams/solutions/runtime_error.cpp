class Solution {
public:
    vector<vector<string>> groupAnagrams(vector<string>& strs) {
        // Bug: off-by-one with a bounds-checked accessor -> uncaught std::out_of_range.
        vector<vector<string>> out;
        for (size_t i = 0; i <= strs.size(); i++) out.push_back({strs.at(i)});
        return out;
    }
};
