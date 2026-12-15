# List the recipes
default:
    @just --list

# Check that every required tool and ffmpeg feature is available
doctor:
    @uv run --locked python scripts/doctor.py
