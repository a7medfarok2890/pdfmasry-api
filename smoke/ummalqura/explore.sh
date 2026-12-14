#!/usr/bin/env bash
# Look at the official Umm al-Qura calendar site (KACST) to find its date converter.
set -u
mkdir -p out
for u in "https://www.ummulqura.org.sa/" "https://www.ummulqura.org.sa/Index.aspx" "https://ummulqura.org.sa/"; do
  f="out/$(echo "$u" | tr -c 'a-zA-Z0-9' '_').html"
  code=$(curl -sSL -A "Mozilla/5.0" -m 40 -o "$f" -w '%{http_code} %{url_effective}' "$u" || echo fail)
  echo "$u -> $code ($(wc -c < "$f" 2>/dev/null) bytes)"
done
echo "== links"
cat out/*.html 2>/dev/null | grep -oiE 'href="[^"]+"' | sort -u | head -80
echo "== forms / inputs"
cat out/*.html 2>/dev/null | grep -oiE '<(form|input|select)[^>]*>' | sort -u | head -60
