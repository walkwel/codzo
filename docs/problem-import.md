# Authoring problems and importing test cases

The admin problem bank accepts one JSON object per import. Start with
[`problem-import-example.json`](problem-import-example.json), edit it, and use
**Preview** before saving. Imports use the existing compiler's function signatures,
drivers, comparators and judge. They do not execute scripts or write problem files.
The platform stores imported definitions in its database alongside the installed
sample bank.

An import creates an immutable problem ID. To correct or improve a question, open it
in the **problem studio** (below), or create a new ID such as `sum-positive-values-v2`.
Existing published assessment snapshots retain their original tests and scoring
configuration. Never change expected answers during a live round.

## Problem studio: viewing and editing any problem

Every problem in **Problem library** (installed or imported) opens in the problem
studio:

- **Candidate view** shows the problem exactly as candidates see it (statement,
  examples, starter code in the same editor) and runs code against it: **Run code**
  checks the examples, **Run all tests** adds the hidden tests, with every test's
  input, expected output and actual output shown to the administrator. Runs use the
  unsaved changes, so a reference solution can confirm edited expected outputs before
  saving. Nothing a run does is recorded.
- **Edit** changes the statement and details, the function signature, the languages,
  per-language starter templates, examples, hidden tests, the comparison and limits.
  The judge's *driver* (the generated program that reads each test, calls the
  candidate's function and writes its result) is generated from the signature for
  every language; the studio shows it read-only and regenerates it as the signature
  changes. Renaming a parameter renames it in every test input. Problems checked by
  an installed custom checker keep their signature and checker.
- Test data is edited as JSON text and sent as typed, so 64-bit integers and long
  decimals are never rounded by the browser. Hidden tests larger than 64 KB are not
  loaded into the browser: the studio previews them and keeps them exactly as they
  are (installed tests remain references to their files) unless they are replaced.
- Every save is validated like an import (and, after a signature change, every
  installed test is re-checked against the new signature). Saves use revisions, so
  two administrators cannot overwrite each other's edits.
- Edits are stored beside the original, which is never modified: **Restore original**
  discards them. Draft and future assessments use the edited version when they are
  published; published assessments keep judging the snapshot they were published
  with. Edits and restores are recorded in the audit log.

## JSON contract

| Field | Meaning |
| --- | --- |
| `schema_version` | Integer `1`. |
| `id` | Unique lowercase letters, digits and hyphens; 1–80 characters. Starts with a letter or digit. |
| `title` | Candidate-facing title, at most 160 characters. |
| `statement` | Problem description and constraints, at most 100,000 characters. |
| `difficulty` | `Easy`, `Medium` or `Hard`; defaults to `Medium`. |
| `category`, `tags` | Category text and up to 20 distinct short tags. |
| `function` | `name`, `params: [{"name":"nums","type":"int[]"}]`, `returns`; optional `output_param` for a `void` function. |
| `structs` | Optional named structures, with arrays of `{"name":"x","type":"int"}` fields. Recursive structures are rejected. |
| `comparator` | `exact`, `unordered`, `unordered_deep`, or `{"type":"float","tolerance":0.000001}`. |
| `limits` | `time_ms` from 100 to 10,000 and `memory_mb` from 32 to 1,024; optional `per_language` overrides. Defaults are 1,000 ms and 256 MB. The core applies its normal language time factors when no override is set. |
| `languages` | Nonempty array selected from `c`, `cpp`, `java`, `python`; defaults to all four. Unsupported signature/language combinations are excluded and reported in preview. |
| `examples` | 1–20 visible test cases. |
| `hidden_tests` | 1–500 private test cases used for submissions. |
| `starter_code` | Optional `{"python": "...", "java": "..."}`: starter templates shown instead of the generated ones, for languages the problem offers. Each must keep the function's name; the judge's driver is always generated from `function`. |

Each test case has `input`, `output`, and optionally `name` and `explanation`.
`input` is an object keyed by every function parameter's exact name. `output` is
the expected returned value; for `void`, it is the expected mutated
`output_param`. It must be present even when the value is `false`, `0` or `[]`.
The existing type system validates all inputs and expected outputs.

Supported types are `int`, `long`, `double`, `bool`, `char`, `string`, arrays such
as `int[]` and `int[][]`, `list<T>`, `map<K,V>`, `ListNode`, `TreeNode`, and named
structures. `ListNode` uses an integer array, and `TreeNode` uses a level-order
array with `null` for absent children; an empty tree is `[]`. `null` is not a
general nullable scalar. Expected `TreeNode` outputs must omit trailing `null`
entries, as the drivers do. Tree entries without a reachable parent are rejected.
Integer map keys must use canonical decimal strings such as `"0"`, `"1"` and
`"-2"`; leading zeroes, plus signs and whitespace are rejected. Character map keys
must be ASCII, and doubles must fit the finite double range.
Function, parameter, field and structure names must be
valid identifiers across the supported languages and cannot use reserved names.
`int` and `long` values must fit signed 32-bit and 64-bit ranges. Booleans are
distinct from integers.

`unordered` ignores only the order of the top-level result array.
`unordered_deep` ignores the order of every nested result array: use it only
when that matches the problem's semantics. Float tolerance is a positive number
no greater than 1 and applies absolute/relative numeric comparison. The default
float tolerance is `0.000001`.

Imports are limited to 8 MiB, each test case to 1 MiB, JSON depth to 48 and total
JSON values to 250,000. Structure and signature complexity are bounded. Unknown
fields, duplicate JSON keys, duplicate test names, nonfinite numbers and invalid
types are rejected with a field-specific error. Executable checkers, reference
solutions, generators, file paths, YAML and ZIP archives are not import formats.
Installed sample problems can continue to use the trusted filesystem core.

## Preparing test cases with an AI assistant

Use an AI assistant to draft the JSON, then review it locally. This workflow does
not require an OpenAI API key or send candidate data to an external service. A
suggested prompt follows; replace the bracketed values before using it:

```text
Produce exactly one valid UTF-8 JSON object with no Markdown code fences.
It is a coding assessment problem for college placements.

Problem: [describe the question unambiguously]
Difficulty: [Easy, Medium or Hard]
Unique versioned ID: [lowercase-hyphenated-id-v1]
Function name: [identifier]
Parameters: [each name and compiler type]
Return type: [compiler type; for void also name output_param]
Constraints: [bounds, ordering assumptions, duplicate/empty input rules]

Use this schema:
{
  "schema_version": 1,
  "id": "[unique-id-v1]",
  "title": "[title]",
  "statement": "[description, constraints, edge-case rules]",
  "difficulty": "Easy",
  "category": "Arrays",
  "tags": ["arrays"],
  "function": {
    "name": "[functionName]",
    "params": [{"name": "nums", "type": "int[]"}],
    "returns": "int"
  },
  "comparator": {"type": "exact"},
  "limits": {"time_ms": 1000, "memory_mb": 256},
  "languages": ["c", "cpp", "java", "python"],
  "examples": [{"input": {"nums": [1, 2]}, "output": 3,
                "explanation": "[brief explanation]"}],
  "hidden_tests": [{"name": "[unique-case-name]",
                    "input": {"nums": []}, "output": 0}]
}

Replace the example function, inputs and outputs to match my problem.
Include 2–3 visible examples and at least 10 varied hidden cases: minimum
sizes, empty input when valid, single elements, duplicates, negative/zero
values when valid, sorted/reverse order where relevant, typical cases and
constraint boundaries. Compute each answer independently and explain any
non-obvious expected answer in its optional explanation field. Use real JSON
booleans and null; never strings such as "true" or "null". Parameter names
must match exactly. Every output must match the return type. Never add code,
file paths, scripts or a custom checker. Avoid integer overflow. If the
specification is ambiguous, ask for clarification before producing JSON.
```

Preview validates the data contract, not mathematical correctness. Verify every
expected answer with an independent trusted solution and review whether tests
actually discriminate common wrong solutions. Include enough varied hidden
cases to support the intended marking, and use an isolated rehearsal assessment
to run representative accepted and incorrect submissions before the hiring round.

## Snapshot integration

`codzo.platform_import.parse_problem_pack` returns canonical JSON and a judge-ready
in-memory `Problem`; `problem_from_pack` restores an imported database definition.
`preview_problem_pack` provides metadata, starters, counts and review warnings.
`snapshot_problem` freezes an existing problem's visible and private test data.
Store a snapshot once per assessment question, as installed stress tests can be
much larger than the public import budget. Restore only server-created snapshots
with `problem_from_snapshot`.

Custom comparators cannot enter through public JSON. A trusted installed custom
checker can be snapshotted by recording its SHA-256 and passing the corresponding
installed problem as `source_problem` on restoration. A changed or unavailable
checker blocks restoration rather than silently altering an assessment's grading.
Snapshots include private expected answers and must remain accessible only to
the server and authorized admins; candidate responses must expose examples only.
