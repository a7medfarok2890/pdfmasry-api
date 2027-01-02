#!/usr/bin/env bash
# Word to PDF before/after: the same files against production (before) and the branch's image (after).
set -u
REF="$(cat ref.txt)"
PROD=https://pdfmasry-api-production.up.railway.app
mkdir -p out
pip install python-docx pillow numpy >/dev/null 2>&1
python3 big.py files || echo "FAIL | big fixtures"
docker run -d --name api -p 8000:8000 -e PORT=8000 api:test >/dev/null
for i in $(seq 1 60); do curl -sf localhost:8000/health >/dev/null && break; sleep 2; done
one() { # target base file
  local t=$1 base=$2 f=$3 n; n=$(basename "$f")
  local extra=(); [ "$t" = before ] && extra=(-H 'X-Pdfmasry-Test: 1')
  local res; res=$(curl -s -o out/resp.json -w '%{http_code} %{time_total}' --max-time 90 "${extra[@]}" -F "file=@$f" "$base/api/word-to-pdf")
  local detail url pages="" fonts=""
  detail=$(python3 -c "import json
try: d=json.load(open('out/resp.json')); print((d.get('detail') or 'ok')[:70])
except Exception: print('not json')")
  url=$(python3 -c "import json
try: print(json.load(open('out/resp.json')).get('download_url') or '')
except Exception: print('')")
  if [ -n "$url" ]; then
    curl -s -o "out/$t-${n%.*}.pdf" "$base$url"
    pages=$(pdfinfo "out/$t-${n%.*}.pdf" 2>/dev/null | awk '/^Pages:/{print $2}')
    fonts=$(pdffonts "out/$t-${n%.*}.pdf" 2>/dev/null | tail -n +3 | awk '{print $1}' | sed 's/^[A-Z]*+//' | sort -u | tr '\n' ' ')
    [ "$t" = after ] && pdftoppm -r 50 -png -singlefile "out/$t-${n%.*}.pdf" "out/$t-${n%.*}" 2>/dev/null
    [ "$t" = before ] && rm -f "out/$t-${n%.*}.pdf"
  fi
  echo "ROW | $t | $n | $(stat -c %s "$f") | $res | $detail | pages=$pages | fonts=$fonts"
}
{
echo "== after = image from $REF, before = production"
for f in files/*; do one after http://localhost:8000 "$f"; done
for f in files/*; do one before "$PROD" "$f"; sleep 4; done
docker logs api 2>&1 | grep -iE "failed|error|warn" | tail -8
} > report.txt 2>&1
rm -f out/resp.json out/after-15-* out/after-16-*
cat report.txt
