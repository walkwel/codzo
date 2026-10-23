class Solution {
    public boolean isValid(String s) {
        // Bug: only counts brackets, so "([)]" is wrongly accepted.
        int round = 0, square = 0, curly = 0;
        for (char c : s.toCharArray()) {
            switch (c) {
                case '(': round++; break;
                case ')': round--; break;
                case '[': square++; break;
                case ']': square--; break;
                case '{': curly++; break;
                case '}': curly--; break;
            }
            if (round < 0 || square < 0 || curly < 0) return false;
        }
        return round == 0 && square == 0 && curly == 0;
    }
}
