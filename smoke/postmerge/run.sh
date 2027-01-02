#!/usr/bin/env bash
# Production checks after each merge. Step name in step.txt. Prints PASS/FAIL lines.
set -u
# The step is the first line; an optional "wait" line follows (read here, then dropped from the working copy).
WAITLINE="$(sed -n 2p step.txt | grep '^wait ' || true)"
STEP="$(head -1 step.txt | awk '{print $1}')"
API=https://pdfmasry-api-production.up.railway.app
SITE=https://pdfmasry.com
mkdir -p out
pass() { echo "PASS | $*"; }
fail() { echo "FAIL | $*"; }
check() { if eval "$1"; then pass "$2"; else fail "$2"; fi; }
post() { # tool file [password]
  # Marked as a test: the API answers with its free engine and spends no Document AI page.
  local args=(-s -o out/resp.json -w '%{http_code}' -H 'X-Pdfmasry-Test: 1' -F "file=@$2")
  [ $# -ge 3 ] && args+=(-F "password=$3")
  curl "${args[@]}" "$API/api/$1"
}
download() { curl -s -o "$1" "$API$(python3 -c 'import json;print(json.load(open("out/resp.json"))["download_url"])')"; }
mkpdfs() {
  python3 -c "import fitz;d=fitz.open();d.new_page().insert_text((72,72),'production unlock check');d.save('out/plain.pdf')"
  qpdf --encrypt Masry-2026 Masry-2026 256 -- out/plain.pdf out/locked.pdf
  qpdf --encrypt "" owner-secret 256 --print=none --modify=none --extract=n -- out/plain.pdf out/owneronly.pdf
}
waitfor() { # url text: wait up to 15 minutes for the new build to be live
  for i in $(seq 1 60); do curl -s "$1?v=$i" | grep -q "$2" && { echo "INFO | live after ~$((i*15))s: $1"; return 0; }; sleep 15; done
  echo "FAIL | build not live after 15 min: $1"; return 1
}
{
echo "== step $STEP ($(date -u +%FT%TZ))"
# Optional second line in step.txt: "wait <url> <text>" — wait for the new build to be live first.
if [ -n "$WAITLINE" ]; then
  if ! waitfor "$(echo "$WAITLINE" | awk '{print $2}')" "$(echo "$WAITLINE" | cut -d' ' -f3-)"; then
    echo "INFO | page now: $(curl -s "$(echo "$WAITLINE" | awk '{print $2}')" | grep -o '<title>[^<]*' | head -1) / desc: $(curl -s "$(echo "$WAITLINE" | awk '{print $2}')" | grep -o 'name="description" content="[^"]*' | head -1)"
    STEP=skip
  fi
fi
case "$STEP" in
site32) waitfor "$SITE/tools/unlock/" 'سيب الخانة فاضية' ;;
site36) waitfor "$SITE/tools/unlock/" 'err_wrong_password' ;;
site41) waitfor "$SITE/tools/compress-image/" 'ci-file' ;;
site42) waitfor "$SITE/tools/id-card-a4/" 'inapp-banner' ;;
site43) waitfor "$SITE/tools/id-card-a4/" 'inapp-gate' ;;
site44) waitfor "$SITE/tools/ocr/" '.heif' ;;
site45) waitfor "$SITE/tools/compress/" '"maxFileMB":100' ;;
site46) waitfor "$SITE/tools/image-to-pdf/" '.heif' ;;
site47) for i in $(seq 1 60); do hit=0
    for j in $(curl -s "$SITE/tools/ocr/?v=$i" | grep -o '/_astro/[^"]*\.js' | sort -u); do
      body=$(curl -s "$SITE$j"); echo "$body" | grep -q 'ما لقيناش نص واضح' && hit=1
      for d in $(echo "$body" | grep -o '[A-Za-z0-9_.-]*\.js' | sort -u); do curl -s "$SITE/_astro/$d" | grep -q 'ما لقيناش نص واضح' && hit=1; done
    done
    [ $hit = 1 ] && { echo "INFO | new OCR code live after ~$((i*15))s"; break; }; sleep 15
  done; [ $hit = 1 ] || echo "FAIL | build not live after 15 min" ;;
site37) for i in $(seq 1 60); do
    js=$(curl -s "$SITE/tools/pdf-to-excel/?v=$i" | grep -o '/_astro/[^"]*\.js' | sort -u)
    deps=$(for j in $js; do curl -s "$SITE$j" | grep -o '[A-Za-z0-9_.-]*tool-analytics[A-Za-z0-9_.-]*\.js'; done | sort -u)
    hit=0; for j in $deps; do curl -s "$SITE/_astro/$j" | grep -q textlayer && hit=1; done
    [ $hit = 1 ] && { echo "INFO | new build live after ~$((i*15))s"; break; }; sleep 15
  done; [ $hit = 1 ] || echo "FAIL | build not live after 15 min" ;;
api26) for i in $(seq 1 60); do curl -s "$API/health" | grep -q '"analytics":"postgres"' && { echo "INFO | new API live after ~$((i*15))s"; break; }; sleep 15; done ;;
site38) for i in $(seq 1 60); do
    js=$(curl -s "$SITE/?v=$i" | grep -o '/_astro/[^"]*\.js' | sort -u); hit=0
    for j in $js; do curl -s "$SITE$j" | grep -q 'api/hit' && hit=1; deps=$(curl -s "$SITE$j" | grep -o '[A-Za-z0-9_.-]*private-hit[A-Za-z0-9_.-]*\.js'); for d in $deps; do curl -s "$SITE/_astro/$d" | grep -q 'api/hit' && hit=1; done; done
    [ $hit = 1 ] && { echo "INFO | new site live after ~$((i*15))s"; break; }; sleep 15
  done; [ $hit = 1 ] || echo "FAIL | site build not live after 15 min" ;;
site39) for i in $(seq 1 60); do curl -s "$SITE/e9a298cf-d785-4180-a9c5-84037f180da6?v=$i" | grep -q '__pdfmasryNotFound' && { echo "INFO | new site live after ~$((i*15))s"; break; }; sleep 15; done ;;
site40) for i in $(seq 1 60); do [ "$(curl -s -o /dev/null -w '%{http_code}' "$SITE/tools/?v=$i")" = 200 ] && { echo "INFO | /tools/ live after ~$((i*15))s"; break; }; sleep 15; done ;;
site33) waitfor "$SITE/tools/pdf-info/" 'Producer' ;;
site34) waitfor "$SITE/tools/pdf-to-excel/" 'طلعت ٥ صح' ;;
preview36) SITE=https://deploy-preview-36--pdfmasry-staging.netlify.app ;;
preview37) SITE=https://deploy-preview-37--pdfmasry-staging.netlify.app ;;
preview38) SITE=https://deploy-preview-38--pdfmasry-staging.netlify.app ;;
preview40) SITE=https://deploy-preview-40--pdfmasry-staging.netlify.app ;;
revert32) for i in $(seq 1 60); do curl -s "$SITE/tools/unlock/?r=$i" | grep -q 'سيب الخانة فاضية' || { echo "INFO | old unlock page live after ~$((i*15))s"; break; }; sleep 15; done ;;
esac
echo "health: $(curl -s $API/health)"
case "$STEP" in
api21)
  mkpdfs
  c=$(post unlock out/locked.pdf Masry-2026); [ "$c" = 200 ] && download out/u1.pdf
  check '[ "$c" = 200 ] && ! qpdf --is-encrypted out/u1.pdf' "right password -> 200 and the file is decrypted ($c)"
  c=$(post unlock out/locked.pdf wrong-pass); d=$(cat out/resp.json)
  check '[ "$c" = 403 ] && grep -q wrong_password out/resp.json' "wrong password -> 403 wrong_password ($c: ${d:0:120})"
  c=$(post unlock out/locked.pdf ""); check '[ "$c" = 403 ] && grep -q password_required out/resp.json' "no password for a locked file -> 403 password_required ($c)"
  c=$(post unlock out/owneronly.pdf ""); [ "$c" = 200 ] && download out/u2.pdf
  check '[ "$c" = 200 ] && ! qpdf --is-encrypted out/u2.pdf' "edit limits only, empty password -> 200 decrypted ($c)"
  c=$(post unlock out/owneronly.pdf typed-something); [ "$c" = 200 ] && download out/u3.pdf
  check '[ "$c" = 200 ] && ! qpdf --is-encrypted out/u3.pdf' "edit limits only, a typed password -> 200 decrypted ($c)"
  c=$(post unlock out/plain.pdf ""); check '[ "$c" = 400 ] && grep -q not_encrypted out/resp.json' "not protected -> 400 not_encrypted ($c)"
  c=$(post protect out/plain.pdf Masry-2026); check '[ "$c" = 200 ]' "protect still works ($c)"
  ;;
site32)
  mkpdfs
  n=$(curl -s "$SITE/tools/unlock/" | grep -c 'سيب الخانة فاضية'); check '[ "$n" -gt 0 ]' "live unlock page has the new help text ($n)"
  node site.mjs unlock | grep -E '^(PASS|FAIL)'
  ;;
api22)
  for f in wide-fit wide; do
    c=$(post excel-to-pdf files/$f.xlsx); [ "$c" = 200 ] && download out/$f.pdf
    sz=$(pdfinfo out/$f.pdf 2>/dev/null | grep 'Page size'); pg=$(pdfinfo out/$f.pdf 2>/dev/null | awk '/^Pages/{print $2}')
    echo "INFO | $f.xlsx -> $c | pages $pg | $sz"
    check 'echo "$sz" | grep -q "(A4)"' "$f.xlsx comes out on A4"
  done
  check '[ "$(pdfinfo out/wide-fit.pdf | awk "/^Pages/{print \$2}")" = 1 ]' "Fit to 1 page wide is still one page"
  c=$(post word-to-pdf files/report-arial.docx); check '[ "$c" = 200 ]' "Word to PDF still works ($c)"
  ;;
api23)
  check 'curl -sf $API/health | grep -q ok' "/health answers ok"
  for f in arial simplified traditional cairo; do
    c=$(post word-to-pdf files/report-$f.docx); [ "$c" = 200 ] && download out/w-$f.pdf
    fonts=$(pdffonts out/w-$f.pdf 2>/dev/null | tail -n +3 | awk '{print $1"("$2")"}' | sed 's/^[A-Z]*+//' | sort -u | tr '\n' ' ')
    echo "INFO | report-$f.docx -> $c | $fonts"
    case $f in arial) want=NotoSansArabic;; simplified) want=NotoNaskhArabic;; traditional) want=Amiri;; cairo) want=Cairo;; esac
    check 'echo "$fonts" | grep -q "$want" && ! echo "$fonts" | grep -q DejaVu && ! echo "$fonts" | grep -q "(Type)"' "Word ($f) to PDF: Arabic in $want, no DejaVu, no Type 3"
    pdftoppm -r 60 -png -singlefile out/w-$f.pdf out/w-$f
  done
  for f in report-arial report-noto-naskh; do
    c=$(post pdf-to-word files/$f.pdf); [ "$c" = 200 ] && download out/$f.docx
    info=$(python3 - out/$f.docx <<'PY'
import sys, docx, collections
d = docx.Document(sys.argv[1]); text = '\n'.join(p.text for p in d.paragraphs)
import zipfile, re
xml = zipfile.ZipFile(sys.argv[1]).read('word/document.xml').decode() + zipfile.ZipFile(sys.argv[1]).read('word/styles.xml').decode()
fonts = collections.Counter(re.findall(r'w:(?:cs|ascii)="([^"]+)"', xml))
print(f"chars {len(text)} | arabic title {'تقرير المبيعات الشهري' in text} | named fonts {dict(fonts)}")
PY
)
    echo "INFO | PDF to Word $f.pdf -> $c | $info"
    check '[ "$c" = 200 ] && echo "$info" | grep -q "arabic title True" && ! echo "$info" | grep -q DejaVu' "PDF to Word ($f) gives readable Arabic, no DejaVu"
  done
  ;;
preview36|site36)
  mkpdfs
  n=$(curl -s "$SITE/tools/unlock/" | grep -c 'سيب الخانة فاضية'); check '[ "$n" -gt 0 ]' "unlock page has the new help text ($n)"
  n=$(curl -s "$SITE/tools/unlock/" | grep -c 'err_wrong_password'); check '[ "$n" -gt 0 ]' "unlock page sends the wrong-password message to the browser ($n)"
  if [ "$STEP" = preview36 ]; then PROXY_API=1 BASE="$SITE" node site.mjs unlock | grep -E '^(PASS|FAIL)'; else BASE="$SITE" node site.mjs unlock | grep -E '^(PASS|FAIL)'; fi
  ;;
dcbefore)
  mkdir -p out/dc
  for f in files/dc/*.pdf; do
    n=$(basename "$f" .pdf)
    c=$(post pdf-to-excel "$f"); [ "$c" = 200 ] && download "out/dc/$n.xlsx"
    echo "INFO | $n -> $c | $(python3 -c 'import json;d=json.load(open("out/resp.json"));print("engine", d.get("engine"), d.get("fallback_reason"))')"
    check '[ "$c" = 200 ]' "pdf-to-excel $n answered 200"
    sleep 3
  done
  ;;
api24)
  P=https://deploy-preview-36--pdfmasry-staging.netlify.app
  for o in "$P" https://pdfmasry.com; do
    h=$(curl -s -D - -o /dev/null -H "Origin: $o" $API/health | tr -d '\r' | grep -i '^access-control-allow-origin:' | cut -d' ' -f2)
    check '[ "$h" = "$o" ]' "browser call from $o allowed ($h)"
  done
  for o in https://deploy-preview-36--evil-site.netlify.app https://pdfmasry-staging.netlify.app http://deploy-preview-36--pdfmasry-staging.netlify.app https://deploy-preview-36--pdfmasry-staging.netlify.app.evil.example; do
    h=$(curl -s -D - -o /dev/null -H "Origin: $o" $API/health | tr -d '\r' | grep -ci '^access-control-allow-origin:')
    check '[ "$h" = 0 ]' "browser call from $o refused"
  done
  c=$(curl -s -o /dev/null -w '%{http_code}' -X OPTIONS -H "Origin: $P" -H "Access-Control-Request-Method: POST" $API/api/unlock)
  check '[ "$c" = 200 ]' "upload preflight from the preview allowed ($c)"
  mkpdfs; c=$(post unlock out/locked.pdf Masry-2026); check '[ "$c" = 200 ]' "unlock still works ($c)"
  ;;
api25)
  git clone -q --depth 1 https://github.com/a7medfarok2890/pdfmasry-api /tmp/api 2>/dev/null || true
  mkdir -p out/dc25
  for f in statement statement-borders stmt_rtl_full stmt_ltr_english stmt_hindi_digits; do
    c=$(post pdf-to-excel files/dc/$f.pdf); [ "$c" = 200 ] && download out/dc25/$f.xlsx
    eng=$(python3 -c 'import json;print(json.load(open("out/resp.json")).get("engine"))')
    t=files/dc/$f.json; n=""; case $f in statement*) t=files/dc/statement-truth.json; n=4;; esac
    sc=$(python3 score_xlsx.py out/dc25/$f.xlsx $t $n 2>/dev/null)
    echo "INFO | $f -> $c engine=$eng | $sc"
    check '[ "$eng" = textlayer ] && echo "$sc" | grep -q "\"separate_debit_credit\": true" && python3 -c "import json,sys;a,b=json.loads(sys.argv[1])[\"cells\"].split(\"/\");sys.exit(a!=b)" "$sc"' "$f: textlayer, debit/credit apart, every cell right"
    sleep 3
  done
  c=$(post pdf-to-excel files/dc-other-english_table.pdf); eng=$(python3 -c 'import json;print(json.load(open("out/resp.json")).get("engine"))')
  check '[ "$c" = 200 ] && [ "$eng" = docai ]' "a report table (not a statement) still goes to Document AI ($c $eng)"
  c=$(post pdf-to-word files/report-arial.pdf); check '[ "$c" = 200 ]' "PDF to Word still works ($c)"
  ;;
preview37|ga4before|site37)
  BASE="$SITE" node ga4engine.mjs
  ;;
preview38)
  n=$(curl -s "$SITE/privacy/" | grep -c 'عدّاد الزيارات الخاص بنا'); check '[ "$n" -gt 0 ]' "privacy policy has the counter section ($n)"
  n=$(curl -s "$SITE/privacy/" | grep -c 'لا نحفظ عنوان IP'); check '[ "$n" -gt 0 ]' "privacy policy says the IP is not kept ($n)"
  BASE="$SITE" node nohit.mjs
  ;;
cookiebase)
  MODE=baseline node beacons.mjs
  ;;
api26)
  h=$(curl -s $API/health); echo "INFO | /health: $h"
  check 'echo "$h" | grep -q "\"analytics\":\"postgres\""' "/health says analytics: postgres"
  UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
  c=$(curl -s -D out/hit-headers.txt -o /dev/null -w '%{http_code}' -X POST $API/api/hit -H 'origin: https://pdfmasry.com' -H "user-agent: $UA" -H 'content-type: text/plain' --data '{"t":"pageview","p":"/ci-check/"}')
  check '[ "$c" = 204 ]' "test pageview on /ci-check/ from origin pdfmasry.com answered 204"
  check '! grep -qi "^set-cookie" out/hit-headers.txt' "beacon response sets no cookie"
  c=$(curl -s -o /dev/null -w '%{http_code}' $API/stats/api/summary?range=today); check '[ "$c" = 401 ]' "/stats/api/summary refuses without signing in ($c)"
  pg=$(curl -s $API/stats); check 'echo "$pg" | grep -q "name=\"password\"" && ! echo "$pg" | grep -q k-visitors' "/stats shows only the sign-in form"
  c=$(curl -s -o /dev/null -w '%{http_code}' -X POST $API/stats/login -d password=not-the-password); check '[ "$c" = 401 ]' "wrong password refused ($c)"
  hdr=$(curl -s -D - -o /dev/null $API/stats | tr -d '\r'); check 'echo "$hdr" | grep -qi "x-robots-tag: noindex"' "/stats is noindex"
  c=$(curl -s -o /dev/null -w '%{http_code}' -X POST $API/api/hit -H 'origin: https://deploy-preview-38--pdfmasry-staging.netlify.app' -H "user-agent: $UA" --data '{"t":"pageview","p":"/ci-check-preview/"}'); check '[ "$c" = 204 ]' "preview beacon answered 204 (and dropped)"
  mkpdfs; c=$(post unlock out/locked.pdf Masry-2026); check '[ "$c" = 200 ]' "unlock still works ($c)"
  c=$(post pdf-to-excel files/dc/statement.pdf); check '[ "$c" = 200 ]' "PDF to Excel still works ($c)"
  ;;
site38)
  node beacons.mjs
  ;;
api27)
  h=$(curl -s $API/health); echo "INFO | /health: $h"
  check 'echo "$h" | grep -q "\"analytics\":\"postgres\""' "/health says analytics: postgres (start-up and the nf column migration worked)"
  UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
  c=$(curl -s -o /dev/null -w '%{http_code}' -X POST $API/api/hit -H 'origin: https://pdfmasry.com' -H "user-agent: $UA" -H 'content-type: text/plain' --data '{"t":"pageview","p":"/ci-check-404/","nf":true}')
  check '[ "$c" = 204 ]' "a 404-flagged test pageview (/ci-check-404/) answered 204"
  c=$(curl -s -o /dev/null -w '%{http_code}' $API/stats/api/summary?range=today); check '[ "$c" = 401 ]' "/stats/api/summary still refuses without signing in ($c)"
  pg=$(curl -s $API/stats); check 'echo "$pg" | grep -q "name=\"password\"" && ! echo "$pg" | grep -q k-visitors' "/stats shows only the sign-in form"
  mkpdfs; c=$(post unlock out/locked.pdf Masry-2026); check '[ "$c" = 200 ]' "unlock still works ($c)"
  c=$(post pdf-to-excel files/dc/statement.pdf); check '[ "$c" = 200 ]' "PDF to Excel still works ($c)"
  ;;
api28)
  h=$(curl -s $API/health); echo "INFO | /health: $h"
  check 'echo "$h" | grep -q "\"analytics\":\"postgres\""' "/health says analytics: postgres (start-up and the os column migration worked)"
  UA='Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36'
  c=$(curl -s -o /dev/null -w '%{http_code}' -X POST $API/api/hit -H 'origin: https://pdfmasry.com' -H "user-agent: $UA" -H 'content-type: text/plain' --data '{"t":"pageview","p":"/ci-check/"}')
  check '[ "$c" = 204 ]' "a test pageview from an Android phone (/ci-check/) answered 204 (written with the new os column)"
  c=$(curl -s -o /dev/null -w '%{http_code}' $API/stats/api/summary?range=today); check '[ "$c" = 401 ]' "/stats/api/summary still refuses without signing in ($c)"
  pg=$(curl -s $API/stats); check 'echo "$pg" | grep -q "name=\"password\"" && ! echo "$pg" | grep -q k-visitors && ! echo "$pg" | grep -q inapp-card' "/stats shows only the sign-in form (no counters, no Chrome section)"
  c=$(curl -s -o /dev/null -w '%{http_code}' -X POST $API/stats/login -d password=not-the-password); check '[ "$c" = 401 ]' "wrong password refused ($c)"
  mkpdfs; c=$(post unlock out/locked.pdf Masry-2026); check '[ "$c" = 200 ]' "unlock still works ($c)"
  c=$(post pdf-to-excel files/dc/statement.pdf); check '[ "$c" = 200 ]' "PDF to Excel still works ($c)"
  c=$(post protect out/plain.pdf Masry-2026); check '[ "$c" = 200 ]' "protect still works ($c)"
  ;;
site39)
  n=$(curl -s "$SITE/e9a298cf-d785-4180-a9c5-84037f180da6" | grep -c '__pdfmasryNotFound'); check '[ "$n" -gt 0 ]' "the live 404 page sets the 404 flag ($n)"
  CHECK_404=1 node beacons.mjs
  ;;
preview40|site40)
  c=$(curl -s -o out/tools.html -w '%{http_code}' "$SITE/tools/"); check '[ "$c" = 200 ]' "/tools/ answers 200 ($c)"
  n=$(grep -o 'href="/tools/[a-z0-9-]*/"' out/tools.html | sort -u | wc -l); check '[ "$n" -ge 28 ]' "/tools/ links to every tool ($n)"
  for g in 'تحويل' 'تنظيم وتعديل' 'حماية' 'أدوات عربية ومحاسبية'; do check 'grep -q "$g" out/tools.html' "group: $g"; done
  check 'grep -q "<title>كل أدوات PDF المجانية بالعربي | PDF مصري</title>" out/tools.html' "title"
  check 'grep -q "rel=\"canonical\" href=\"https://pdfmasry.com/tools/\"" out/tools.html' "canonical /tools/"
  check '! grep -q "noindex" out/tools.html' "indexable"
  check 'curl -s "$SITE/sitemap-0.xml" | grep -q "https://pdfmasry.com/tools/</loc>"' "/tools/ is in the sitemap"
  check 'curl -s "$SITE/" | grep -q "href=\"/tools/\"[^>]*>الأدوات المجانية"' "header 'الأدوات المجانية' points to /tools/"
  check 'curl -s "$SITE/tools/merge/" | grep -q "href=\"/tools/\""' "tool page breadcrumb points to /tools/"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/tools/merge/"); check '[ "$c" = 200 ]' "/tools/merge/ still 200 ($c)"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/e9a298cf-d785-4180-a9c5-84037f180da6"); check '[ "$c" = 404 ]' "missing pages still 404 ($c)"
  ;;
site41)
  for u in tools/compress-image tools/compress-image-to-kb blog/compress-image-without-losing-quality; do
    c=$(curl -s -o "out/$(basename $u).html" -w '%{http_code}' "$SITE/$u/"); check '[ "$c" = 200 ]' "/$u/ answers 200 ($c)"
    check 'grep -q "rel=\"canonical\" href=\"https://pdfmasry.com/$u/\"" "out/$(basename $u).html"' "/$u/ self canonical"
    check 'curl -s "$SITE/sitemap-0.xml" | grep -q "https://pdfmasry.com/$u/</loc>"' "/$u/ in sitemap"
  done
  check 'grep -q "<title>ضغط الصور أونلاين مجاناً — تصغير حجم الصورة JPG وPNG" out/compress-image.html' "compress-image title"
  check 'grep -q "<title>ضغط صورة لحجم محدد — تصغير الصورة إلى 100 أو 200 كيلو" out/compress-image-to-kb.html' "compress-image-to-kb title"
  for f in compress-image compress-image-to-kb; do n=$(grep -c '"@type":"FAQPage"' out/$f.html); check '[ "$n" -ge 1 ]' "$f has FAQPage ($n)"; done
  check 'grep -q "href=\"/tools/compress-image-to-kb/\"" out/compress-image.html && grep -q "href=\"/tools/compress-image/\"" out/compress-image-to-kb.html' "the two pages link to each other"
  check 'grep -q "7.38 MB" out/compress-image-without-losing-quality.html' "article carries the measured numbers"
  for t in id-card-a4 image-to-pdf compress compress-pdf-to-size; do check 'curl -s "$SITE/tools/$t/" | grep -q "/tools/compress-image"' "/tools/$t/ links to the image tool"; done
  check 'curl -s "$SITE/tools/" | grep -q "href=\"/tools/compress-image/\""' "/tools/ lists the image tool"
  for t in merge id-card-a4 unlock; do c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/tools/$t/"); check '[ "$c" = 200 ]' "/tools/$t/ still 200 ($c)"; done
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/e9a298cf-d785-4180-a9c5-84037f180da6"); check '[ "$c" = 404 ]' "missing pages still 404 ($c)"
  ;;
site42)
  for t in id-card-a4 merge compress-image receipt-voucher fill-pdf unlock pdf-to-word; do
    c=$(curl -s -o "out/$t.html" -w '%{http_code}' "$SITE/tools/$t/"); check '[ "$c" = 200 ]' "/tools/$t/ answers 200 ($c)"
    check 'grep -q "id=\"inapp-banner\"" "out/$t.html"' "/tools/$t/ carries the in-app banner (hidden by default)"
  done
  check 'grep -q "viewport-fit=cover" out/merge.html' "viewport-fit=cover in the viewport meta"
  for t in hijri-date-converter tafqeet; do check '! curl -s "$SITE/tools/$t/" | grep -q "id=\"inapp-banner\""' "/tools/$t/ (no downloads) has no banner"; done
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/"); check '[ "$c" = 200 ]' "home 200 ($c)"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/e9a298cf-d785-4180-a9c5-84037f180da6"); check '[ "$c" = 404 ]' "missing pages still 404 ($c)"
  ;;
site43)
  for t in id-card-a4 merge compress-image compress-image-to-kb receipt-voucher fill-pdf unlock pdf-to-word; do
    c=$(curl -s -o "out/$t.html" -w '%{http_code}' "$SITE/tools/$t/"); check '[ "$c" = 200 ]' "/tools/$t/ answers 200 ($c)"
    check 'grep -q "id=\"inapp-gate\"" "out/$t.html" && grep -q "عشان الأداة تشتغل والتحميل يتم" "out/$t.html"' "/tools/$t/ carries the open-in-Chrome message (hidden by default)"
  done
  for t in hijri-date-converter tafqeet; do check '! curl -s "$SITE/tools/$t/" | grep -q "id=\"inapp-gate\""' "/tools/$t/ (no files) has no message"; done
  check 'grep -q "data-camera=\"ic-camera-front\"" out/id-card-a4.html && grep -q "data-camera=\"ic-camera-back\"" out/id-card-a4.html' "ID card boxes open the camera"
  check 'grep -q "capture=\"environment\"" out/id-card-a4.html' "camera input keeps capture=environment"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/tools/id-card-a4/?utm_source=fb&from_inapp=1"); check '[ "$c" = 200 ]' "page with from_inapp=1 answers 200 ($c)"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/"); check '[ "$c" = 200 ]' "home 200 ($c)"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/e9a298cf-d785-4180-a9c5-84037f180da6"); check '[ "$c" = 404 ]' "missing pages still 404 ($c)"
  ;;
site44)
  for f in worker.min.js tesseract-core-lstm.wasm.js lang/ara.traineddata.gz; do
    hdr=$(curl -s -D - -o out/ocr-file "$SITE/ocr/5.1.1/$f" | tr -d '\r'); c=$(echo "$hdr" | head -1 | awk '{print $2}'); n=$(stat -c %s out/ocr-file)
    check '[ "$c" = 200 ] && [ "$n" -gt 10000 ]' "OCR file /ocr/5.1.1/$f served from the site ($c, $n bytes)"
    check 'echo "$hdr" | grep -qi "^cache-control:.*immutable"' "/ocr/5.1.1/$f cached for a year (immutable)"
  done
  check 'curl -s "$SITE/tools/ocr/" | grep -q "image/\*"' "OCR page takes HEIC/WebP/any image"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/"); check '[ "$c" = 200 ]' "home 200 ($c)"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/e9a298cf-d785-4180-a9c5-84037f180da6"); check '[ "$c" = 404 ]' "missing pages still 404 ($c)"
  for t in merge compress split unlock pdf-to-word id-card-a4 compress-image fill-pdf; do c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/tools/$t/"); check '[ "$c" = 200 ]' "/tools/$t/ answers 200 ($c)"; done
  ;;
site45)
  for t in compress compress-pdf-to-size; do check 'curl -s "$SITE/tools/$t/" | grep -q "\"maxFileMB\":100"' "/tools/$t/ takes files up to 100 MB"; done
  check 'curl -s "$SITE/tools/split/" | grep -q "\"maxFileMB\":150"' "/tools/split/ takes files up to 150 MB"
  check 'curl -s "$SITE/tools/merge/" | grep -q "\"maxFileMB\":50"' "/tools/merge/ keeps 50 MB"
  check 'curl -s "$SITE/tools/compress/" | grep -q "100 ميجابايت"' "compress too-large message says 100 MB"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/"); check '[ "$c" = 200 ]' "home 200 ($c)"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/e9a298cf-d785-4180-a9c5-84037f180da6"); check '[ "$c" = 404 ]' "missing pages still 404 ($c)"
  for t in merge compress split unlock pdf-to-word id-card-a4 compress-image fill-pdf; do c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/tools/$t/"); check '[ "$c" = 200 ]' "/tools/$t/ answers 200 ($c)"; done
  ;;
site46)
  check 'curl -s "$SITE/tools/image-to-pdf/" | grep -q ".heic"' "image to PDF takes HEIC/WebP"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/"); check '[ "$c" = 200 ]' "home 200 ($c)"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/e9a298cf-d785-4180-a9c5-84037f180da6"); check '[ "$c" = 404 ]' "missing pages still 404 ($c)"
  for t in merge compress split unlock pdf-to-word id-card-a4 compress-image fill-pdf; do c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/tools/$t/"); check '[ "$c" = 200 ]' "/tools/$t/ answers 200 ($c)"; done
  ;;
site52)
  waitfor "$SITE/tools/receipt-voucher/" 'cookie-banner-h' || true
  h=$(curl -s "$SITE/"); check 'echo "$h" | grep -q "id=\"cookie-banner\"" && echo "$h" | grep -q "font-family: system-ui"' "cookie banner in the device font on the live site"
  node site52.cjs | grep -E '^(PASS|FAIL|INFO)'
  ;;
api39)
  h=$(curl -s $API/health); check 'echo "$h" | grep -q "\"status\":\"ok\"" && echo "$h" | grep -q "\"analytics\":\"postgres\""' "/health ok, counter on Postgres after the new column ($h)"
  c=$(curl -s -o /dev/null -w '%{http_code}' $API/stats/api/summary?range=7d); check '[ "$c" = 401 ]' "/stats/api/summary still refuses without signing in ($c)"
  pg=$(curl -s $API/stats); check 'echo "$pg" | grep -q "name=\"password\"" && ! echo "$pg" | grep -q "k-returning" && ! echo "$pg" | grep -q "free-weeks"' "/stats shows only the sign-in form (the new cards are behind it)"
  # A hit from anywhere but the site is refused, bucket or not (nothing is stored).
  c=$(curl -s -o /dev/null -w '%{http_code}' -H 'Origin: https://evil.example' -H 'Content-Type: text/plain' --data '{"t":"pageview","p":"/","rb":"new"}' $API/api/hit); check '[ "$c" = 204 ] || [ "$c" = 403 ]' "/api/hit still answers a foreign origin quietly ($c; the API drops it, not visible from outside)"
  c=$(post pdf-to-word files/09-arabic-report-4p.pdf); check '[ "$c" = 200 ]' "PDF to Word still works ($c)"
  mkpdfs; c=$(post unlock out/locked.pdf Masry-2026); check '[ "$c" = 200 ]' "unlock still works ($c)"
  ;;
site57)
  for i in $(seq 1 60); do hit=0
    # The page's scripts and the files they import (the counter lives in a shared chunk).
    for j in $(curl -s "$SITE/?v=$i" | grep -o '/_astro/[^"]*\.js' | sort -u); do
      js=$(curl -s "$SITE$j"); echo "$js" | grep -q 'pdfmasry_first_visit' && hit=1
      for k in $(echo "$js" | grep -o '[A-Za-z0-9_.-]*\.js' | sort -u); do curl -s "$SITE/_astro/$k" | grep -q 'pdfmasry_first_visit' && hit=1; done
    done
    [ $hit = 1 ] && { echo "INFO | live after ~$((i*15))s"; break; }; sleep 15; done
  check '[ $hit = 1 ]' "the site's script keeps the first/last visit days (pdfmasry_first_visit in it)"
  p=$(curl -s "$SITE/privacy/?v=57"); check 'echo "$p" | grep -q "بنحفظ على جهازك تاريخ أول وآخر زيارة بس" && ! echo "$p" | grep -q "ولا يحفظ أي شيء في متصفحك"' "privacy policy has the new sentence, not the old one"
  for p in / /tools/ /tools/pdf-to-word/ /tools/id-card-a4/ /tools/compress/ /privacy/; do c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE$p?v=57"); check '[ "$c" = 200 ]' "$p 200 ($c)"; done
  ;;
api38)
  h=$(curl -s $API/health); check 'echo "$h" | grep -q "\"status\":\"ok\""' "/health ok ($h)"
  c=$(curl -s -o /dev/null -w '%{http_code}' $API/stats/api/summary?range=today); check '[ "$c" = 401 ]' "/stats/api/summary still refuses without signing in ($c)"
  pg=$(curl -s $API/stats); check 'echo "$pg" | grep -q "name=\"password\"" && ! echo "$pg" | grep -q "server-detail-card"' "/stats shows only the sign-in form (the new card is behind it)"
  python3 - <<'PY'
import pymupdf
def rep(src, n, out):
    s = pymupdf.open(src); d = pymupdf.open()
    while len(d) < n: d.insert_pdf(s, to_page=min(len(s), n - len(d)) - 1)
    d.save(out, garbage=4, deflate=True)
for n in (64, 100, 150): rep('files/09-arabic-report-4p.pdf', n, f'out/rep-{n}p.pdf')
rep('../docai-compare/files/03-arabic-report-tables.pdf', 40, 'out/reptab-40p.pdf')
PY
  timed() { # file label limit: free engine (marked as a test), as files over 15 pages go anyway
    local r=$(curl -s -o out/resp.json -w '%{http_code} %{time_total}' -H 'X-Pdfmasry-Test: 1' -F "file=@$1" "$API/api/pdf-to-word")
    local code=${r%% *} t=${r##* } lim=$3
    check '[ "$code" = 200 ] && python3 -c "import sys;sys.exit(0 if float(\"$t\") < $lim else 1)"' "$2 → Word: $code in ${t}s (under ${lim}s)"
    [ "$code" = 200 ] && { download out/w.docx; check 'python3 -c "import zipfile;zipfile.ZipFile(\"out/w.docx\").read(\"word/document.xml\")"' "  $2: the docx opens"; }
  }
  timed out/rep-64p.pdf "Arabic report 64 pages (28.3 s before)" 20
  timed out/rep-100p.pdf "Arabic report 100 pages (over 55 s before)" 30
  timed out/rep-150p.pdf "Arabic report 150 pages" 40
  timed ../word-branch/files/text-200p.pdf "Arabic text 200 pages, unique pages" 45
  timed out/reptab-40p.pdf "Arabic report with tables 40 pages" 50
  timed files/16-page-scan.pdf "16-page scan (7.7 s before)" 20
  c=$(post pdf-to-word files/01-english-table.pdf); check '[ "$c" = 200 ]' "English table → Word ($c)"
  c=$(post pdf-to-word files/09-arabic-report-4p.pdf); check '[ "$c" = 200 ]' "Arabic report 4 pages → Word ($c)"
  c=$(post pdf-to-excel files/01-english-table.pdf); check '[ "$c" = 200 ]' "PDF to Excel unchanged ($c)"
  mkpdfs; c=$(post unlock out/locked.pdf Masry-2026); check '[ "$c" = 200 ]' "unlock still works ($c)"
  ;;
site56)
  for i in $(seq 1 60); do curl -s "$SITE/tools/pdf-to-word/?v=$i" | grep -q 'id="long-file-note"' && { echo "INFO | live after ~$((i*15))s"; break; }; sleep 15; done
  h=$(curl -s "$SITE/tools/pdf-to-word/?v=56"); check 'echo "$h" | grep -q "id=\"long-file-note\""' "PDF to Word page has the long-file note"
  n=0; for j in $(echo "$h" | grep -o '/_astro/[^"]*\.js' | sort -u); do curl -s "$SITE$j" | grep -q 'server_detail' && n=$((n+1)); done
  check '[ "$n" -gt 0 ]' "the page script sends the Word/Excel detail ($n file)"
  p=$(curl -s "$SITE/privacy/?v=56"); check 'echo "$p" | grep -q "آخر تحديث: 29 ديسمبر 2026" && echo "$p" | grep -q "لعدد صفحاته"' "privacy policy says what the detail holds"
  check 'echo "$h" | grep -q "رفع الملف وقف في النص"' "PDF to Word changes from #54 still there"
  for p in / /tools/ /tools/pdf-to-excel/ /tools/split/ /tools/id-card-a4/ /tools/compress/; do c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE$p?v=56"); check '[ "$c" = 200 ]' "$p 200 ($c)"; done
  node site56.cjs | grep -E '^(PASS|FAIL|INFO)'
  ;;
site55)
  sleep 120
  for p in / /tools/ /tools/id-card-a4/ /tools/pdf-to-word/ /tools/compress/; do c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE$p?v=55"); check '[ "$c" = 200 ]' "$p 200 ($c)"; done
  h=$(curl -s "$SITE/tools/id-card-a4/?v=55"); check 'echo "$h" | grep -q "value=\"side_by_side\""' "ID card «جنب بعض» still there"
  h=$(curl -s "$SITE/tools/pdf-to-word/?v=55"); check 'echo "$h" | grep -q "رفع الملف وقف في النص"' "PDF to Word changes still there"
  ;;
site53)
  waitfor "$SITE/tools/id-card-a4/" 'ic-arrange' || true
  h=$(curl -s "$SITE/tools/id-card-a4/")
  check 'echo "$h" | grep -q "value=\"stacked\"" && echo "$h" | grep -q "value=\"side_by_side\""' "ID card page: «فوق بعض» and «جنب بعض» choices"
  check 'echo "$h" | grep -qE "value=\"stacked\"[^>]*checked|checked[^>]*value=\"stacked\""' "«فوق بعض» is the default"
  check 'echo "$h" | grep -q "ترتيب الوش والضهر"' "the choice has its label"
  n=0; for j in $(echo "$h" | grep -o '/_astro/[^"]*\.js' | sort -u); do curl -s "$SITE$j" | grep -q 'idcard_layout' && n=$((n+1)); done
  check '[ "$n" -gt 0 ]' "the page script sends idcard_layout ($n file)"
  for k in '"@type":"FAQPage"' '<link rel="canonical" href="https://pdfmasry.com/tools/id-card-a4/"'; do check 'echo "$h" | grep -qF "$k"' "still has $k"; done
  for p in / /tools/ /tools/pdf-to-word/ /tools/compress/; do c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE$p"); check '[ "$c" = 200 ]' "$p 200 ($c)"; done
  ;;
site54)
  for i in $(seq 1 60); do hit=0
    for j in $(curl -s "$SITE/tools/pdf-to-word/?v=$i" | grep -o '/_astro/[^"]*\.js' | sort -u); do curl -s "$SITE$j" | grep -q 'upload_stalled' && hit=1; done
    [ $hit = 1 ] && { echo "INFO | live after ~$((i*15))s"; break; }; sleep 15; done
  check '[ $hit = 1 ]' "PDF to Word: the new script is live (upload_stalled in it)"
  h=$(curl -s "$SITE/tools/pdf-to-word/")
  check 'echo "$h" | grep -q "رفع الملف وقف في النص"' "the stalled-upload message is on the page"
  for p in / /tools/ /tools/id-card-a4/ /tools/compress/ /tools/word-to-pdf/ /tools/excel-to-pdf/; do c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE$p"); check '[ "$c" = 200 ]' "$p 200 ($c)"; done
  ;;
api36)
  h=$(curl -s $API/health); check 'echo "$h" | grep -q "\"status\":\"ok\""' "/health ok ($h)"
  c=$(curl -s -o /dev/null -w '%{http_code}' $API/stats/api/summary?range=today); check '[ "$c" = 401 ]' "/stats/api/summary still refuses without signing in ($c)"
  pg=$(curl -s $API/stats); check 'echo "$pg" | grep -q "name=\"password\"" && ! echo "$pg" | grep -q "idcard-layout-card"' "/stats shows only the sign-in form (the new card is behind it)"
  mkpdfs; c=$(post unlock out/locked.pdf Masry-2026); check '[ "$c" = 200 ]' "a tool still works: unlock ($c)"
  ;;
api37)
  et() { python3 -c 'import json;d=json.load(open("out/resp.json"));print(d.get("detail") or (str(d.get("engine"))+" "+str(d.get("fallback_reason"))))' 2>/dev/null; }
  python3 -c "import fitz;d=fitz.open();d.new_page().insert_text((72,72),'stray header bytes check');open('out/junk.pdf','wb').write(b'\r\n\n'+d.tobytes())"
  python3 -c "
import zipfile
for n,p in [('out/report.docx','word/document.xml'),('out/sheet.xlsx','xl/workbook.xml')]:
    z=zipfile.ZipFile(n,'w'); z.writestr('[Content_Types].xml','<Types/>'); z.writestr(p,'<x/>'); z.close()"
  c=$(post pdf-to-word out/junk.pdf); d=$(et); check '[ "$c" = 200 ]' "PDF with 3 stray bytes before %PDF → Word: converts ($c, $d)"
  c=$(post pdf-to-word out/report.docx); d=$(et); check '[ "$c" = 415 ] && [[ "$d" == *"(word_file)" ]]' "Word file → PDF to Word: 415 naming it ($c, $d)"
  c=$(post pdf-to-word out/sheet.xlsx); d=$(et); check '[ "$c" = 415 ] && [[ "$d" == *"(excel_file)" ]]' "Excel file → PDF to Word: 415 naming it ($c, $d)"
  c=$(post pdf-to-word files/01-english-table.pdf); d=$(et); check '[ "$c" = 200 ]' "English table → Word unchanged ($c, $d)"
  c=$(post pdf-to-word files/16-page-scan.pdf); d=$(et); check '[ "$c" = 200 ]' "16-page scan → Word unchanged ($c, $d)"
  c=$(post pdf-to-excel files/01-english-table.pdf); d=$(et); check '[ "$c" = 200 ]' "PDF to Excel unchanged ($c, $d)"
  # Like a visitor (no mark): Document AI with the shared time budget. 4 pages + 1 scan page, a few cents.
  vis() { curl -s -o out/resp.json -w '%{http_code} %{time_total}' -F "file=@$1" "$API/api/pdf-to-word"; }
  r=$(vis files/09-arabic-report-4p.pdf); d=$(et); check '[ "${r%% *}" = 200 ] && [[ "$d" == docai* ]]' "visitor Arabic report 4 pages → Document AI ($r s, $d)"
  r=$(vis files/08-arabic-scanned-text.pdf); d=$(et); check '[ "${r%% *}" = 200 ] && [[ "$d" == docai* ]]' "visitor Arabic scan → Document AI ($r s, $d)"
  mkpdfs; c=$(post unlock out/locked.pdf Masry-2026); check '[ "$c" = 200 ]' "unlock still works ($c)"
  ;;
api35)
  h=$(curl -s $API/health); check 'echo "$h" | grep -q "\"status\":\"ok\""' "/health ok ($h)"
  c=$(curl -s -o /dev/null -w '%{http_code}' $API/stats/api/summary?range=today); check '[ "$c" = 401 ]' "/stats/api/summary still refuses without signing in ($c)"
  pg=$(curl -s $API/stats); check 'echo "$pg" | grep -q "name=\"password\"" && ! echo "$pg" | grep -q "home-quick-card"' "/stats shows only the sign-in form (the new card is behind it)"
  UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
  c=$(curl -s -o /dev/null -w '%{http_code}' -X POST $API/api/hit -H 'origin: https://pdfmasry.com' -H "user-agent: $UA" -H 'content-type: text/plain' --data '{"t":"pageview","p":"/ci-check/"}')
  check '[ "$c" = 204 ]' "the counter still takes a hit (test pageview /ci-check/: $c)"
  mkpdfs; c=$(post unlock out/locked.pdf Masry-2026); check '[ "$c" = 200 ]' "a tool still works: unlock ($c)"
  ;;
site51)
  waitfor "$SITE/" 'home-quick__item' || true
  h=$(curl -s "$SITE/")
  check 'echo "$h" | grep -q "home-hero__img" && ! echo "$h" | grep -q "ابدأ فوراً بأشهر الأدوات"' "home: banner in, white «ابدأ فوراً» card gone"
  n=$(echo "$h" | grep -o 'data-quick-tool="[a-z0-9-]*"' | sort -u | wc -l); check '[ "$n" = 8 ]' "8 tool icons ($n)"
  for t in $(echo "$h" | grep -o 'data-quick-tool="[a-z0-9-]*"' | sed 's/.*="//;s/"//' | sort -u); do c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/tools/$t/"); check '[ "$c" = 200 ]' "icon → /tools/$t/ ($c)"; done
  for f in desktop-plain.webp desktop-plain.jpg tablet-plain.webp tablet-plain.jpg mobile-plain.webp mobile-plain.jpg; do r=$(curl -s -o /dev/null -w '%{http_code} %{content_type} %{size_download}' "$SITE/images/hero/$f"); check 'echo "$r" | grep -q "^200 image/"' "/images/hero/$f ($r)"; done
  for k in '"@type":"Organization"' '"@type":"WebSite"' '"@type":"FAQPage"' '<link rel="canonical" href="https://pdfmasry.com/"'; do check 'echo "$h" | grep -qF "$k"' "home still has $k"; done
  check 'echo "$h" | grep -q "تصفح الأدوات" && echo "$h" | grep -q "الدليل الكامل" && echo "$h" | grep -q "مجاني للأبد" && echo "$h" | grep -q "مصممة لك"' "hero text, buttons and badges unchanged"
  for t in split word-to-pdf protect; do check 'echo "$h" | grep -q "href=\"/tools/$t/\""' "/tools/$t/ still linked on the home page (all tools grid)"; done
  node site51.cjs | grep -E '^(PASS|FAIL|INFO)'
  ;;
site50)
  waitfor "$SITE/tools/compress/" 'data-privacy-badge' || true
  ok=0; bad=""
  for t in $(curl -s "$SITE/sitemap-0.xml" | grep -oE 'https://pdfmasry.com/tools/[a-z0-9-]+/' | sort -u); do
    h=$(curl -s "$t")
    if echo "$h" | grep -q 'data-privacy-badge' && echo "$h" | grep -q 'learn-more-title' && ! echo "$h" | grep -q 'العودة للأدوات' && echo "$h" | grep -q '"@type":"FAQPage"' && echo "$h" | grep -qF "<link rel=\"canonical\" href=\"$t\""; then ok=$((ok+1)); else bad="$bad $t"; fi
  done
  check '[ -z "$bad" ] && [ "$ok" -ge 30 ]' "$ok tool pages: one privacy line, «اعرف أكتر», no «العودة للأدوات», FAQ schema, own canonical (bad:${bad:- none})"
  node site50.cjs | grep -E '^(PASS|FAIL|INFO)'
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/"); check '[ "$c" = 200 ]' "home 200 ($c)"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/tools/"); check '[ "$c" = 200 ]' "/tools/ 200 ($c)"
  ;;
api34)
  # All marked as tests (free engine, no Document AI page) except the one visitor request below.
  et() { python3 -c 'import json;d=json.load(open("out/resp.json"));print(d.get("detail") or (str(d.get("engine"))+" "+str(d.get("fallback_reason"))))' 2>/dev/null; }
  c=$(post pdf-to-excel files/08-arabic-scanned-text.pdf); d=$(et); check '[ "$c" = 503 ] && [[ "$d" == *"(scanned_busy)"* ]]' "scan → Excel, reader unavailable: 503 + clear message ($c, $d)"
  c=$(post pdf-to-excel files/16-page-scan.pdf); d=$(et); check '[ "$c" = 422 ] && [[ "$d" == *"(scanned_too_long)"* ]]' "16-page scan → Excel: 422 split message ($c, $d)"
  c=$(post pdf-to-excel files/01-english-table.pdf); d=$(et); check '[ "$c" = 200 ] && [ "$d" = "fallback test" ]' "text table → Excel unchanged ($c, $d)"
  c=$(post pdf-to-word files/08-arabic-scanned-text.pdf); d=$(et); check '[ "$c" = 200 ]' "scan → Word unchanged ($c, $d)"
  # A visitor's scan (no mark) still goes to Document AI, never the busy message. 2 pages, about $0.06.
  c=$(curl -s -o out/resp.json -w '%{http_code}' -F "file=@files/08-arabic-scanned-text.pdf" $API/api/pdf-to-excel); d=$(et)
  check '[ "$c" = 200 ] && [ "$d" = "docai None" ]' "visitor scan → Excel still uses Document AI ($c, $d)"
  h=$(curl -s $API/health); check 'echo "$h" | grep -q "\"status\":\"ok\""' "/health ok ($h)"
  ;;
site49)
  waitfor "$SITE/tools/pdf-to-excel/" 'err_scanned_busy' || true
  node site49.cjs | grep -E '^(PASS|FAIL|INFO)'
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/"); check '[ "$c" = 200 ]' "home 200 ($c)"
  for t in pdf-to-excel pdf-to-word split merge compress; do c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/tools/$t/"); check '[ "$c" = 200 ]' "/tools/$t/ answers 200 ($c)"; done
  ;;
api32)
  h=$(curl -s $API/health); check 'echo "$h" | grep -q "\"analytics\":\"postgres\""' "/health ok, analytics postgres ($h)"
  c=$(curl -s -o /dev/null -w '%{http_code}' $API/stats/api/summary?range=today); check '[ "$c" = 401 ]' "/stats/api/summary still refuses without signing in ($c)"
  pg=$(curl -s $API/stats); check 'echo "$pg" | grep -q "name=\"password\"" && ! echo "$pg" | grep -q "app-card"' "/stats shows only the sign-in form (the app card is behind it)"
  UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
  c=$(curl -s -o /dev/null -w '%{http_code}' -X POST $API/api/hit -H 'origin: https://pdfmasry.com' -H "user-agent: $UA" -H 'content-type: text/plain' --data '{"t":"pageview","p":"/ci-check/"}')
  check '[ "$c" = 204 ]' "a test pageview (/ci-check/) still answered 204"
  mkpdfs; c=$(post unlock out/locked.pdf Masry-2026); check '[ "$c" = 200 ]' "unlock still works ($c)"
  ;;
api30)
  python3 -c "
import fitz
d = fitz.open(); p = d.new_page(width=595, height=842)
for r, row in enumerate([('Item','Qty','Price'),('Paper','12','45.50'),('Ink','3','120.00')]):
    for c, cell in enumerate(row):
        x, y = 72 + c * 150, 100 + r * 28
        p.draw_rect(fitz.Rect(x - 6, y - 18, x + 144, y + 10), color=(0, 0, 0), width=0.6); p.insert_text((x, y), cell, fontsize=12)
d.save('out/one.pdf')" 2>/dev/null
  eng() { python3 -c 'import json;d=json.load(open("out/resp.json"));print(d.get("engine"), d.get("fallback_reason"))' 2>/dev/null; }
  # A visitor's request (no mark): Document AI as before. One page each, about $0.06 in all.
  for t in pdf-to-excel pdf-to-word; do
    c=$(curl -s -o out/resp.json -w '%{http_code}' -F "file=@out/one.pdf" $API/api/$t); e=$(eng)
    check '[ "$c" = 200 ] && [ "$e" = "docai None" ]' "visitor request (no mark) to $t still uses Document AI ($c, $e)"
  done
  # Marked as a test (header, then query): the free engine, no Document AI page.
  c=$(curl -s -o out/resp.json -w '%{http_code}' -H 'X-Pdfmasry-Test: 1' -F "file=@out/one.pdf" $API/api/pdf-to-excel); e=$(eng)
  check '[ "$c" = 200 ] && [ "$e" = "fallback test" ]' "X-Pdfmasry-Test: 1 gets the free engine ($c, $e)"
  c=$(curl -s -o out/resp.json -w '%{http_code}' -F "file=@out/one.pdf" "$API/api/pdf-to-word?test=1"); e=$(eng)
  check '[ "$c" = 200 ] && [ "$e" = "fallback test" ]' "?test=1 gets the free engine ($c, $e)"
  c=$(curl -s -o out/resp.json -w '%{http_code}' -H 'X-Pdfmasry-Test: 0' -F "file=@out/one.pdf" $API/api/pdf-to-excel); e=$(eng)
  check '[ "$c" = 200 ] && [ "$e" = "docai None" ]' "any other value (X-Pdfmasry-Test: 0) is ignored: Document AI ($c, $e)"
  h=$(curl -s $API/health); check 'echo "$h" | grep -q "\"status\":\"ok\""' "/health ok ($h)"
  ;;
site47)
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/tools/ocr/"); check '[ "$c" = 200 ]' "/tools/ocr/ answers 200 ($c)"
  for f in worker.min.js tesseract-core-lstm.wasm.js lang/ara.traineddata.gz; do c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/ocr/5.1.1/$f"); check '[ "$c" = 200 ]' "OCR file /ocr/5.1.1/$f still served ($c)"; done
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/"); check '[ "$c" = 200 ]' "home 200 ($c)"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/e9a298cf-d785-4180-a9c5-84037f180da6"); check '[ "$c" = 404 ]' "missing pages still 404 ($c)"
  for t in merge compress split unlock pdf-to-word id-card-a4 compress-image fill-pdf image-to-pdf; do c=$(curl -s -o /dev/null -w '%{http_code}' "$SITE/tools/$t/"); check '[ "$c" = 200 ]' "/tools/$t/ answers 200 ($c)"; done
  ;;
revert32)
  mkpdfs
  n=$(curl -s "$SITE/tools/unlock/" | grep -c 'سيب الخانة فاضية'); check '[ "$n" = 0 ]' "unlock page is back to the old version ($n)"
  node site.mjs revert32 | grep -E '^(PASS|FAIL|INFO)'
  ;;
site33)
  n=$(curl -s "$SITE/tools/pdf-info/" | grep -oE '/_astro/[^"]+\.js' | sort -u | while read j; do curl -s "$SITE$j"; done | grep -c 'updateMetadata'); check '[ "$n" -gt 0 ]' "live pdf-info script loads files without rewriting metadata ($n)"
  node site.mjs pdfinfo | grep -E '^(PASS|FAIL|INFO)'
  ;;
prod58)
  # After API 40 + site 58: API up, /stats still closed, the new ID card page live, then the idcard step on production.
  h=$(curl -s $API/health); check 'echo "$h" | grep -q "\"status\":\"ok\""' "API /health ok"
  c=$(curl -s -o /dev/null -w '%{http_code}' "$API/stats/api/summary?range=today&compare=full_day"); check '[ "$c" = 401 ]' "/stats numbers still need a sign-in ($c)"
  n=$(curl -s $API/stats | grep -c 'name="password"'); check '[ "$n" -gt 0 ]' "/stats shows only the sign-in form ($n)"
  waitfor "$SITE/tools/id-card-a4/" 'سطح غامق' || exit 0
  n=$(curl -s "$SITE/tools/id-card-a4/" | grep -c 'اسحب النقط الصفرا'); check '[ "$n" -gt 0 ]' "corner hint live ($n)"
  echo "idcard $SITE" > step.txt; STEP=idcard
  npm install pdf-lib@1.17.1 >/dev/null 2>&1
  IDCARD_FIXTURES=idcard/fixtures node idcard/id-card-a4.mjs "$SITE" 2>&1 | grep -E '^(PASS|FAIL|INFO)'
  node idcard/run.cjs "$SITE" idcard/photos out/ic good weak dark tilted >/dev/null 2>&1 || echo "FAIL | photo run stopped"
  python3 idcard/measure.py out/ic
  echo "prod58" > step.txt
  ;;
idcard)
  # ID card tool on a site build (step.txt: "idcard <base url>"): the tool's own browser test, then
  # 4 photos (good / weak / dark / tilted) through it: card size, dpi, PDF size, warnings, steps.
  B="$(head -1 step.txt | awk '{print $2}')"; B="${B:-$SITE}"; echo "INFO | site: $B"
  npm install pdf-lib@1.17.1 >/dev/null 2>&1
  IDCARD_FIXTURES=idcard/fixtures node idcard/id-card-a4.mjs "$B" 2>&1 | grep -E '^(PASS|FAIL|INFO)'
  node idcard/run.cjs "$B" idcard/photos out/ic good weak dark tilted >/dev/null 2>&1 || echo "FAIL | photo run stopped"
  python3 idcard/measure.py out/ic
  ;;
cts)
  # Compress to a size on a site build (step.txt: "cts <base url> <before|after>"): scan PDFs, a text PDF,
  # a photo and a PNG against impossible and possible sizes; prints one INFO line per case.
  B="$(head -1 step.txt | awk '{print $2}')"; B="${B:-$SITE}"; T="$(head -1 step.txt | awk '{print $3}')"; T="${T:-after}"; echo "INFO | site: $B ($T)"
  pip install pillow numpy reportlab >/dev/null 2>&1
  (cd cts && python3 mk.py) || echo "FAIL | fixtures"
  npm install pdf-lib@1.17.1 >/dev/null 2>&1
  ln -sfn ../node_modules cts/node_modules
  mkdir -p out/cts
  CTS_FILES=cts/files/ CTS_SHOTS=out/cts/ node cts/pdf.mjs "$B" "$T" > out/cts/pdf.log 2>&1 || { echo "FAIL | pdf run stopped:"; grep -vE '^(INFO|\[)' out/cts/pdf.log | grep -v 'agent-proxy' | head -25; }
  grep -E '^(PASS|FAIL|INFO)' out/cts/pdf.log
  CTS_FILES=cts/files/ CTS_SHOTS=out/cts/ node cts/img.mjs "$B" "$T" > out/cts/img.log 2>&1 || { echo "FAIL | image run stopped:"; grep -vE '^INFO' out/cts/img.log | head -25; }
  grep -E '^(PASS|FAIL|INFO)' out/cts/img.log
  rm -rf cts/files
  ;;
w2p)
  # Word to PDF investigation: real kinds of Word files against the production API (status, time, pages, fonts).
  sudo apt-get install -y poppler-utils >/dev/null 2>&1
  if [ "$(head -1 step.txt | awk '{print $2}')" = newapi ]; then
    # After an API merge: wait (up to 15 min) until the new build converts RTF (the old one answered 415).
    live=0; for i in $(seq 1 45); do
      c=$(curl -s -o /dev/null -w '%{http_code}' --max-time 60 -H 'X-Pdfmasry-Test: 1' -F "file=@w2p/files/06-real.rtf" "$API/api/word-to-pdf")
      [ "$c" = 200 ] && { echo "INFO | new API live after ~$((i*20))s"; live=1; break; }; sleep 20
    done; [ $live = 1 ] || echo "FAIL | new API not live after 15 min (RTF still $c)"
  fi
  bash w2p/run.sh
  ;;
merge)
  # Merge on a site build (step.txt: "merge <base url> <before|after>"): PDFs, photos, Word/Excel (real
  # conversion through the API), protected PDFs, PowerPoint. One INFO line per case; merged PDFs checked.
  B="$(head -1 step.txt | awk '{print $2}')"; B="${B:-$SITE}"; T="$(head -1 step.txt | awk '{print $3}')"; T="${T:-after}"; echo "INFO | site: $B ($T)"
  pip install pillow numpy reportlab >/dev/null 2>&1
  (cd mg && python3 mk.py) || echo "FAIL | fixtures"
  ln -sfn ../node_modules mg/node_modules
  mkdir -p out/mg
  MG_FILES=mg/files/ MG_SHOTS=out/mg/ node mg/merge.mjs "$B" "$T" > out/mg/run.log 2>&1 || { echo "FAIL | merge run stopped:"; grep -v '^INFO' out/mg/run.log | head -25; }
  grep -E '^(PASS|FAIL|INFO)' out/mg/run.log
  for f in out/mg/$T-*.pdf; do [ -f "$f" ] && python3 -c "import fitz,sys;d=fitz.open(sys.argv[1]);print('INFO | %s: %d pages, sizes %s, text: %s' % (sys.argv[1], len(d), sorted({(round(p.rect.width),round(p.rect.height)) for p in d}), ' / '.join(p.get_text().strip().replace(chr(10),' ')[:40] for p in d)))" "$f"; done
  rm -rf mg/files
  ;;
w2psite)
  # Word to PDF page (step.txt: "w2psite <base url>"): real files, real conversion, 4 s apart.
  B="$(head -1 step.txt | awk '{print $2}')"; B="${B:-$SITE}"; echo "INFO | site: $B"
  ln -sfn ../node_modules w2ps/node_modules
  W_FILES=w2p/files/ node w2ps/site.mjs "$B" 2>&1 | grep -E '^(PASS|FAIL|INFO)' || echo "FAIL | w2psite run stopped"
  n=$(curl -s "$B/tools/word-to-pdf/" | grep -c '\.rtf'); check '[ "$n" -gt 0 ]' "word-to-pdf page accepts .rtf ($n)"
  ;;
limits)
  # Compress limit by device (step.txt: "limits <after url> [before url]"): computer 150 MB, phones 100 MB.
  A="$(head -1 step.txt | awk '{print $2}')"; P="$(head -1 step.txt | awk '{print $3}')"; P="${P:-$SITE}"
  pip install pillow numpy >/dev/null 2>&1
  (cd lg && python3 mk.py) || echo "FAIL | fixtures"
  ln -sfn ../node_modules lg/node_modules
  mkdir -p out/lg
  for pair in "before $P" "after $A"; do set -- $pair
    LG_FILES=lg/files/ node lg/dev.mjs "$2" "$1" > out/lg/dev-$1.log 2>&1 || { echo "INFO | $1 run stopped:"; grep -v "^$1 |" out/lg/dev-$1.log | head -6; }
    sed 's/^/INFO | /' out/lg/dev-$1.log | grep "INFO | $1 |"
  done
  L=out/lg/dev-after.log
  check 'grep -q "computer | compress | «لحد 150 ميجا للملف» | 120mb: اتقبل" $L' "after: computer compress takes 123 MB, says 150"
  check 'grep -q "computer | compress-pdf-to-size | «لحد 150 ميجا للملف» | 120mb: اتقبل" $L' "after: computer compress-to-size takes 123 MB"
  for d in android iphone ipad; do check "grep -q \"$d | compress | «لحد 100 ميجا.*120mb: «قسّمه الأول» → /tools/split/?parts=100\" $L" "after: $d keeps 100 MB with «قسّمه الأول»"; done
  check 'grep -q "compress 123 MB run.*تمت العملية بنجاح" $L' "after: computer really compresses 123 MB"
  rm -rf lg/files
  ;;
large)
  # Large files (step.txt: "large <after url> [before url]"): limit line, «قسّمه الأول» with the same file,
  # split by size, each part back to compress. Before = production unless given.
  A="$(head -1 step.txt | awk '{print $2}')"; P="$(head -1 step.txt | awk '{print $3}')"; P="${P:-$SITE}"
  pip install pillow numpy >/dev/null 2>&1
  (cd lg && python3 mk.py) || echo "FAIL | fixtures"
  ln -sfn ../node_modules lg/node_modules
  mkdir -p out/lg
  for pair in "before $P" "after $A"; do set -- $pair
    LG_FILES=lg/files/ LG_SHOTS=out/lg/ node lg/flow.mjs "$2" "$1" > out/lg/$1.log 2>&1 || { echo "INFO | $1 run stopped:"; grep -v '^INFO' out/lg/$1.log | head -8; }
    grep -E '^(PASS|FAIL|INFO)' out/lg/$1.log
  done
  L=out/lg/after.log
  check 'grep -q "limit line: لحد 100 ميجا" $L' "after: compress shows the limit before choosing"
  check 'grep -q "button: قسّمه الأول → /tools/split/?parts=100&from=compress" $L' "after: 123 MB gives one «قسّمه الأول» button"
  check 'grep -q "on split:.*file shown.*\"bySize\":true" $L' "after: split opens with the same file, by size ticked"
  check 'grep -q "split result in.*جزأين" $L' "after: split into parts under the limit"
  check 'grep -q "compress part in.*تمت العملية بنجاح" $L' "after: a part goes back to compress and succeeds"
  check 'grep -q "180 MB on compress:.*200 dpi" $L' "after: 184 MB gets the way out, not a dead end"
  rm -rf lg/files
  ;;
site34)
  n=$(curl -s "$SITE/tools/pdf-to-excel/" | grep -c 'طلعت ٥ صح'); check '[ "$n" -gt 0 ]' "pdf-to-excel page says the 5 is fixed ($n)"
  n=$(curl -s "$SITE/blog/pdf-to-excel-tables/" | grep -c 'Fit to page'); check '[ "$n" -gt 0 ]' "tables article explains the balance column ($n)"
  n=$(curl -s "$SITE/blog/arabic-numbers-pdf-conversion/" | grep -c 'صلّحنا ده'); check '[ "$n" -gt 0 ]' "numbers article says the digits are fixed ($n)"
  ;;
esac
} > report.txt 2>&1
cat report.txt
