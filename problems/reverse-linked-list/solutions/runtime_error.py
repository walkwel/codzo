class Solution:
    def reverseList(self, head: Optional[ListNode]) -> Optional[ListNode]:
        # Bug: assumes the list is never empty (AttributeError when head is None).
        first_value = head.val
        prev = None
        while head:
            head.next, prev, head = prev, head, head.next
        return prev
