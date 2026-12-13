#!/usr/bin/env bash
# Why did TBT and SEO change? One Lighthouse run per site, listing the
# failed SEO audits and the scripts that cost the most main-thread time.
set -uo pipefail
summary=""
for target in "live https://pdfmasry.com/" "preview $1/"; do
  set -- $target
  npx -y lighthouse@12.2.1 "$2" --quiet --output=json --output-path=/tmp/lh.json \
    --only-categories=performance,seo --chrome-flags="--headless=new --no-sandbox" >/dev/null 2>&1
  line=$(python3 - "$1" <<'PY'
import json, sys
d = json.load(open("/tmp/lh.json")); a = d["audits"]
seo_fail = [k for k, v in a.items() if v.get("score") == 0 and k in {r["id"] for r in d["categories"]["seo"]["auditRefs"]}]
boot = sorted(a["bootup-time"]["details"]["items"], key=lambda i: -i.get("scripting", 0))[:5]
tops = "; ".join(f'{i["url"].split("?")[0][-60:]} {round(i.get("scripting", 0))}ms' for i in boot)
reqs = [r["url"] for r in a["network-requests"]["details"]["items"]]
gtag = [u.split("?")[1].split("&")[0] if "?" in u else u for u in reqs if "googletagmanager.com/gtag/js" in u]
fa = sum(1 for u in reqs if "font-awesome" in u or "/fonts/fa/" in u or "webfonts" in u)
print(f'{sys.argv[1]}: TBT={a["total-blocking-time"]["displayValue"]} failed SEO audits={seo_fail} | gtag/js requests={len(gtag)} {gtag} | icon requests={fa} | top scripting: {tops}')
PY
)
  echo "$line"; summary="$summary$line%0A"
done
echo "::notice title=TBT and SEO diagnosis::$summary"
