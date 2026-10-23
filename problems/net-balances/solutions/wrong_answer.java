class Solution {
    public Map<String, Long> netBalances(Transaction[] transactions) {
        // Bug: accumulates in int, which silently overflows on large balances.
        Map<String, Integer> balance = new HashMap<>();
        for (Transaction t : transactions) {
            balance.merge(t.sender, -t.amount, Integer::sum);
            balance.merge(t.receiver, t.amount, Integer::sum);
        }
        Map<String, Long> out = new HashMap<>();
        for (Map.Entry<String, Integer> e : balance.entrySet())
            if (e.getValue() != 0) out.put(e.getKey(), (long) e.getValue());
        return out;
    }
}
