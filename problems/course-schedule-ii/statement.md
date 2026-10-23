There are a total of `numCourses` courses you have to take, labeled from `0` to `numCourses - 1`. You are given an array `prerequisites` where `prerequisites[i] = [a_i, b_i]` indicates that you **must** take course `b_i` first if you want to take course `a_i`.

Return *the ordering of courses you should take to finish all courses*. If there are many valid answers, return **any** of them. If it is impossible to finish all courses, return **an empty array**.

**Constraints**

- `1 <= numCourses <= 10^5`
- `0 <= prerequisites.length <= 2 * 10^5`
- `prerequisites[i].length == 2`
- `0 <= a_i, b_i < numCourses`
- All the pairs `[a_i, b_i]` are distinct (a pair may be a self-loop `[x, x]`, which makes the schedule impossible).
