import pytest

from codzo.types import TypeErrorInSpec, parse_structs, parse_type, validate_value


@pytest.mark.parametrize(
    "text",
    ["int", "long", "double", "bool", "char", "string", "int[]", "int[][]", "list<int>", "list<list<string>>",
     "map<string,int>", "map<int,long[]>", "ListNode", "TreeNode[]", "list<map<char,double>>"],
)
def test_round_trip(text):
    assert str(parse_type(text)) == text


def test_whitespace_is_ignored():
    assert str(parse_type(" map < string , list<int> > ")) == "map<string,list<int>>"


@pytest.mark.parametrize("text", ["integer", "int[", "list<int", "map<double,int>", "map<string>", "list<int>[]", "int int"])
def test_invalid_types(text):
    with pytest.raises(TypeErrorInSpec):
        parse_type(text)


def test_structs_and_recursion_check():
    structs = parse_structs({"Point": [{"name": "x", "type": "int"}, {"name": "y", "type": "int"}]})
    assert parse_type("Point[]", set(structs)).elem.name == "Point"
    with pytest.raises(TypeErrorInSpec):
        parse_structs({"Node": [{"name": "child", "type": "Node"}]})
    with pytest.raises(TypeErrorInSpec):
        parse_structs({"Bad": [{"name": "class", "type": "int"}]})  # keyword in Java/C++/Python


def test_validate_value():
    validate_value([1, 2], parse_type("int[]"), {})
    validate_value({"1": "a"}, parse_type("map<int,string>"), {})
    validate_value([1, None, 2], parse_type("TreeNode"), {})
    for value, text in [([1, "2"], "int[]"), (2**31, "int"), (True, "int"), ("ab", "char"), ({"x": 1}, "map<int,int>"), ([None], "TreeNode")]:
        with pytest.raises(ValueError):
            validate_value(value, parse_type(text), {})
