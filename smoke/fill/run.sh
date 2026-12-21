#!/usr/bin/env bash
# Runs the fill-pdf checks against a deployed site and reports them as an annotation.
set -u
T="$(cat target.txt)"
# Wait until the build under test is live (this PR's hint layer is in its HTML).
for i in $(seq 1 60); do
  curl -s "$T/tools/compress-pdf-to-size/?v=$i" | grep -q 'lang.BLZmFpfk.js' && break
  sleep 15
done
{
  js=$(curl -s "$T/tools/tafqeet/" | grep -oE '/_astro/[^"]*TafqeetTool[^"]*\.js' | head -1)
  n=$(curl -s "$T$js" | grep -o 'tafqeet_currency' | wc -l)
  # Only GA4 event payloads matter here: the script also has currency: in the engine result and saved settings.
  c=$(curl -s "$T$js" | grep -oE 'processing_side:"client",(method:"[a-z]+",)?currency:' | wc -l)
  echo "$( [ "$n" -gt 0 ] && [ "$c" = 0 ] && echo PASS || echo FAIL ) | build under test is live: tafqeet events send tafqeet_currency ($n in the script), events with a plain currency: $c"
  echo "== downloads (desktop + 390px, files 09/10/07)"
  node drive.cjs "$T" out | grep '^{' | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{for(const l of s.trim().split("\n")){const r=JSON.parse(l);console.log(`${r.downloaded?"PASS":"FAIL"} | ${r.vp} ${r.name}: ${r.downloaded?"downloaded":"no download: "+r.error} | ${r.events}`)}})'
  echo "== behaviour"
  node ux.cjs "$T" shots | grep -E '^(PASS|FAIL)'
  echo "== preview vs PDF"
  node fill-pdf-wysiwyg.mjs "$T" | grep -E '^(PASS|FAIL|DIAG)'
  echo "== hint bar"
  SHOTS=shots node fill-pdf-hint.mjs "$T" | grep -E '^(PASS|FAIL)'
  echo "== signature"
  SHOTS=shots node fill-pdf-signature.mjs "$T" | grep -E '^(PASS|FAIL)'
  echo "== date converter (same script as scripts/e2e/hijri-converter.mjs on main)"
  SHOTS=shots node hijri-converter.mjs "$T" | grep -E '^(PASS|FAIL)'
  echo "== tafqeet (scripts/e2e/tafqeet.mjs)"
  SHOTS=shots node tafqeet.mjs "$T" | grep -E '^(PASS|FAIL)'
  echo "== vouchers (scripts/e2e/vouchers.mjs)"
  mkdir -p shots/vouchers
  VOUCHER_FIXTURES=fixtures/vouchers SHOTS=shots/vouchers node vouchers.mjs "$T" | grep -E '^(PASS|FAIL)'
  echo "== id card on the home page"
  hc=$(curl -s "$T/" | grep -o '/tools/id-card-a4/' | wc -l)
  echo "$( [ "$hc" -gt 0 ] && echo PASS || echo FAIL ) | home page links to /tools/id-card-a4/ ($hc link(s))"
  echo "== id card (scripts/e2e/id-card-a4.mjs)"
  mkdir -p shots/idcard
  LANG=C.UTF-8 LC_ALL=C.UTF-8 IDCARD_FIXTURES=fixtures/idcard SHOTS=shots/idcard node id-card-a4.mjs "$T" | grep -E '^(PASS|FAIL)'
  echo "== compress to a size (scripts/e2e/compress-to-size.mjs)"
  mkdir -p shots/compress
  LANG=C.UTF-8 LC_ALL=C.UTF-8 SHOTS=shots/compress node compress-to-size.mjs "$T" | grep -E '^(PASS|FAIL|\||    pass:)'
  echo "== file previews (scripts/e2e/pdf-preview.mjs)"
  mkdir -p shots/preview
  SHOTS=shots/preview node pw/pdf-preview.mjs "$T" | grep -E '^(PASS|FAIL)'
  echo "== sitemap"
  curl -s "$T/sitemap-index.xml" > shots/sitemap-index.xml
  for u in $(grep -oE '<loc>[^<]+</loc>' shots/sitemap-index.xml | sed -E 's#</?loc>##g'); do curl -s "$T/$(basename "$u")" > "shots/$(basename "$u")"; done
  n=$(grep -oE '<loc>[^<]+</loc>' shots/sitemap-0.xml | wc -l)
  h=$(grep -c 'hijri-date-converter' shots/sitemap-0.xml)
  q=$(grep -c '/tools/tafqeet/' shots/sitemap-0.xml)
  vv=$(grep -oE '/tools/(receipt-voucher|payment-voucher|cash-receipt)/' shots/sitemap-0.xml | wc -l)
  ic=$(grep -oE '/tools/id-card-a4/' shots/sitemap-0.xml | wc -l)
  echo "$( [ "$h" -gt 0 ] && [ "$q" -gt 0 ] && [ "$vv" = 3 ] && [ "$ic" = 1 ] && echo PASS || echo FAIL ) | live sitemap: $n URLs, date converter $h, tafqeet $q, voucher pages $vv, id card $ic"
  echo "== icons as served"
  python3 icons_served.py "$T"
  echo "== unreachable API"
  node unreachable.mjs "$T" | grep -E '^(PASS|FAIL)'
  echo "== font file"
  curl -sI "$T/fonts/cairo-fill.ttf" | grep -iE '^(HTTP|content-type|content-length|cache-control)'
} > report.txt 2>&1
cat report.txt
fails=$(grep -c '^FAIL' report.txt)
echo "$( [ "$fails" = 0 ] && echo '::notice' || echo '::error') title=Fill PDF preview checks::$(sed ':a;N;$!ba;s/\n/%0A/g' report.txt)"
[ "$fails" = 0 ]
