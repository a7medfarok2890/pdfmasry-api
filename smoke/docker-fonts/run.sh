#!/usr/bin/env bash
# Build the API image from a branch, run it, convert Word files, report fonts.
set -u
REF="$(cat ref.txt)"
{
echo "== image from $REF"
docker run -d --name api -p 8000:8000 -e PORT=8000 api:test >/dev/null
for i in $(seq 1 60); do curl -sf localhost:8000/health >/dev/null && break; sleep 2; done
echo "health: $(curl -s localhost:8000/health)"
echo "base: $(docker run --rm --entrypoint sh api:test -c '. /etc/os-release; echo $PRETTY_NAME; soffice --version 2>/dev/null | head -1')"
echo "fc-match: $(docker run --rm --entrypoint sh api:test -c 'for f in "Simplified Arabic" "Traditional Arabic" Arial Cairo; do printf "%s -> %s | " "$f" "$(fc-match "$f")"; done')"
for f in report-arial report-simplified report-traditional report-cairo; do
  url=$(curl -s -F "file=@$f.docx" localhost:8000/api/word-to-pdf | python3 -c 'import sys,json;print(json.load(sys.stdin).get("download_url",""))')
  curl -s -o out/$f.pdf "localhost:8000$url"
  echo "$f: $(pdfinfo out/$f.pdf 2>/dev/null | grep -E '^Pages' | tr -s ' ') | $(pdffonts out/$f.pdf 2>/dev/null | tail -n +3 | awk '{print $1"("$2")"}' | sed 's/^[A-Z]*+//' | sort -u | tr '\n' ' ')"
  pdftoppm -r 60 -png -singlefile out/$f.pdf out/$f
done
docker logs api 2>&1 | tail -5
} > report.txt 2>&1
cat report.txt
