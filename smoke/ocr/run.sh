#!/usr/bin/env bash
set -u
mkdir -p in && cp ../realworld/site/tests/fixtures/real-world/{iphone.heic,phone-large.jpg,portrait-rotated.jpg} in/
node make.cjs && node dense.cjs && python3 prep.py && LANG=C.UTF-8 LC_ALL=C.UTF-8 node ocrtest.cjs $(cat ref.txt | grep -o 'https://[^ ]*') > out-log.txt 2>&1; tail -20 out-log.txt
