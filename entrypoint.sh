#!/bin/sh
# Foreground container start: first-run config, widget dependencies, then the server.
set -eu

CONFIG_DIR="${FOREGROUND_CONFIG_DIR:-/app/config}"
WIDGETS_DIR="${FOREGROUND_WIDGETS_DIR:-/app/widgets}"
EXAMPLE_DIR="${FOREGROUND_EXAMPLE_DIR:-/app/config.example}"
PORT="${FOREGROUND_PORT:-8080}"

# 1. First run: give the user a working config to edit.
mkdir -p "$CONFIG_DIR"
if [ ! -f "$CONFIG_DIR/foreground.yaml" ]; then
    echo "foreground: no config found, copying the example into $CONFIG_DIR"
    cp "$EXAMPLE_DIR/foreground.yaml" "$CONFIG_DIR/foreground.yaml"
    [ -f "$CONFIG_DIR/custom.css" ] || cp "$EXAMPLE_DIR/custom.css" "$CONFIG_DIR/custom.css"
fi

# 2. Install Python packages that user widgets ask for. A failure is logged, not fatal.
if [ -d "$WIDGETS_DIR" ]; then
    for requirements in "$WIDGETS_DIR"/*/requirements.txt; do
        [ -f "$requirements" ] || continue
        echo "foreground: installing $requirements"
        pip install --no-cache-dir -r "$requirements" || echo "foreground: WARNING could not install $requirements"
    done
fi

# 3. Start the server. Exactly one worker: focus state and the event bus live in memory.
exec gunicorn --worker-class gthread --workers 1 --threads 32 --bind "0.0.0.0:$PORT" "foreground:create_app()"
