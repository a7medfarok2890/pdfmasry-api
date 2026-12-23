#!/usr/bin/env bash
set -u
BASE=$(awk '{print $1}' ref.txt)
python3 fetch.py && node shot.cjs && ls -la in && \
CASES="$(cat cases.json)" LANG=C.UTF-8 LC_ALL=C.UTF-8 node imgtest.mjs "$BASE" in out > out-log.txt 2>&1; tail -5 out-log.txt
python3 analyze.py
