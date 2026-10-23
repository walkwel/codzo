class Solution:
    def netBalances(self, transactions: List[Transaction]) -> Dict[str, int]:
        # Bug: keeps a snapshot of the whole ledger after every transaction (quadratic memory).
        ledger, snapshots = [], []
        for t in transactions:
            ledger.append((t.sender, t.receiver, t.amount))
            snapshots.append(list(ledger))
        balance = defaultdict(int)
        for sender, receiver, amount in snapshots[-1]:
            balance[sender] -= amount
            balance[receiver] += amount
        return {name: value for name, value in balance.items() if value != 0}
