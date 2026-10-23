You are given a list of `transactions`. Each transaction is an object

```json
{"sender": "alice", "receiver": "bob", "amount": 50}
```

meaning `sender` paid `amount` to `receiver`.

Return a **map** from each person's name to their **net balance** (total received minus total sent). People whose net balance is exactly `0` must be **omitted**.

In each language the transaction is a native type (Python class, Java class, C++ struct, C struct) and the result is the language's hash map (`dict`, `Map<String, Long>`, `unordered_map<string, long long>`; in C, an array of `StringLongEntry` key/value pairs).

**Constraints**

- `1 <= transactions.length <= 10^5`
- `1 <= amount <= 10^9`
- Names are 1-12 lowercase English letters; `sender != receiver`.
- Balances can exceed the 32-bit integer range.
