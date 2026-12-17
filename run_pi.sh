#!/bin/sh
cd "$(dirname "$0")" || exit 1
exec .venv/bin/python app.py --control-only "$@" >> .app.log 2>&1
