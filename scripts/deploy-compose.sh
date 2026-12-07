#!/bin/sh
set -eu

cd "$(dirname "$0")/.."

network=common-backend
database_container=common-postgres

if ! docker network inspect "$network" >/dev/null 2>&1; then
    docker network create "$network" >/dev/null
fi

if ! docker inspect "$database_container" >/dev/null 2>&1 ||
    [ "$(docker inspect --format '{{.State.Running}}' "$database_container")" != true ]; then
    echo "Required PostgreSQL container '$database_container' is missing or not running." >&2
    exit 1
fi

if ! docker network inspect --format '{{range .Containers}}{{println .Name}}{{end}}' "$network" |
    grep -Fxq "$database_container"; then
    docker network connect "$network" "$database_container"
fi

docker compose up --build -d "$@"
