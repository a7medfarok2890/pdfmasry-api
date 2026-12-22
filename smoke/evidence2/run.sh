#!/usr/bin/env bash
set -u
node run.mjs "$(cat target.txt)" || true
python3 analyze.py || true
