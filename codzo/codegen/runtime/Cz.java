import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;

/**
 * codzo Java runtime: a small, fast JSON reader/writer used by the generated driver (Main.java).
 * Copied verbatim into the sandbox next to the candidate's Solution.java.
 */
public final class Cz {
    private Cz() {}

    public static final int EXIT_OK = 0, EXIT_USER_ERROR = 1, EXIT_INTERNAL = 3, EXIT_OUTPUT = 4;

    /** Malformed driver input: a bug in the test data or the judge, not in the submission. */
    public static final class InternalError extends RuntimeException {
        public InternalError(String message) { super(message); }
    }

    /** The submission returned a value that cannot be serialized for the declared type. */
    public static final class OutputError extends RuntimeException {
        public OutputError(String message) { super(message); }
    }

    // ------------------------------------------------------------------------------------
    // reader
    // ------------------------------------------------------------------------------------
    public static final class In {
        private final byte[] b;
        private int p;

        public In(byte[] bytes) { this.b = bytes; }

        public static In stdin() throws IOException { return new In(System.in.readAllBytes()); }

        private InternalError fail(String what) {
            return new InternalError("malformed input: " + what + " at offset " + p);
        }

        public void ws() {
            while (p < b.length) {
                byte c = b[p];
                if (c == ' ' || c == '\n' || c == '\r' || c == '\t') p++;
                else break;
            }
        }

        public void expect(char c) {
            ws();
            if (p >= b.length || b[p] != c) throw fail("expected '" + c + "'");
            p++;
        }

        public boolean accept(char c) {
            ws();
            if (p < b.length && b[p] == c) { p++; return true; }
            return false;
        }

        public boolean acceptNull() {
            ws();
            if (p + 4 <= b.length && b[p] == 'n' && b[p + 1] == 'u' && b[p + 2] == 'l' && b[p + 3] == 'l') {
                p += 4;
                return true;
            }
            return false;
        }

        public long readLong() {
            ws();
            boolean neg = false;
            if (p < b.length && b[p] == '-') { neg = true; p++; }
            if (p >= b.length || b[p] < '0' || b[p] > '9') throw fail("expected an integer");
            long v = 0;
            while (p < b.length && b[p] >= '0' && b[p] <= '9') v = v * 10 + (b[p++] - '0');
            return neg ? -v : v;
        }

        public int readInt() {
            long v = readLong();
            if (v < Integer.MIN_VALUE || v > Integer.MAX_VALUE) throw fail("integer out of 32-bit range");
            return (int) v;
        }

        public double readDouble() {
            ws();
            int s = p;
            while (p < b.length) {
                byte c = b[p];
                if ((c >= '0' && c <= '9') || c == '-' || c == '+' || c == '.' || c == 'e' || c == 'E') p++;
                else break;
            }
            if (s == p) throw fail("expected a number");
            return Double.parseDouble(new String(b, s, p - s, StandardCharsets.US_ASCII));
        }

        private boolean match(String literal) {
            int n = literal.length();
            if (p + n > b.length) return false;
            for (int i = 0; i < n; i++) if (b[p + i] != literal.charAt(i)) return false;
            p += n;
            return true;
        }

        public boolean readBool() {
            ws();
            if (match("true")) return true;
            if (match("false")) return false;
            throw fail("expected a boolean");
        }

        public String readString() {
            expect('"');
            int s = p;
            while (p < b.length && b[p] != '"' && b[p] != '\\') p++;
            if (p < b.length && b[p] == '"') {  // fast path: no escapes
                String r = new String(b, s, p - s, StandardCharsets.UTF_8);
                p++;
                return r;
            }
            StringBuilder sb = new StringBuilder(new String(b, s, p - s, StandardCharsets.UTF_8));
            while (true) {
                if (p >= b.length) throw fail("unterminated string");
                byte c = b[p];
                if (c == '"') { p++; break; }
                if (c == '\\') {
                    if (p + 1 >= b.length) throw fail("bad escape");
                    byte e = b[p + 1];
                    p += 2;
                    switch (e) {
                        case '"': sb.append('"'); break;
                        case '\\': sb.append('\\'); break;
                        case '/': sb.append('/'); break;
                        case 'b': sb.append('\b'); break;
                        case 'f': sb.append('\f'); break;
                        case 'n': sb.append('\n'); break;
                        case 'r': sb.append('\r'); break;
                        case 't': sb.append('\t'); break;
                        case 'u':
                            if (p + 4 > b.length) throw fail("bad unicode escape");
                            sb.append((char) Integer.parseInt(new String(b, p, 4, StandardCharsets.US_ASCII), 16));
                            p += 4;
                            break;
                        default: throw fail("bad escape");
                    }
                } else {
                    int s2 = p;
                    while (p < b.length && b[p] != '"' && b[p] != '\\') p++;
                    sb.append(new String(b, s2, p - s2, StandardCharsets.UTF_8));
                }
            }
            return sb.toString();
        }

        public char readChar() {
            String s = readString();
            if (s.length() != 1) throw fail("expected a single character");
            return s.charAt(0);
        }

        /** Reads an object key and the following ':'. */
        public String readKey() {
            String k = readString();
            expect(':');
            return k;
        }

        public void end() {
            ws();
            if (p != b.length) throw fail("unexpected trailing data");
        }
    }

    // growable primitive buffers (avoid boxing 10^6-element inputs)
    public static final class IntBuf {
        private int[] a = new int[16];
        private int n;
        public void add(int v) { if (n == a.length) a = Arrays.copyOf(a, n * 2); a[n++] = v; }
        public int[] toArray() { return Arrays.copyOf(a, n); }
    }

    public static final class LongBuf {
        private long[] a = new long[16];
        private int n;
        public void add(long v) { if (n == a.length) a = Arrays.copyOf(a, n * 2); a[n++] = v; }
        public long[] toArray() { return Arrays.copyOf(a, n); }
    }

    public static final class DoubleBuf {
        private double[] a = new double[16];
        private int n;
        public void add(double v) { if (n == a.length) a = Arrays.copyOf(a, n * 2); a[n++] = v; }
        public double[] toArray() { return Arrays.copyOf(a, n); }
    }

    // ------------------------------------------------------------------------------------
    // writer
    // ------------------------------------------------------------------------------------
    public static final class Out {
        private final StringBuilder sb = new StringBuilder(1 << 12);

        public void raw(char c) { sb.append(c); }
        public void nul() { sb.append("null"); }
        public void writeLong(long v) { sb.append(v); }
        public void writeBool(boolean v) { sb.append(v ? "true" : "false"); }
        public void writeChar(char c) { writeString(String.valueOf(c)); }

        public void writeDouble(double v) {
            if (Double.isNaN(v) || Double.isInfinite(v)) sb.append("null");
            else sb.append(v);
        }

        public void writeString(String s) {
            if (s == null) { nul(); return; }
            sb.append('"');
            for (int i = 0, n = s.length(); i < n; i++) {
                char c = s.charAt(i);
                switch (c) {
                    case '"': sb.append("\\\""); break;
                    case '\\': sb.append("\\\\"); break;
                    case '\n': sb.append("\\n"); break;
                    case '\r': sb.append("\\r"); break;
                    case '\t': sb.append("\\t"); break;
                    case '\b': sb.append("\\b"); break;
                    case '\f': sb.append("\\f"); break;
                    default:
                        if (c < 0x20) sb.append(String.format("\\u%04x", (int) c));
                        else sb.append(c);
                }
            }
            sb.append('"');
        }

        public void save(String path) throws IOException {
            try (FileOutputStream f = new FileOutputStream(path)) {
                f.write(sb.toString().getBytes(StandardCharsets.UTF_8));
            }
        }
    }

    // ------------------------------------------------------------------------------------
    // error reporting
    // ------------------------------------------------------------------------------------
    /** Prints the failure (if any) the way the judge expects and returns the exit code. */
    public static int report(Throwable e) {
        if (e == null) return EXIT_OK;
        if (e instanceof InternalError) {
            System.err.println("[codzo] internal error: " + e.getMessage());
            return EXIT_INTERNAL;
        }
        if (e instanceof OutputError) {
            System.err.println("[codzo] output error: " + e.getMessage());
            return EXIT_OUTPUT;
        }
        StringBuilder sb = new StringBuilder();
        sb.append("Exception in solution: ").append(e).append('\n');
        int shown = 0;
        for (StackTraceElement el : e.getStackTrace()) {
            if (!"Solution.java".equals(el.getFileName())) continue;
            if (++shown > 20) { sb.append("\t...\n"); break; }
            sb.append("\tat ").append(el).append('\n');
        }
        System.err.print(sb);
        return EXIT_USER_ERROR;
    }
}
