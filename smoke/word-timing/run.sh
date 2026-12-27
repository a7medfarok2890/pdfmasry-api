#!/usr/bin/env bash
# Times /api/pdf-to-word on production. "test" = marked as a test (free engine, no Document AI page);
# "visitor" = like a visitor (Document AI, a few cents). Prints status, seconds, engine, reason, pages, size.
set -u
API=https://pdfmasry-api-production.up.railway.app
python3 - <<'PY'
import fitz
src = fitz.open('09-arabic-report-4p.pdf')
for n in (16, 32, 64):
    out = fitz.open()
    while len(out) < n: out.insert_pdf(src)
    out.save(f'text-{n}p.pdf', garbage=4, deflate=True)
PY
{
echo "== docai usage (last days)"; curl -s $API/api/docai-usage; echo
row() { # mode file
  local hdr=(); [ "$1" = test ] && hdr=(-H 'X-Pdfmasry-Test: 1')
  local pages=$(python3 -c "import fitz,sys;print(len(fitz.open(sys.argv[1])))" "$2")
  local size=$(du -k "$2" | cut -f1)
  local out=$(curl -s -o resp.json -w '%{http_code} %{time_total}' "${hdr[@]}" -F "file=@$2" $API/api/pdf-to-word)
  local info=$(python3 -c 'import json;d=json.load(open("resp.json"));print(d.get("engine"),d.get("fallback_reason"),(d.get("detail") or "")[:80])' 2>/dev/null)
  printf "%-8s %-32s %3sp %6sKB  -> %s  %s\n" "$1" "$2" "$pages" "$size" "$out" "$info"
}
echo "== free engine (marked as tests)"
for f in 04-english-word.pdf 09-arabic-report-4p.pdf 03-arabic-report-tables.pdf 10-scanned-english-table.pdf 16-page-scan.pdf text-16p.pdf text-32p.pdf text-64p.pdf; do row test $f; done
echo "== like a visitor (Document AI for ≤15 pages; >15 pages go to the free engine anyway)"
for f in 09-arabic-report-4p.pdf 10-scanned-english-table.pdf text-16p.pdf text-32p.pdf; do row visitor $f; done
} > report.txt 2>&1
cat report.txt
