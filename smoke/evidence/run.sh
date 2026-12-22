#!/usr/bin/env bash
set -u
node evidence.mjs "$(cat target.txt)" || true
