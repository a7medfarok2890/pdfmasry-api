#!/usr/bin/env bash
# curl every URL in urls.txt on each site in targets.txt (no redirect following for the first
# hop, then following to the end) and check the headers of the sitemap and feed.
set -u
: > report.txt
enc() { python3 -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe="/"))' "$1"; }
while read -r T; do
  [ -z "$T" ] && continue
  for i in $(seq 1 40); do code=$(curl -s -o /dev/null -w '%{http_code}' "$T/tools/merge/"); [ "$code" = 200 ] && break; sleep 15; done
  {
    echo "## $T"
    echo "| الرابط القديم | يروح لـ | الكود | عدد الخطوات | الكود النهائي | الصفحة النهائية |"
    echo "|---|---|---|---|---|---|"
    while read -r u; do
      [ -z "$u" ] && continue
      e=$(enc "$u")
      first=$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' "$T$e")
      code=${first%% *}; loc=${first#* }; loc=${loc#"$T"}; [ "$loc" = "$code" ] && loc=""
      fin=$(curl -sL -o /dev/null -w '%{http_code} %{num_redirects} %{url_effective}' "$T$e")
      fcode=$(echo "$fin" | cut -d' ' -f1); hops=$(echo "$fin" | cut -d' ' -f2); furl=$(echo "$fin" | cut -d' ' -f3-); furl=${furl#"$T"}
      echo "| $u | $(python3 -c 'import sys,urllib.parse;print(urllib.parse.unquote(sys.argv[1]))' "${loc:-—}") | $code | $hops | $fcode | $(python3 -c 'import sys,urllib.parse;print(urllib.parse.unquote(sys.argv[1]))' "$furl") |"
    done < urls.txt
    echo
    echo "### Headers"
    for p in /sitemap-index.xml /sitemap-0.xml /rss.xml /tools/merge/; do
      h=$(curl -sI "$T$p" | tr -d '\r' | grep -i '^x-robots-tag' || echo 'X-Robots-Tag: (none)')
      echo "- $p → $h"
    done
    nf=$(curl -s "$T/this-page-does-not-exist/" | grep -c 'name="q"')
    echo "- 404 page has the search box: $nf"
    echo
  } >> report.txt
done < targets.txt
cat report.txt
