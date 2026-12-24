#!/usr/bin/env bash
set -u
mkdir -p in
python3 make.py big40.pdf 40 && python3 make.py big60.pdf 60 && python3 make.py big80.pdf 80 && python3 make.py big120.pdf 120
LANG=C.UTF-8 LC_ALL=C.UTF-8 node bigtest.cjs "$(head -1 ref.txt | awk '{print $1}')" > out-log.txt 2>&1; tail -20 out-log.txt
