# List the recipes
default:
    @just --list

# Check that every required tool and ffmpeg feature is available
doctor:
    @command -v uv >/dev/null || { echo "uv is missing. Fix: brew install uv" >&2; exit 1; }
    @uv run --no-project python -m scripts.doctor
