#!/bin/sh
# Keep sandboxed programs out of swap so a memory-limit violation is an immediate OOM kill
# (Memory Limit Exceeded) instead of seconds of swap thrashing. Dev VMs such as Docker
# Desktop's ship with swap enabled; production judge hosts should simply run without swap.
#
#  cgroup v1: go-judge creates its cgroups under <memory root>/gojudge, outside this
#             container's cgroup, and new memory cgroups inherit memory.swappiness from
#             their parent - so (re)create that parent with swappiness 0 before starting.
#  cgroup v2: memory.swap.max on our own (namespaced root) cgroup caps every descendant.
V1=/sys/fs/cgroup/memory
if [ -d "$V1" ]; then
    if [ -d "$V1/gojudge" ]; then
        # drop empty cgroups left behind by a previous run, deepest first
        find "$V1/gojudge" -mindepth 1 -depth -type d -exec rmdir {} \; 2>/dev/null
    fi
    if ! { mkdir -p "$V1/gojudge" && echo 0 > "$V1/gojudge/memory.swappiness"; } 2>/dev/null; then
        echo "codzo: warning: could not disable swap for sandboxed programs (cgroup v1)" >&2
    fi
elif [ -f /sys/fs/cgroup/cgroup.controllers ]; then
    if ! echo 0 > /sys/fs/cgroup/memory.swap.max 2>/dev/null; then
        echo "codzo: note: memory.swap.max not set (no swap controller or no swap)" >&2
    fi
fi
exec /opt/go-judge "$@"
