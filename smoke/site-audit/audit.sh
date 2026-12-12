#!/usr/bin/env bash
# Lighthouse (mobile, 3 runs, median by performance) + screenshots for one site build.
set -uo pipefail
BASE="$1"; LABEL="$2"
OUT="smoke/site-audit/out/$LABEL"; mkdir -p "$OUT"
PAGES="/ /tools/merge/ /blog/arabic-reversed-text-fix/"
summary=""
for p in $PAGES; do
  name=$(echo "$p" | sed 's#/#_#g; s#^_##; s#_$##'); name=${name:-home}
  for i in 1 2 3; do
    npx -y lighthouse@12.2.1 "$BASE$p" --quiet --output=json --output-path="/tmp/$name-$i.json" \
      --only-categories=performance,accessibility,best-practices,seo \
      --chrome-flags="--headless=new --no-sandbox" >/dev/null 2>&1 || true
  done
  line=$(python3 - "$name" <<'PY'
import json, sys, glob, statistics
name = sys.argv[1]
runs = []
for f in sorted(glob.glob(f"/tmp/{name}-*.json")):
    try:
        d = json.load(open(f)); c = d["categories"]; a = d["audits"]
        runs.append({k: round((c[k]["score"] or 0) * 100) for k in ("performance", "accessibility", "best-practices", "seo")}
                    | {"LCP": a["largest-contentful-paint"]["displayValue"], "TBT": a["total-blocking-time"]["displayValue"],
                       "CLS": a["cumulative-layout-shift"]["displayValue"], "bytes": a["total-byte-weight"]["numericValue"]})
    except Exception as e:
        pass
runs.sort(key=lambda r: r["performance"])
m = runs[len(runs) // 2] if runs else {}
print(f"{name}: runs={len(runs)} perf={m.get('performance')} a11y={m.get('accessibility')} bp={m.get('best-practices')} seo={m.get('seo')} LCP={m.get('LCP')} TBT={m.get('TBT')} CLS={m.get('CLS')} KB={round(m.get('bytes', 0)/1024)}")
PY
)
  summary="$summary$line%0A"
  echo "$line"
done
node smoke/site-audit/shots.cjs "$BASE" "$OUT"
echo "::notice title=Site audit ($LABEL)::$summary"
echo -e "${summary//%0A/\\n}" > "$OUT/lighthouse.txt"
