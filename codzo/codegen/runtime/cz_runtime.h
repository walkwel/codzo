/* codzo C runtime: JSON scanner/writer for the generated driver.
 * Inlined into main.c before the candidate's code; every symbol is prefixed with cz_. */
static char* cz_in;
static size_t cz_in_len, cz_pos;
static char* cz_out;
static size_t cz_out_len, cz_out_cap;

static void cz_internal(const char* msg) {
    fprintf(stderr, "[codzo] internal error: %s at offset %zu\n", msg, cz_pos);
    fflush(stderr);
    _Exit(3);
}

static void cz_output_error(const char* msg) {
    fprintf(stderr, "[codzo] output error: %s\n", msg);
    fflush(stderr);
    _Exit(4);
}

static void* cz_alloc(size_t n) {
    void* p = malloc(n ? n : 1);
    if (!p) { fprintf(stderr, "[codzo] out of memory\n"); _Exit(1); }
    return p;
}

static void* cz_grow(void* p, size_t n) {
    p = realloc(p, n ? n : 1);
    if (!p) { fprintf(stderr, "[codzo] out of memory\n"); _Exit(1); }
    return p;
}

static void cz_load_input(void) {
    size_t cap = 1 << 16, n;
    cz_in = (char*)cz_alloc(cap + 1);
    while ((n = fread(cz_in + cz_in_len, 1, cap - cz_in_len, stdin)) > 0) {
        cz_in_len += n;
        if (cz_in_len == cap) { cap *= 2; cz_in = (char*)cz_grow(cz_in, cap + 1); }
    }
    cz_in[cz_in_len] = '\0'; /* lets strtod stop at the end of the buffer */
}

static void cz_ws(void) {
    while (cz_pos < cz_in_len) {
        char c = cz_in[cz_pos];
        if (c == ' ' || c == '\n' || c == '\r' || c == '\t') cz_pos++;
        else break;
    }
}

static void cz_expect(char c) {
    cz_ws();
    if (cz_pos >= cz_in_len || cz_in[cz_pos] != c) cz_internal("malformed input: unexpected character");
    cz_pos++;
}

static bool cz_accept(char c) {
    cz_ws();
    if (cz_pos < cz_in_len && cz_in[cz_pos] == c) { cz_pos++; return true; }
    return false;
}

static bool cz_accept_null(void) {
    cz_ws();
    if (cz_pos + 4 <= cz_in_len && memcmp(cz_in + cz_pos, "null", 4) == 0) { cz_pos += 4; return true; }
    return false;
}

static long long cz_read_ll(void) {
    cz_ws();
    bool neg = false;
    if (cz_pos < cz_in_len && cz_in[cz_pos] == '-') { neg = true; cz_pos++; }
    if (cz_pos >= cz_in_len || cz_in[cz_pos] < '0' || cz_in[cz_pos] > '9') cz_internal("malformed input: expected an integer");
    unsigned long long v = 0;
    while (cz_pos < cz_in_len && cz_in[cz_pos] >= '0' && cz_in[cz_pos] <= '9') v = v * 10 + (unsigned)(cz_in[cz_pos++] - '0');
    return neg ? (long long)(0ULL - v) : (long long)v;
}

static int cz_read_int(void) {
    long long v = cz_read_ll();
    if (v < INT_MIN || v > INT_MAX) cz_internal("malformed input: integer out of 32-bit range");
    return (int)v;
}

static double cz_read_double(void) {
    cz_ws();
    char* end;
    double v = strtod(cz_in + cz_pos, &end);
    if (end == cz_in + cz_pos) cz_internal("malformed input: expected a number");
    cz_pos = (size_t)(end - cz_in);
    return v;
}

static bool cz_read_bool(void) {
    cz_ws();
    if (cz_pos + 4 <= cz_in_len && memcmp(cz_in + cz_pos, "true", 4) == 0) { cz_pos += 4; return true; }
    if (cz_pos + 5 <= cz_in_len && memcmp(cz_in + cz_pos, "false", 5) == 0) { cz_pos += 5; return false; }
    cz_internal("malformed input: expected a boolean");
    return false;
}

static unsigned cz_hex4(void) {
    unsigned v = 0;
    if (cz_pos + 4 > cz_in_len) cz_internal("malformed input: bad unicode escape");
    for (int i = 0; i < 4; i++) {
        char c = cz_in[cz_pos++];
        v <<= 4;
        if (c >= '0' && c <= '9') v |= (unsigned)(c - '0');
        else if (c >= 'a' && c <= 'f') v |= (unsigned)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') v |= (unsigned)(c - 'A' + 10);
        else cz_internal("malformed input: bad unicode escape");
    }
    return v;
}

/* Returns a malloc'd, NUL-terminated UTF-8 string. */
static char* cz_read_str(void) {
    cz_expect('"');
    size_t cap = 16, n = 0;
    char* s = (char*)cz_alloc(cap);
    for (;;) {
        if (cz_pos >= cz_in_len) cz_internal("malformed input: unterminated string");
        if (n + 5 >= cap) { cap *= 2; s = (char*)cz_grow(s, cap); }
        char c = cz_in[cz_pos++];
        if (c == '"') break;
        if (c != '\\') { s[n++] = c; continue; }
        if (cz_pos >= cz_in_len) cz_internal("malformed input: bad escape");
        char e = cz_in[cz_pos++];
        unsigned cp;
        switch (e) {
            case '"': s[n++] = '"'; break;
            case '\\': s[n++] = '\\'; break;
            case '/': s[n++] = '/'; break;
            case 'b': s[n++] = '\b'; break;
            case 'f': s[n++] = '\f'; break;
            case 'n': s[n++] = '\n'; break;
            case 'r': s[n++] = '\r'; break;
            case 't': s[n++] = '\t'; break;
            case 'u':
                cp = cz_hex4();
                if (cp >= 0xD800 && cp <= 0xDBFF && cz_pos + 1 < cz_in_len && cz_in[cz_pos] == '\\' && cz_in[cz_pos + 1] == 'u') {
                    cz_pos += 2;
                    unsigned lo = cz_hex4();
                    cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                }
                if (cp < 0x80) s[n++] = (char)cp;
                else if (cp < 0x800) { s[n++] = (char)(0xC0 | (cp >> 6)); s[n++] = (char)(0x80 | (cp & 0x3F)); }
                else if (cp < 0x10000) {
                    s[n++] = (char)(0xE0 | (cp >> 12));
                    s[n++] = (char)(0x80 | ((cp >> 6) & 0x3F));
                    s[n++] = (char)(0x80 | (cp & 0x3F));
                } else {
                    s[n++] = (char)(0xF0 | (cp >> 18));
                    s[n++] = (char)(0x80 | ((cp >> 12) & 0x3F));
                    s[n++] = (char)(0x80 | ((cp >> 6) & 0x3F));
                    s[n++] = (char)(0x80 | (cp & 0x3F));
                }
                break;
            default: cz_internal("malformed input: bad escape");
        }
    }
    s[n] = '\0';
    return s;
}

static char cz_read_char(void) {
    char* s = cz_read_str();
    if (s[0] == '\0' || s[1] != '\0') cz_internal("malformed input: expected a single character");
    char c = s[0];
    free(s);
    return c;
}

/* Reads an object key followed by ':' (caller frees). */
static char* cz_read_key(void) {
    char* k = cz_read_str();
    cz_expect(':');
    return k;
}

static void cz_end_input(void) {
    cz_ws();
    if (cz_pos != cz_in_len) cz_internal("malformed input: unexpected trailing data");
}

/* ---- writer ------------------------------------------------------------------------- */
static void cz_put(const char* s, size_t n) {
    if (cz_out_len + n > cz_out_cap) {
        size_t cap = cz_out_cap ? cz_out_cap : 4096;
        while (cz_out_len + n > cap) cap *= 2;
        cz_out = (char*)cz_grow(cz_out, cap);
        cz_out_cap = cap;
    }
    memcpy(cz_out + cz_out_len, s, n);
    cz_out_len += n;
}

static void cz_putc(char c) { cz_put(&c, 1); }
static void cz_null(void) { cz_put("null", 4); }

static void cz_w_ll(long long v) {
    char b[32];
    int n = snprintf(b, sizeof b, "%lld", v);
    cz_put(b, (size_t)n);
}

static void cz_w_int(int v) { cz_w_ll(v); }

static void cz_w_double(double v) {
    if (isnan(v) || isinf(v)) { cz_null(); return; }
    char b[48];
    int n = snprintf(b, sizeof b, "%.17g", v);
    cz_put(b, (size_t)n);
}

static void cz_w_bool(bool v) {
    if (v) cz_put("true", 4);
    else cz_put("false", 5);
}

static void cz_w_str(const char* s) {
    if (!s) { cz_null(); return; }
    cz_putc('"');
    for (const unsigned char* p = (const unsigned char*)s; *p; p++) {
        switch (*p) {
            case '"': cz_put("\\\"", 2); break;
            case '\\': cz_put("\\\\", 2); break;
            case '\n': cz_put("\\n", 2); break;
            case '\r': cz_put("\\r", 2); break;
            case '\t': cz_put("\\t", 2); break;
            case '\b': cz_put("\\b", 2); break;
            case '\f': cz_put("\\f", 2); break;
            default:
                if (*p < 0x20) {
                    char b[8];
                    snprintf(b, sizeof b, "\\u%04x", *p);
                    cz_put(b, 6);
                } else {
                    cz_putc((char)*p);
                }
        }
    }
    cz_putc('"');
}

static void cz_w_char(char c) {
    char b[2] = {c, '\0'};
    cz_w_str(b);
}

static void cz_check_array(const void* a, int n) {
    if (n < 0) cz_output_error("the returned size is negative");
    if (n > 0 && a == NULL) cz_output_error("returned a NULL array with a non-zero size");
}

static void cz_save_result(void) {
    FILE* f = fopen("result.json", "wb");
    if (!f) cz_internal("cannot create result file");
    if (cz_out_len) fwrite(cz_out, 1, cz_out_len, f);
    fclose(f);
}
