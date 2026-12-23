#!/usr/bin/env bash
set -u
BASE=$(head -1 ref.txt | awk '{print $1}')
{ [ -f in/iphone.heic ] && [ -f in/batch19.jpg ] && echo 'fixtures from cache' || python3 fetch.py; } && node shot.cjs && ls -la in && \
CASES="$(cat cases.json)" LANG=C.UTF-8 LC_ALL=C.UTF-8 node imgtest.mjs "$BASE" in out > out-log.txt 2>&1; grep -E '^(case|FAIL)' out-log.txt; tail -15 out-log.txt
python3 analyze.py
