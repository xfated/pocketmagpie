# List the recipes
default:
    @just --list

# Install everything PocketMagpie needs. Safe to run again.
setup:
    HOMEBREW_NO_INSTALL_CLEANUP=1 brew bundle install --no-upgrade --file=Brewfile
    uv sync --locked
    uv run --no-sync pmag models fetch
    uv run --no-sync pre-commit install
    @just doctor

# Check this Mac, its tools and the ffmpeg features
doctor:
    @command -v uv >/dev/null || { echo "uv is missing. Fix: brew install uv" >&2; exit 1; }
    @uv run --no-project python -m scripts.doctor

# Run the tests and list the slowest
test:
    uv run --no-sync pytest -q --durations=5

# Break the functions this branch changed, and show each break its new tests don't catch
mutate base="origin/main" only=".":
    #!/usr/bin/env bash
    # For a big change, name the functions: just mutate origin/main 'state (locked|recorded)$'
    # mutmut skips functions with decorators, so keep logic out of the pmag commands.
    set -euo pipefail
    # With -W, the diff has the whole of every function that changed.
    changed() {
        git diff -W --merge-base {{base}} -- "$@" | awk '
            /^\+\+\+ / { file = substr($2, 3); sub(/(\/__init__)?\.py$/, "", file); gsub("/", ".", file) }
            match($0, /^[+ ] *def [A-Za-z_0-9]+/) {
                name = substr($0, RSTART, RLENGTH); sub(/.*def /, "", name); print file, name
            }' | sort -u
    }
    functions=$(changed 'pocketmagpie/*.py' 'scripts/*.py' | { grep -E '{{only}}' || true; } | awk '{ print $1 ".x*" $2 "__mutmut_*" }')
    tests=$(changed 'tests/*.py' | awk '$2 ~ /^test_/ { printf "%s%s", sep, $2; sep = " or " }')
    if [ -z "$functions" ] || [ -z "$tests" ]; then
        echo "No function or no test changed. (git add new files first.)"
        exit
    fi
    rm -rf mutants
    export VECLIB_MAXIMUM_THREADS=1 # More threads crash in mutmut's forked processes.
    export PYTEST_ADDOPTS="--session-timeout=300 -k '$tests'"
    xargs uv run --no-sync mutmut run <<< "$functions"
    uv run --no-sync mutmut results | sed -nE 's/: (survived|segfault|suspicious)$//p' | xargs -n1 -P8 uv run --no-sync mutmut show
    echo "Functions that no new test runs:"
    uv run --no-sync mutmut results | sed -nE 's/__mutmut_[0-9]+: no tests$//p' | sort -u
