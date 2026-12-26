# List the recipes
default:
    @just --list

# Install everything PocketMagpie needs. Safe to run again.
setup:
    HOMEBREW_NO_INSTALL_CLEANUP=1 brew bundle install --no-upgrade --file=Brewfile
    uv sync --locked
    uv run --no-sync pmag models fetch
    uv run --no-sync pre-commit install
    uv run --no-sync pmag fetch-fonts
    @just doctor

# Check this Mac, its tools and the ffmpeg features
doctor:
    @command -v uv >/dev/null || { echo "uv is missing. Fix: brew install uv" >&2; exit 1; }
    @uv run --no-project python -m scripts.doctor

# Run the tests and list the slowest
test:
    uv run --no-sync pytest -q -n auto --durations=5

# Break the functions this branch changed, and show each break its new tests don't catch
mutate base="origin/main" only=".":
    #!/usr/bin/env bash
    # mutmut skips functions with decorators, so keep logic out of the pmag commands.
    set -euo pipefail
    picked=$(uv run --no-sync python scripts/changed.py {{base}})
    functions=$(sed -n 1p <<< "$picked" | tr ' ' '\n' | { grep -E '{{only}}' || true; })
    export PMAG_ONLY_TESTS=$(sed -n 2p <<< "$picked")
    if [ -z "$functions" ] || [ -z "$PMAG_ONLY_TESTS" ]; then
        echo "No function or no test changed."
        exit
    fi
    rm -rf mutants
    export VECLIB_MAXIMUM_THREADS=1 # More threads crash in mutmut's forked processes.
    export PYTEST_ADDOPTS="--session-timeout=300"
    xargs uv run --no-sync mutmut run <<< "$functions"
    uv run --no-sync mutmut results | sed -nE 's/: (survived|segfault|suspicious)$//p' | xargs -n1 -P8 uv run --no-sync mutmut show
    echo "Functions that no new test runs:"
    uv run --no-sync mutmut results | sed -nE 's/__mutmut_[0-9]+: no tests$//p' | sort -u

# Measure the work and memory of the effects this branch changed, or of the ones named
effect-speed *names:
    uv run --no-sync python -m scripts.effect_speed {{names}}

# Remake the README's screenshots and demo reel from free Pexels clips
screenshots:
    uv run --no-sync python -m scripts.screenshots

# Run the editor session on two fixed scenarios and print the tokens used. Costs money.
measure-tokens cap *args:
    uv run --no-sync python -m scripts.measure_tokens {{cap}} {{args}}
