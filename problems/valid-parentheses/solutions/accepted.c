bool isValid(char* s) {
    size_t n = strlen(s), top = 0;
    char* stack = malloc(n + 1);
    bool ok = true;
    for (size_t i = 0; i < n && ok; i++) {
        char c = s[i];
        if (c == '(' || c == '[' || c == '{') {
            stack[top++] = c;
        } else if (top == 0) {
            ok = false;
        } else {
            char open = stack[--top];
            ok = (c == ')' && open == '(') || (c == ']' && open == '[') || (c == '}' && open == '{');
        }
    }
    free(stack);
    return ok && top == 0;
}
