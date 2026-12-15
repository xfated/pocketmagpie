# List the recipes
default:
    @just --list

# Check that every required tool and ffmpeg feature is available
doctor:
    @command -v uv >/dev/null || { echo "uv is missing. Fix: brew install uv" >&2; exit 1; }
    @uv run --no-project python -m scripts.doctor

# Run the tests and list the slowest
test:
    uv run --no-sync pytest -q --durations=5

# Break the code this branch changed in small ways, and show each break no test catches
mutate base="origin/main":
    #!/usr/bin/env bash
    set -euo pipefail
    rm -rf mutants
    git diff --name-only --diff-filter=d {{base}} -- 'pocketmagpie/*.py' 'scripts/*.py' |
        sed 's/\.py$/.*/; s#/#.#g' | xargs uv run --no-sync mutmut run
    uv run --no-sync mutmut results | sed -nE 's/^ +(.*): (survived|no tests)$/\1/p' |
        xargs -n1 uv run --no-sync mutmut show
