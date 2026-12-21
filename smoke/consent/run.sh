#!/usr/bin/env bash
# Consent Mode v2 check against a deployed site (scripts/e2e/consent-mode.mjs).
set -u
T="$(cat target.txt)"
M="$(cat marker.txt 2>/dev/null || true)"
# Wait until the build under test is live (a string only that build has in its HTML).
if [ -n "$M" ]; then
  for i in $(seq 1 60); do curl -s "$T/tools/hijri-date-converter/?v=$i" | grep -q "$M" && break; sleep 15; done
fi
mkdir -p shots
SHOTS=shots node consent-mode.mjs "$T" > report.txt 2>&1
cat report.txt
fails=$(grep -c '^FAIL' report.txt)
echo "$( [ "$fails" = 0 ] && echo '::notice' || echo '::error') title=Consent Mode checks::$(sed ':a;N;$!ba;s/\n/%0A/g' report.txt)"
[ "$fails" = 0 ]
