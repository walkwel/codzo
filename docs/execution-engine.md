# Decision record: code execution engine

**Status:** accepted for the core (2026-10-15) · **Decision:** self-hosted
[go-judge](https://github.com/criyle/go-judge) v1.13.3 as the sandbox, with our own judge layer (this repo) on top.

## What we need

* C, C++, Java and Python, with current toolchains.
* LeetCode-style problems: the candidate writes a function; *we* own the I/O through driver code.
* Many test cases per problem, including large inputs (≈10⁵–10⁶ values, up to ~7 MB per test).
* Per-test verdicts (AC / WA / TLE / MLE / RE / CE) with CPU-time and memory limits, partial scores.
* Untrusted code from many concurrent candidates → strong isolation; must be free / open source and self-hostable (candidate code and hidden tests stay inside our network).
* Must run on the team's machines (Windows + Docker Desktop) and on current Linux servers.

## Options evaluated

| | **go-judge** (chosen) | **Judge0 CE** | **Piston** | **DMOJ judge** | Hosted APIs (JDoodle, Sphere Engine, Judge0 cloud) |
|---|---|---|---|---|---|
| Licence | MIT | GPL-3.0 | MIT | AGPL-3.0 | commercial / metered free tier |
| Latest release | v1.13.3, 13 Oct 2026 (active) | v1.13.1, Apr 2024 | no versioned releases (last commit Jul 2026) | v5.0.0, Jun 2026 (active) | n/a |
| Host cgroups | v1 **and** v2 | **v1 only**; v2 is an experimental PR opened 7 Oct 2026 | v2 only | ptrace based | n/a |
| Runs on WSL2 / Docker Desktop | yes (verified here) | fails where the VM is cgroup-v2-only (issue #603) | needs cgroup v2 | Linux only | n/a |
| Isolation | namespaces + cgroups + seccomp (default since 1.13.0), no network | isolate (cgroup v1); 3 critical sandbox-escape CVEs in 2024, fixed in 1.13.1 | isolate | ptrace syscall filter | provider's |
| Compile once, run N tests | **yes** (cached artifacts by file id) | no – each test is a separate submission that recompiles | no – compiles per execution | yes | no (per call) |
| Verdicts / output compare | no (raw status, time, memory) | yes (exact compare, status codes) | no | yes (checkers) | partial |
| Toolchains | whatever we install (GCC 14.2, OpenJDK 21, Python 3.13 here) | bundled, old: GCC 9.2, OpenJDK 13, Python 3.8 | installable packages | many | provider's |
| Function-style drivers | ours | ours | ours | not its model (stdin/stdout problems) | ours |
| Integration effort | medium: we write the judge layer | low for basic use | low | high (built around the DMOJ site) | low, but pay per run and data leaves our network |

Notes on the alternatives:

* **Judge0** is the best-known "LeetCode clone" engine and the easiest to start with. But its
  stable release requires cgroup v1, and systemd 258 has removed cgroup v1 entirely, so new
  Ubuntu/Debian/Fedora hosts and WSL2 can't run it without workarounds. Its bundled compilers
  date from 2020, and because batch submissions are independent, a 20-test C++ problem means
  20 compilations (≈1 s each). A cgroup-v2 deployment is in progress (PR #606) and worth
  re-checking in 2027.
* **Piston** suits "run this snippet" use cases (playgrounds, bots). Since 15 Feb 2026 its
  public API is no longer freely available. It has no output comparison, no artifact caching
  and no verdicts, so it gives no advantage over go-judge for judging.
* **DMOJ** is a complete, battle-tested judge, but it is designed to plug into the DMOJ site
  and its stdin/stdout problem model. Adapting it to function-signature problems and our own
  platform is more work than the judge layer we wrote.
* **Hosted APIs** have small free tiers (tens to hundreds of runs a day), cost money at
  assessment scale, and would send hidden tests and candidate code to a third party.
* **Building our own sandbox / "own compiler"**: not recommended. The compilers are the
  standard ones (GCC, javac, CPython), so "our own compiler" really means "our own sandbox".
  That is a security product: namespaces, cgroups, seccomp, fd/mount hygiene, symlink and
  `/proc` escapes. Judge0's 2024 CVEs (CVSS 10.0) show how easily it goes wrong.

## Why go-judge fits

1. It is the only option that **compiles once and runs each test in a fresh container**, which
   is what a judge with many large tests needs. A 13-test C++ submission costs one ~1 s compile
   plus 13 runs of a few ms each.
2. **It runs on both cgroup v1 and v2**, so it works on today's Linux servers and on the team's
   Windows laptops.
3. **We control the toolchain image** (Debian 13: GCC 14.2, OpenJDK 21.0.12, Python 3.13.5), so
   language upgrades are a Dockerfile change.
4. It has **precise per-run limits and accounting** (CPU and wall time, memory peak, pids,
   output size), **seccomp on by default** and **no network** in the sandbox.
5. **MIT licence**, small and active (three releases in October 2026), and already the sandbox
   for other online judges (for example SJTU's JOJ3).

What go-judge deliberately does *not* do is judging, and we would have had to build most of
that anyway: LeetCode-style drivers per language, the type system mapping JSON to native
structures, comparators (unordered, float, custom checkers), verdict mapping (including
Java/Python/C++ out-of-memory exceptions), and hidden-test confidentiality. Even with Judge0,
its exact-string compare can't judge "any order" or "any valid topological order" answers.

## Measured on this machine (Windows 11 + Docker Desktop, 12 vCPU, sandbox parallelism 4)

| | C | C++ | Java | Python |
|---|---|---|---|---|
| Compile (CPU) | ~0.1 s | ~0.5–1.0 s (1.5 s without the precompiled `<bits/stdc++.h>`) | ~1.0–1.8 s (≈0.5 s wall) | ~0.04 s (syntax check) |
| Max CPU per test, reference solutions on the largest inputs (otherwise idle machine) | 7–95 ms | 17–81 ms | 200–610 ms | 110–460 ms |
| Time limit used (default factors) | 1000 ms | 1000 ms | 2500 ms | 4200 ms |

* Self-test: 77 submissions (~900 sandboxed test runs) in ~80 s, every verdict as expected.
  That covers AC in all four languages for all 12 problems, WA, TLE (O(n²) in C/C++/Java/Python),
  MLE (C/C++ via cgroup, Java `OutOfMemoryError`), RE (segfault, NPE, uncaught C++ exception,
  Python exception), CE, and recursive solutions 2·10⁵ frames deep.
* Conformance: ~40 types round-trip through all four drivers.
* TLE is detected right at the limit; MLE in ~0.3 s after fixing Docker Desktop's swap (below).

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| Essentially a single maintainer (bus factor); part of the docs are Chinese | Only `codzo/sandbox.py` and the command builders in `codzo/judge.py` (~200 lines) know about go-judge. Swapping in another sandbox (Judge0 once cgroup v2 is stable, or `isolate` directly) is contained. Pin versions; run `selftest` before every upgrade. |
| Needs a privileged container | Dedicated VM/host for sandboxes, private network only, `-auth-token`, never publish port 5050. |
| Swap turns memory-limit violations into slow thrashing (Docker Desktop has 2 GB) | `sandbox/entrypoint.sh` sets swappiness 0 (v1) / `memory.swap.max=0` (v2); production hosts run without swap. |
| CPU-time noise on shared machines: ±30 % run to run here, and up to ~10× inflation on this desktop VM under heavy concurrent load (a VM's vCPUs share the host) | Dedicated Linux judge hosts (never a dev laptop for real assessments), `-parallelism` ≤ physical cores (optionally `-cpuset`), generous Java/Python factors, re-judge borderline TLEs. |
| Throughput at scale | Horizontal: queue + stateless judge workers + N sandbox hosts (sticky per submission because cached artifacts are per instance). |

## When to revisit

* Judge0 ships a stable cgroup-v2 release and we need its built-in queue and storage more than
  compile-once.
* We need interactive problems: go-judge already supports these via `pipeMapping`; the judge
  layer would need a new problem kind.
* Judge volume exceeds a few sandbox hosts: consider go-judge's gRPC/stream API and a
  dedicated scheduler.
