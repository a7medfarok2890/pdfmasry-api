#!/usr/bin/env bash
# Each row: tool file expected-status expected-token(or -) [test-mark]
set -u
mkdir -p out; : > out/api.tsv; fail=0
row() {
  tool=$1 f=$2 want=$3 tok=$4 mark=${5:-}
  hdr=(); [ -n "$mark" ] && hdr=(-H "X-Pdfmasry-Test: 1")
  code=$(curl -s -o out/body.json -w "%{http_code}" "${hdr[@]}" -F "file=@files/$f" "localhost:8000/api/$tool")
  detail=$(python3 -c 'import json;d=json.load(open("out/body.json"));print(d.get("detail") or ("engine="+str(d.get("engine"))+" fallback="+str(d.get("fallback_reason"))))' 2>/dev/null)
  ok=PASS
  [ "$code" = "$want" ] || ok=FAIL
  [ "$tok" = "-" ] || [[ "$detail" == *"($tok)"* ]] || ok=FAIL
  [ $ok = FAIL ] && fail=1
  printf "%s\t%s\t%s%s\t%s (want %s)\t%s\n" "$ok" "$tool" "$f" "${mark:+ +test}" "$code" "$want" "$detail" | tee -a out/api.tsv
}
row pdf-to-excel 08-arabic-scanned-text.pdf 503 scanned_busy
row pdf-to-excel 10-scanned-english-table.pdf 503 scanned_busy
row pdf-to-excel 08-arabic-scanned-text.pdf 503 scanned_busy test
row pdf-to-excel 16-page-scan.pdf 422 scanned_too_long
row pdf-to-excel 01-english-table.pdf 200 -
row pdf-to-excel 02-arabic-table.pdf 200 -
row pdf-to-word 08-arabic-scanned-text.pdf 200 -
row pdf-to-word 02-arabic-table.pdf 200 -
exit $fail
