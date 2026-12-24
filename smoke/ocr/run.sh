#!/usr/bin/env bash
set -u
node make.cjs && python3 prep.py && LANG=C.UTF-8 LC_ALL=C.UTF-8 node ocrtest.cjs $(cat ref.txt | grep -o 'https://[^ ]*') > out-log.txt 2>&1; tail -20 out-log.txt
