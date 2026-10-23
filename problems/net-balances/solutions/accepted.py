class Solution:
    def netBalances(self, transactions: List[Transaction]) -> Dict[str, int]:
        balance = defaultdict(int)
        for t in transactions:
            balance[t.sender] -= t.amount
            balance[t.receiver] += t.amount
        return {name: value for name, value in balance.items() if value != 0}
