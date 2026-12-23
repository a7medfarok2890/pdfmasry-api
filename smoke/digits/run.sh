#!/usr/bin/env bash
set -u
T=https://pdfmasry.com
{
echo "== site build from PR #31 is live"
for u in /blog/hijri-gregorian-dates-documents/ /blog/vs-pdf2go/ /tools/rotate/ /images/tools/rotate/tested.webp /images/blog/vs-pdf2go/pdf-to-word-compare.webp; do
  c=$(curl -s -o /dev/null -w '%{http_code}' "$T$u"); echo "$( [ "$c" = 200 ] && echo PASS || echo FAIL ) | $u -> $c"
done
n=$(curl -s "$T/tools/rotate/" | grep -c 'id="rotate-pages"'); echo "$( [ "$n" -gt 0 ] && echo PASS || echo FAIL ) | rotate page field on the live tool page ($n)"
n=$(curl -s "$T/tools/hijri-date-converter/" | grep -c 'hijri-gregorian-dates-documents'); echo "$( [ "$n" -gt 0 ] && echo PASS || echo FAIL ) | converter page links the new article ($n)"
t=$(curl -s "$T/blog/vs-smallpdf/" | grep -oE '[0-9]+ أداة من [0-9]+' | head -1); echo "INFO | vs-smallpdf tool count: $t"
s=$(curl -s "$T/blog/compress-pdf-size/" | grep -oE '[0-9]+ أداة PDF مجانية' | head -1); echo "INFO | start box: $s"
echo "== production tools"
node run.mjs "$T" | grep '^{'
} > report.txt 2>&1
cat report.txt
