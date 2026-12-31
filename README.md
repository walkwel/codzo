# Walkwel Assess

A configurable technical assessment platform for creating, running, evaluating and reviewing online tests. It supports timed rounds, a browser coding workspace, isolated code execution, optional written approaches and administrator monitoring. The coding judge is built around the existing self-hosted C, C++, Java and Python compiler; its language drivers, comparisons and go-judge sandbox remain the execution core.

The application includes a branded candidate experience, a Monaco coding workspace and an administrator control center. Candidates join with an assessment code, name, roll/admission number, course and private PIN. The server assigns a balanced random question set and enforces a persistent deadline. Drafts autosave separately per problem and language; run checks examples and submit evaluates all tests through durable workers. Each problem evaluates its latest code and its latest written approach and counts the higher; a new submission replaces only the earlier one of the same kind. Each problem and per-set aptitude question belongs to one set. Optional written/pseudocode answers receive strict, provisional OpenAI grades, with audited human review.

Administrators author and schedule assessments, configure sets and marks, preview/import JSON problem packs, monitor candidates, inspect submitted source and verdicts, export CSV, record hiring decisions, grant audited time extensions and recover candidate access. Published assessments and test snapshots are immutable. Sessions, drafts, jobs and reports persist in PostgreSQL (SQLite for local development).

- [Project overview](PROJECT_OVERVIEW.md)
- [Platform plan and edge cases](docs/platform-plan.md)
- [Deployment, configuration and backups](docs/deployment.md)
- [JSON problem import and generation prompt](docs/problem-import.md)
- [Written approaches, strict AI grading and human review](docs/written-solutions.md)
- [Verification results and capacity limitations](docs/testing.md)
- [Existing execution-engine decision](docs/execution-engine.md)

## Quick start

For a Docker deployment, ensure the existing `common-postgres` container and database are available. Copy `.env.example` to `.env`, set `CODZO_DATABASE_URL_DOCKER` and unique administrator and sandbox secrets, then run:

```sh
sh scripts/deploy-compose.sh
```

Open <http://localhost:8077/admin> to sign in as an administrator (candidates sign in at <http://localhost:8077>). The initial administrator password comes from your environment; there is no shared default password. All Compose services share `codzo-net`; PostgreSQL is also reached over `common-backend`. Configure HTTPS and secure cookies before inviting external candidates. See the deployment guide before replacing an existing Compose installation.

For this existing Windows checkout, the compiler sandbox can continue running while the new local platform uses another port:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File scripts/start-local.ps1
```

The helper builds the UI, requests an initial administrator password privately and serves <http://127.0.0.1:8078>. It requires Node 24 and the virtual environment; see the deployment guide for setup. Use `-SkipBuild` after an unchanged build. Your existing administrator password is retained on later launches.

Create an assessment, select problems and weights for each set, publish it and share its access code. The tested sample bank contains 12 problems. The authenticated original compiler playground remains available at `/playground`; CLI commands below remain useful for compiler development. API documentation is at `/docs`.

## Compiler development

The execution engine generates function-style drivers, compiles once per submission and runs tests in isolated go-judge environments. It supports typed JSON inputs, custom structures, hidden-test confidentiality and language-adjusted resource limits. Do not expose the sandbox directly in production.

## Testing across languages

| What | Command | What it proves |
|---|---|---|
| Self-test | `python -m codzo selftest` | Judges every file in `problems/*/solutions/` against **all** tests and checks the verdict encoded in the file name (`accepted*`, `wrong_answer*`, `time_limit*`, `memory_limit*`, `runtime_error*`, `compile_error*`). Prints a problem × language matrix. 77 runs, ~80 s. |
| Driver conformance | `python -m codzo conformance` | ~40 types (64-bit edge values, unicode/escaped strings, nested lists, maps, trees, structs) round-trip unchanged through the C, C++, Java and Python drivers. |
| One submission | `python -m codzo submit two-sum my.cpp` | Per-test report; `--mode run` = examples only, `--custom '{"nums":[1,2],"target":3}'`, `--reveal` shows hidden-test details, `--json` raw result. |
| Starter code | `python -m codzo template net-balances java` | What a candidate sees for a language. |
| Unit + integration tests | `pytest` | Type system, comparators, every problem's codegen in every language, Python driver on the host; `-m sandbox` tests run when the sandbox is up. |

Example: `selftest` filtered to one problem and two languages:

```powershell
python -m codzo selftest --problem two-sum --lang cpp --lang python
```

API example (PowerShell):

```powershell
$code = Get-Content problems\two-sum\solutions\accepted.cpp -Raw
$body = @{ problem_id = "two-sum"; language = "cpp"; code = $code; mode = "submit" } | ConvertTo-Json
Invoke-RestMethod http://localhost:8077/api/submissions -Method Post -ContentType application/json -Body $body
```

```bash
curl -s localhost:8077/api/submissions -H 'content-type: application/json' \
  -d '{"problem_id":"two-sum","language":"python","mode":"run","code":"class Solution:\n    def twoSum(self, nums, target):\n        return [0, 1]\n"}'
```

## Seeded problems

| Problem | Category | Signature (language-neutral) | Comparator | Largest test |
|---|---|---|---|---|
| two-sum | Arrays & Hashing | `twoSum(nums: int[], target: int) -> int[]` | unordered | n = 10⁵ |
| valid-parentheses | Stack | `isValid(s: string) -> bool` | exact | 10⁶ chars |
| group-anagrams | Strings & Hashing | `groupAnagrams(strs: string[]) -> list<list<string>>` | unordered_deep | 2·10⁴ words |
| reverse-linked-list | Linked List | `reverseList(head: ListNode) -> ListNode` | exact | 2·10⁵ nodes |
| binary-tree-level-order-traversal | Trees (BFS) | `levelOrder(root: TreeNode) -> list<list<int>>` | exact | 10⁵ nodes, depth 10⁵ |
| number-of-islands | Graphs (BFS/DFS) | `numIslands(grid: char[][]) -> int` | exact | 500 × 500 |
| course-schedule-ii | Graphs (Topological Sort) | `findOrder(numCourses: int, prerequisites: int[][]) -> int[]` | custom checker | 10⁵ nodes, 2·10⁵ edges |
| top-k-frequent-elements | Heap / Priority Queue | `topKFrequent(nums: int[], k: int) -> int[]` | unordered | n = 10⁵ |
| longest-increasing-subsequence | Dynamic Programming | `lengthOfLIS(nums: int[]) -> int` | exact | n = 10⁵ (O(n²) TLEs) |
| net-balances | Objects & Hash Maps | `netBalances(transactions: Transaction[]) -> map<string,long>` | exact | 10⁵ objects |
| rotate-image | Matrix (in-place) | `rotate(matrix: int[][]) -> void` (judges the mutated matrix) | exact | 1000 × 1000 |
| median-of-two-sorted-arrays | Binary Search | `findMedianSortedArrays(nums1: int[], nums2: int[]) -> double` | float (1e-5) | 2 × 5·10⁵ |

116 hidden tests (82 MB) are generated deterministically by each problem's `gen.py`; the
expected outputs come from the Python reference solution.

## How a submission is judged

1. **Driver generation** (`codzo/codegen/`): from the problem's signature, generate the
   program around the candidate's code — JSON reader/writer for exactly the parameter and
   return types, the `ListNode`/`TreeNode`/struct definitions, and an entry point that reads
   stdin, calls the function and writes the return value to `result.json`. The candidate's
   own `print`/`cout` goes to stdout and never corrupts the result.
2. **Compile once** in the sandbox; artifacts (`main`, `app.jar`, Python sources) are cached
   in go-judge and copied into a fresh container per test. Compiler errors keep the
   candidate's line numbers (`#line` in C/C++, a separate `Solution.java`, `solution.py`).
3. **Run every test** (in parallel, `CODZO_MAX_PARALLEL_RUNS`) with CPU, wall-clock, memory,
   stack and process limits. Big inputs are streamed by go-judge straight from the read-only
   `/problems` mount — they are never pushed over HTTP.
4. **Compare** with the problem's comparator → `ACCEPTED`, `WRONG_ANSWER`,
   `TIME_LIMIT_EXCEEDED`, `MEMORY_LIMIT_EXCEEDED` (also from `OutOfMemoryError` /
   `MemoryError` / `std::bad_alloc`), `RUNTIME_ERROR` (exceptions, signals), `OUTPUT_LIMIT_EXCEEDED`,
   `COMPILATION_ERROR`, `INTERNAL_ERROR`. The overall verdict is the first failing test;
   `score` = % of tests passed.
5. **Hidden tests stay hidden**: their input, expected output, stdout/stderr and diff are
   never returned (a candidate could otherwise print the hidden inputs). Set
   `CODZO_REVEAL_HIDDEN=1` (or `--reveal` in the CLI) for admins.

Per-language limits: the problem's `time_ms` applies to C/C++; Java gets `2× + 500 ms`
(JVM start-up/JIT), Python `4× + 200 ms`, overridable per problem (`limits.per_language`).
Java's heap is `-Xmx<memory_mb>` with 256 MB of headroom for the JVM itself.

## Problem format

```yaml
# problems/<id>/problem.yaml   (+ statement.md, gen.py, solutions/, tests/)
id: net-balances
title: Net Balances
difficulty: Medium
category: Objects & Hash Maps
structs:                        # optional custom object types
  Transaction:
    - {name: sender, type: string}
    - {name: receiver, type: string}
    - {name: amount, type: int}
function:
  name: netBalances
  params:
    - {name: transactions, type: "Transaction[]"}
  returns: "map<string,long>"   # or `void` + `output_param: <arg>` for in-place problems
comparator: exact               # exact | unordered | unordered_deep | {type: float, tolerance: 1e-5} | custom (checker.py)
limits: {time_ms: 1000, memory_mb: 256}
examples:
  - input: {transactions: [{sender: alice, receiver: bob, amount: 50}]}
    output: {alice: -50, bob: 50}
```

Test data is JSON. How each type reaches the candidate's code:

| Type | Python | Java | C++ | C |
|---|---|---|---|---|
| `int` / `long` | `int` | `int` / `long` | `int` / `long long` | `int` / `long long` |
| `double`, `bool` | `float`, `bool` | `double`, `boolean` | `double`, `bool` | `double`, `bool` |
| `char`, `string` | `str` | `char`, `String` | `char`, `string` | `char`, `char*` |
| `T[]` | `List[T]` | `T[]` | `vector<T>` | `T* x, int xSize` |
| `list<T>` | `List[T]` | `List<T>` | `vector<T>` | `T* x, int xSize` |
| `T[][]` | `List[List[T]]` | `T[][]` | `vector<vector<T>>` | `T** x, int xSize, int* xColSize` |
| `map<K,V>` | `Dict[K, V]` | `Map<K, V>` (HashMap) | `unordered_map<K, V>` | `struct KVEntry* x, int xSize` |
| `ListNode` / `TreeNode` | `ListNode` / `TreeNode` | `ListNode` / `TreeNode` | `ListNode*` / `TreeNode*` | `struct ListNode*` / `struct TreeNode*` |
| struct `Name` | class `Name` | class `Name` | `struct Name` | `struct Name` (by value) |

Returns follow LeetCode's C convention (`int* returnSize`, `int** returnColumnSizes`).
Shapes with no idiomatic C form (3-D arrays, maps of arrays, arrays of maps) automatically
disable C for that problem; the other three languages support any nesting.

### Adding a problem

1. Create `problems/<id>/problem.yaml` + `statement.md` (`python -m codzo template <id> <lang>` shows the generated starter code).
2. Write `solutions/accepted.py` (the reference) and `gen.py` (`generate(rng)` yields `(label, inputs)`), then `python -m codzo gen <id>`.
3. Add `accepted.{c,cpp,java}` plus any `wrong_answer*`/`time_limit*`/… variants and run `python -m codzo selftest --problem <id>`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `CODZO_SANDBOX_URL` | `http://127.0.0.1:5050` | go-judge endpoint |
| `CODZO_SANDBOX_TOKEN` | – | go-judge `-auth-token` (sent as a Bearer token) |
| `CODZO_PROBLEMS_DIR` | `./problems` | problem folders on this machine |
| `CODZO_SANDBOX_PROBLEMS_DIR` | `/problems` | same folder inside the sandbox (stream inputs from disk); empty = send inputs inline |
| `CODZO_MAX_PARALLEL_RUNS` | `4` | concurrent compile/run steps per judge process (match go-judge `-parallelism`) |
| `CODZO_REVEAL_HIDDEN` | `0` | include hidden-test details in results |
| `CODZO_SANDBOX_PARALLELISM` | `6` | (compose) go-judge `-parallelism` |
| `CODZO_WORKER_CONCURRENCY` | `4` | (compose) concurrently claimed evaluation jobs per worker process |
| `CODZO_API_WORKERS` | `4` | (compose) API processes; one serves about 30 requests/s |
| `CODZO_API_DB_POOL_SIZE` / `CODZO_API_DB_MAX_OVERFLOW` | `8` / `8` | (compose) database connections per API process; workers × (size + overflow) + 24 must stay below PostgreSQL `max_connections` |
| `CODZO_DB_POOL_SIZE` / `CODZO_DB_MAX_OVERFLOW` | `12` / `12` | the same, for a process started outside compose |
| `CODZO_API_PORT` | `8077` | (compose) host port for the frontend (legacy variable name) |
| `CODZO_SECRET_KEY` | empty | encrypts the email password or client secret saved on the admin's **Email settings** page (where invitation emails are set up; see [docs/deployment.md](docs/deployment.md#invite-only-assessments-and-invitation-emails)) and all onboarding answers and documents. Required for [Onboarding](docs/onboarding.md); never lose it |

## Production notes

* **Never publish go-judge** (port 5050): it runs whatever it is sent. The sandbox shares
  `codzo-net` with the other Compose services, so treat containers on that network as trusted.
  Keep the auth token enabled and use a dedicated VM for production — the sandbox needs a privileged container.
* **No swap on judge hosts**, otherwise memory-limit violations thrash instead of failing fast.
  `sandbox/entrypoint.sh` already keeps sandboxes out of swap on Docker Desktop.
* **Fair timing**: run real assessments on dedicated Linux hosts, with `-parallelism` ≤
  physical cores (optionally `-cpuset`), and keep the Java/Python multipliers. On this
  Windows laptop, run-to-run variance in isolation was ±30 %, but under heavy concurrent
  load (the full self-test plus desktop apps) measured CPU time inflated up to ~10×
  (Python rotate-image: 0.3–0.5 s alone, 3.4 s under load), because a VM's vCPUs share the host.
* **Scaling**: candidate submissions use the persistent platform queue and separate judge workers. Scale PostgreSQL-backed API and worker deployments after measuring the real language/test mix; keep each submission on one sandbox because compiled artifacts are instance-local. The legacy administrator-only compiler endpoint remains synchronous.

## Known limitations / next steps

* Problems are function-style; "design" problems (call sequences on a class such as LRU
  cache) need a second driver kind.
* Production capacity requires a target-hardware rehearsal; the local 400-session HTTP baseline does not certify synchronized compiler throughput.
* Custom inputs are validated against types, not against problem constraints.
* C `char` / map keys are single-byte; strings with embedded NUL are not representable in C.
