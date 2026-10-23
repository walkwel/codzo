// codzo C++ runtime: JSON <-> STL values for the generated driver.
// Inlined into main.cpp *before* the candidate's code (after <bits/stdc++.h>), so macros
// in the submission cannot affect it. Node/struct overloads are generated per problem.
namespace cz {

[[noreturn]] inline void internal_error(const std::string& msg) {
    std::fprintf(stderr, "[codzo] internal error: %s\n", msg.c_str());
    std::fflush(stderr);
    std::_Exit(3);
}

[[noreturn]] inline void output_error(const std::string& msg) {
    std::fprintf(stderr, "[codzo] output error: %s\n", msg.c_str());
    std::fflush(stderr);
    std::_Exit(4);
}

struct In {
    std::string buf;
    size_t p = 0;

    In() {
        static char chunk[1 << 16];
        size_t n;
        while ((n = std::fread(chunk, 1, sizeof chunk, stdin)) > 0) buf.append(chunk, n);
    }

    [[noreturn]] void fail(const char* what) {
        internal_error(std::string("malformed input: ") + what + " at offset " + std::to_string(p));
    }

    void ws() {
        while (p < buf.size() && (buf[p] == ' ' || buf[p] == '\n' || buf[p] == '\r' || buf[p] == '\t')) ++p;
    }

    void expect(char c) {
        ws();
        if (p >= buf.size() || buf[p] != c) fail("unexpected character");
        ++p;
    }

    bool accept(char c) {
        ws();
        if (p < buf.size() && buf[p] == c) { ++p; return true; }
        return false;
    }

    bool accept_null() {
        ws();
        if (buf.compare(p, 4, "null") == 0) { p += 4; return true; }
        return false;
    }

    long long integer() {
        ws();
        bool neg = false;
        if (p < buf.size() && buf[p] == '-') { neg = true; ++p; }
        if (p >= buf.size() || buf[p] < '0' || buf[p] > '9') fail("expected an integer");
        unsigned long long v = 0;
        while (p < buf.size() && buf[p] >= '0' && buf[p] <= '9') v = v * 10 + (unsigned)(buf[p++] - '0');
        return neg ? (long long)(0ULL - v) : (long long)v;
    }

    double real() {
        ws();
        size_t s = p;
        while (p < buf.size() && std::strchr("+-0123456789.eE", buf[p]) != nullptr && buf[p] != '\0') ++p;
        if (s == p) fail("expected a number");
        return std::strtod(buf.substr(s, p - s).c_str(), nullptr);
    }

    bool boolean() {
        ws();
        if (buf.compare(p, 4, "true") == 0) { p += 4; return true; }
        if (buf.compare(p, 5, "false") == 0) { p += 5; return false; }
        fail("expected a boolean");
    }

    unsigned hex4() {
        if (p + 4 > buf.size()) fail("bad unicode escape");
        unsigned v = 0;
        for (int i = 0; i < 4; ++i) {
            char c = buf[p++];
            v <<= 4;
            if (c >= '0' && c <= '9') v |= (unsigned)(c - '0');
            else if (c >= 'a' && c <= 'f') v |= (unsigned)(c - 'a' + 10);
            else if (c >= 'A' && c <= 'F') v |= (unsigned)(c - 'A' + 10);
            else fail("bad unicode escape");
        }
        return v;
    }

    static void utf8(std::string& out, unsigned cp) {
        if (cp < 0x80) out.push_back((char)cp);
        else if (cp < 0x800) { out.push_back((char)(0xC0 | (cp >> 6))); out.push_back((char)(0x80 | (cp & 0x3F))); }
        else if (cp < 0x10000) {
            out.push_back((char)(0xE0 | (cp >> 12)));
            out.push_back((char)(0x80 | ((cp >> 6) & 0x3F)));
            out.push_back((char)(0x80 | (cp & 0x3F)));
        } else {
            out.push_back((char)(0xF0 | (cp >> 18)));
            out.push_back((char)(0x80 | ((cp >> 12) & 0x3F)));
            out.push_back((char)(0x80 | ((cp >> 6) & 0x3F)));
            out.push_back((char)(0x80 | (cp & 0x3F)));
        }
    }

    std::string str() {
        expect('"');
        std::string out;
        for (;;) {
            if (p >= buf.size()) fail("unterminated string");
            char c = buf[p++];
            if (c == '"') break;
            if (c != '\\') { out.push_back(c); continue; }
            if (p >= buf.size()) fail("bad escape");
            char e = buf[p++];
            switch (e) {
                case '"': out.push_back('"'); break;
                case '\\': out.push_back('\\'); break;
                case '/': out.push_back('/'); break;
                case 'b': out.push_back('\b'); break;
                case 'f': out.push_back('\f'); break;
                case 'n': out.push_back('\n'); break;
                case 'r': out.push_back('\r'); break;
                case 't': out.push_back('\t'); break;
                case 'u': {
                    unsigned cp = hex4();
                    if (cp >= 0xD800 && cp <= 0xDBFF && p + 1 < buf.size() && buf[p] == '\\' && buf[p + 1] == 'u') {
                        p += 2;
                        unsigned lo = hex4();
                        cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                    }
                    utf8(out, cp);
                    break;
                }
                default: fail("bad escape");
            }
        }
        return out;
    }

    void end() {
        ws();
        if (p != buf.size()) fail("unexpected trailing data");
    }
};

struct Out {
    std::string s;

    void raw(char c) { s.push_back(c); }
    void raw(const char* x) { s.append(x); }
    void nul() { s.append("null"); }

    template <class T>
    void integer(T v) {
        char b[32];
        auto r = std::to_chars(b, b + sizeof b, v);
        s.append(b, r.ptr);
    }

    void real(double v) {
        if (!std::isfinite(v)) { nul(); return; }
        char b[64];
        auto r = std::to_chars(b, b + sizeof b, v);
        s.append(b, r.ptr);
    }

    void str(const std::string& x) {
        s.push_back('"');
        for (unsigned char c : x) {
            switch (c) {
                case '"': s.append("\\\""); break;
                case '\\': s.append("\\\\"); break;
                case '\n': s.append("\\n"); break;
                case '\r': s.append("\\r"); break;
                case '\t': s.append("\\t"); break;
                case '\b': s.append("\\b"); break;
                case '\f': s.append("\\f"); break;
                default:
                    if (c < 0x20) {
                        char b[8];
                        std::snprintf(b, sizeof b, "\\u%04x", c);
                        s.append(b);
                    } else {
                        s.push_back((char)c);
                    }
            }
        }
        s.push_back('"');
    }

    void save() {
        FILE* f = std::fopen("result.json", "wb");
        if (!f) internal_error("cannot create result file");
        std::fwrite(s.data(), 1, s.size(), f);
        std::fclose(f);
    }
};

// ---- readers ---------------------------------------------------------------------------
inline void read(In& in, int& x) {
    long long v = in.integer();
    if (v < INT_MIN || v > INT_MAX) in.fail("integer out of 32-bit range");
    x = (int)v;
}
inline void read(In& in, long long& x) { x = in.integer(); }
inline void read(In& in, double& x) { x = in.real(); }
inline void read(In& in, bool& x) { x = in.boolean(); }
inline void read(In& in, std::string& x) { x = in.str(); }
inline void read(In& in, char& x) {
    std::string s = in.str();
    if (s.size() != 1) in.fail("expected a single character");
    x = s[0];
}

template <class T>
void read(In& in, std::vector<T>& v) {
    v.clear();
    in.expect('[');
    if (in.accept(']')) return;
    do {
        T x{};
        read(in, x);
        v.push_back(std::move(x));
    } while (in.accept(','));
    in.expect(']');
}

inline void key_from(In&, const std::string& s, std::string& k) { k = s; }
inline void key_from(In& in, const std::string& s, char& k) {
    if (s.size() != 1) in.fail("expected a single-character key");
    k = s[0];
}
inline void key_from(In&, const std::string& s, int& k) { k = std::stoi(s); }
inline void key_from(In&, const std::string& s, long long& k) { k = std::stoll(s); }

template <class K, class V>
void read(In& in, std::unordered_map<K, V>& m) {
    m.clear();
    in.expect('{');
    if (in.accept('}')) return;
    do {
        std::string ks = in.str();
        in.expect(':');
        K k{};
        key_from(in, ks, k);
        V v{};
        read(in, v);
        m[k] = std::move(v);
    } while (in.accept(','));
    in.expect('}');
}

// ---- writers ---------------------------------------------------------------------------
template <class T, typename std::enable_if<std::is_integral<T>::value && !std::is_same<T, bool>::value &&
                                               !std::is_same<T, char>::value,
                                           int>::type = 0>
void write(Out& o, T x) { o.integer(x); }
inline void write(Out& o, bool x) { o.raw(x ? "true" : "false"); }
inline void write(Out& o, char x) { o.str(std::string(1, x)); }
inline void write(Out& o, double x) { o.real(x); }
inline void write(Out& o, float x) { o.real((double)x); }
inline void write(Out& o, const std::string& x) { o.str(x); }
inline void write(Out& o, const char* x) {
    if (x == nullptr) o.nul();
    else o.str(x);
}

template <class T, class A>
void write(Out& o, const std::vector<T, A>& v) {
    o.raw('[');
    for (size_t i = 0; i < v.size(); ++i) {
        if (i) o.raw(',');
        if constexpr (std::is_same<T, bool>::value) write(o, (bool)v[i]);
        else write(o, v[i]);
    }
    o.raw(']');
}

inline void write_key(Out& o, const std::string& k) { o.str(k); }
inline void write_key(Out& o, char k) { o.str(std::string(1, k)); }
template <class T, typename std::enable_if<std::is_integral<T>::value, int>::type = 0>
void write_key(Out& o, T k) { o.str(std::to_string(k)); }

template <class M>
void write_map(Out& o, const M& m) {
    o.raw('{');
    bool first = true;
    for (const auto& kv : m) {
        if (!first) o.raw(',');
        first = false;
        write_key(o, kv.first);
        o.raw(':');
        write(o, kv.second);
    }
    o.raw('}');
}

template <class K, class V, class H, class E, class A>
void write(Out& o, const std::unordered_map<K, V, H, E, A>& m) { write_map(o, m); }
template <class K, class V, class C, class A>
void write(Out& o, const std::map<K, V, C, A>& m) { write_map(o, m); }

}  // namespace cz
