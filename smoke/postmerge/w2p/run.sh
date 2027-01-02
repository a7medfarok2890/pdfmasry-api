# Word to PDF on the production API, one request every 5 s (under the 20/minute limit). Direct API calls: no /stats event.
API=https://pdfmasry-api-production.up.railway.app
mkdir -p out/w2p
pip install python-docx pillow numpy >/dev/null 2>&1
python3 w2p/big.py w2p/files || echo "FAIL | big fixtures"
for f in w2p/files/*; do
  n=$(basename "$f")
  code=$(curl -s -o out/w2p/resp.json -w '%{http_code} %{time_total} %{size_upload}' --max-time 90 -H 'X-Pdfmasry-Test: 1' -F "file=@$f" "$API/api/word-to-pdf")
  detail=$(python3 -c "import json,sys
try: d=json.load(open('out/w2p/resp.json')); print(d.get('detail') or d.get('engine') or 'ok')
except Exception: print(open('out/w2p/resp.json',errors='replace').read()[:80].replace(chr(10),' '))")
  info=""
  url=$(python3 -c "import json
try: print(json.load(open('out/w2p/resp.json')).get('download_url') or '')
except Exception: print('')")
  if [ -n "$url" ]; then
    curl -s -o "out/w2p/${n%.*}.pdf" "$API$url"
    pages=$(pdfinfo "out/w2p/${n%.*}.pdf" 2>/dev/null | awk '/^Pages:/{print $2}')
    fonts=$(pdffonts "out/w2p/${n%.*}.pdf" 2>/dev/null | tail -n +3 | awk '{print $1}' | sed 's/^[A-Z]*+//' | sort -u | tr '\n' ',' )
    txt=$(pdftotext -l 1 "out/w2p/${n%.*}.pdf" - 2>/dev/null | tr '\n' ' ' | cut -c1-70)
    pdftoppm -r 40 -png -f 1 -l 1 "out/w2p/${n%.*}.pdf" "out/w2p/${n%.*}" 2>/dev/null
    info="pages=$pages fonts=$fonts text=$txt"
  fi
  echo "INFO | w2p | $n | $(stat -c %s "$f") bytes | http+time+up: $code | $detail | $info"
  sleep 5
done
rm -f out/w2p/resp.json w2p/files/15-* w2p/files/16-*
