#!/usr/bin/env bash
# Runs the fill-pdf checks against a deployed site and reports them as an annotation.
set -u
T="$(cat target.txt)"
# Production: wait until the new build is live (the fill font only exists in it).
for i in $(seq 1 60); do
  [ "$(curl -s -o /dev/null -w '%{http_code}' "$T/fonts/cairo-fill.ttf?v=$i")" = 200 ] && break
  sleep 15
done
{
  echo "== new build live: $(curl -s -o /dev/null -w '%{http_code}' "$T/fonts/cairo-fill.ttf")"
  echo "== downloads (desktop + 390px, files 09/10/07)"
  node drive.cjs "$T" out | grep '^{' | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{for(const l of s.trim().split("\n")){const r=JSON.parse(l);console.log(`${r.downloaded?"PASS":"FAIL"} | ${r.vp} ${r.name}: ${r.downloaded?"downloaded":"no download: "+r.error} | ${r.events}`)}})'
  echo "== behaviour"
  node ux.cjs "$T" shots | grep -E '^(PASS|FAIL)'
  echo "== preview vs PDF"
  node fill-pdf-wysiwyg.mjs "$T" | grep -E '^(PASS|FAIL|DIAG)'
  echo "== hint bar"
  SHOTS=shots node fill-pdf-hint.mjs "$T" | grep -E '^(PASS|FAIL)'
  echo "== font file"
  curl -sI "$T/fonts/cairo-fill.ttf" | grep -iE '^(HTTP|content-type|content-length|cache-control)'
} > report.txt 2>&1
cat report.txt
fails=$(grep -c '^FAIL' report.txt)
echo "$( [ "$fails" = 0 ] && echo '::notice' || echo '::error') title=Fill PDF preview checks::$(sed ':a;N;$!ba;s/\n/%0A/g' report.txt)"
[ "$fails" = 0 ]
