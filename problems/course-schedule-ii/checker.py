"""Accept any ordering that respects every prerequisite; [] only when none exists."""


def check(inputs, expected, actual):
    n = inputs["numCourses"]
    prerequisites = inputs["prerequisites"]
    if expected == []:  # the reference found a cycle
        return (True, None) if actual == [] else (False, "a valid ordering does not exist (the prerequisites contain a cycle); expected []")
    if not isinstance(actual, list):
        return False, "expected an array of course ids"
    if actual == []:
        return False, "returned [] but a valid ordering exists"
    if len(actual) != n:
        return False, f"expected an ordering of all {n} courses, got {len(actual)} ids"
    position = [-1] * n
    for i, course in enumerate(actual):
        if isinstance(course, bool) or not isinstance(course, int) or not 0 <= course < n:
            return False, f"invalid course id {course!r} at index {i}"
        if position[course] != -1:
            return False, f"course {course} appears more than once"
        position[course] = i
    for a, b in prerequisites:
        if position[b] > position[a]:
            return False, f"course {b} must come before course {a}"
    return True, None
