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

# Break the code this branch changed in small ways, and show each break no test catches
mutate base="origin/main":
    #!/usr/bin/env bash
    # mutmut skips functions with decorators, so keep logic out of the pmag commands.
    set -euo pipefail
    changed=$(git diff --name-only --diff-filter=d --merge-base {{base}} -- 'pocketmagpie/*.py' 'scripts/*.py')
    new=$(git ls-files --others --exclude-standard -- 'pocketmagpie/*.py' 'scripts/*.py')
    if [ -z "$changed$new" ]; then
        echo "No Python code changed, so there is nothing to break."
        exit
    fi
    rm -rf mutants
    printf '%s\n' $changed $new | sed -E 's#(/__init__)?\.py$#.*#; s#/#.#g' | xargs uv run --no-sync mutmut run
    uv run --no-sync mutmut results | sed -nE 's/: (survived|no tests|segfault|suspicious)$//p' | xargs -n1 uv run --no-sync mutmut show
