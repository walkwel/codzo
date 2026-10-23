struct ListNode* reverseList(struct ListNode* head) {
    /* Bug: only swaps the first two values (correct for length <= 2 only). */
    if (head && head->next) {
        int t = head->val;
        head->val = head->next->val;
        head->next->val = t;
    }
    return head;
}
