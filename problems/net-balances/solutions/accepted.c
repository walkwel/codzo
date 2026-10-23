/* Open-addressing hash table from name -> balance, then emit the non-zero entries. */
typedef struct {
    char* name;
    long long balance;
} Slot;

static unsigned long long hash_name(const char* s) {
    unsigned long long h = 1469598103934665603ULL; /* FNV-1a */
    while (*s) {
        h ^= (unsigned char)*s++;
        h *= 1099511628211ULL;
    }
    return h;
}

struct StringLongEntry* netBalances(struct Transaction* transactions, int transactionsSize, int* returnSize) {
    size_t cap = 16;
    while (cap < (size_t)transactionsSize * 4) cap <<= 1; /* <= 2n names, load factor <= 0.5 */
    Slot* table = calloc(cap, sizeof(Slot));
    for (int i = 0; i < transactionsSize; i++) {
        for (int side = 0; side < 2; side++) {
            char* name = side ? transactions[i].receiver : transactions[i].sender;
            long long delta = side ? transactions[i].amount : -(long long)transactions[i].amount;
            size_t h = hash_name(name) & (cap - 1);
            while (table[h].name && strcmp(table[h].name, name) != 0) h = (h + 1) & (cap - 1);
            table[h].name = name;
            table[h].balance += delta;
        }
    }
    struct StringLongEntry* out = malloc(sizeof(*out) * cap);
    int n = 0;
    for (size_t h = 0; h < cap; h++)
        if (table[h].name && table[h].balance != 0) {
            out[n].key = table[h].name;
            out[n].value = table[h].balance;
            n++;
        }
    free(table);
    *returnSize = n;
    return out;
}
