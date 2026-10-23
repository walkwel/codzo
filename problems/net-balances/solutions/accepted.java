class Solution {
    public Map<String, Long> netBalances(Transaction[] transactions) {
        Map<String, Long> balance = new HashMap<>();
        for (Transaction t : transactions) {
            balance.merge(t.sender, -(long) t.amount, Long::sum);
            balance.merge(t.receiver, (long) t.amount, Long::sum);
        }
        balance.values().removeIf(v -> v == 0);
        return balance;
    }
}
