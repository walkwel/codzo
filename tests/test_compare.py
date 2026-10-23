from codzo.compare import compare, first_difference
from codzo.problems import Comparator


def test_exact():
    assert compare([1, 2], [1, 2], Comparator("exact")) == (True, None)
    ok, msg = compare([1, 2, 3], [1, 5, 3], Comparator("exact"))
    assert not ok and "[1]" in msg
    assert compare(2, 2.0, Comparator("exact"))[0]  # numbers compare by value
    assert not compare(1, True, Comparator("exact"))[0]  # bools never equal numbers
    assert not compare([1, 2], [1, 2, 3], Comparator("exact"))[0]


def test_maps_ignore_key_order():
    assert compare({"a": 1, "b": 2}, {"b": 2, "a": 1}, Comparator("exact"))[0]
    ok, msg = compare({"a": 1}, {"a": 1, "z": 0}, Comparator("exact"))
    assert not ok and "unexpected key" in msg


def test_float_tolerance():
    cmp = Comparator("float", tolerance=1e-5)
    assert compare(2.5, 2.500001, cmp)[0]
    assert not compare(2.5, 2.51, cmp)[0]
    assert compare(1e12, 1e12 + 1, cmp)[0]  # relative for big magnitudes


def test_unordered():
    assert compare([0, 1], [1, 0], Comparator("unordered"))[0]
    assert not compare([[1, 2]], [[2, 1]], Comparator("unordered"))[0]
    assert compare([["eat", "tea"], ["bat"]], [["bat"], ["tea", "eat"]], Comparator("unordered_deep"))[0]
    assert not compare([["a", "a"]], [["a"]], Comparator("unordered_deep"))[0]  # duplicates still count


def test_custom_checker_messages():
    def check(inputs, expected, actual):
        return actual == inputs["want"], "nope"

    assert compare(None, 3, Comparator("custom", checker=check), inputs=lambda: {"want": 3}) == (True, None)
    assert compare(None, 4, Comparator("custom", checker=check), inputs=lambda: {"want": 3}) == (False, "nope")


def test_first_difference_reports_lengths():
    assert "expected 3 elements, got 2" in first_difference([1, 2, 3], [1, 2])
