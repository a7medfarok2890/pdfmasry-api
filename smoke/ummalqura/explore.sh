#!/usr/bin/env bash
set -u
mkdir -p out
npm init -y >/dev/null 2>&1; npm install -s playwright@1.49.1 >/dev/null 2>&1; npx playwright install --with-deps chromium >/dev/null 2>&1
node explore.cjs
echo "== api-like strings in the site's scripts"
for js in $(curl -sSL -m 40 https://ummulqura.org.sa/ | grep -oE '(main|chunk)-[A-Z0-9]+\.js' | sort -u); do
  curl -sSL -m 40 "https://ummulqura.org.sa/$js" | grep -oE '"(https?:)?/[^"]*(api|Api|API|convert|Convert|calendar|Calendar|hijri|Hijri)[^"]*"' | sort -u | sed "s#^#$js: #"
done | head -80
