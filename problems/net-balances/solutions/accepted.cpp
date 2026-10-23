class Solution {
public:
    unordered_map<string, long long> netBalances(vector<Transaction>& transactions) {
        unordered_map<string, long long> balance;
        for (const auto& t : transactions) {
            balance[t.sender] -= t.amount;
            balance[t.receiver] += t.amount;
        }
        for (auto it = balance.begin(); it != balance.end();) {
            if (it->second == 0) it = balance.erase(it);
            else ++it;
        }
        return balance;
    }
};
