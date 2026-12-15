#!/usr/bin/env bash
# SxS Relic Extractor launcher (Linux / macOS)
# Usage: ./run.sh [all|dump|extract|fast] [options...]
set -e
cd "$(dirname "$0")"

if [ $# -eq 0 ]; then
  set -- all
fi

if command -v python3 >/dev/null 2>&1; then
  exec python3 relic_tool.py "$@"
else
  exec python relic_tool.py "$@"
fi
