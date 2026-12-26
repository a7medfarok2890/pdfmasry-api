#!/usr/bin/env bash
# ref.txt: <tag> <base url>. Mobile Lighthouse, 3 runs per page, median per category.
set -u
read -r TAG BASE < ref.txt
mkdir -p out/$TAG
for p in id-card-a4 compress-image compress pdf-to-word hijri-date-converter; do
  for n in 1 2 3; do
    npx lighthouse "$BASE/tools/$p/" --quiet --chrome-flags="--headless=new --no-sandbox" \
      --only-categories=performance,accessibility,seo,best-practices --output=json --output-path="out/$TAG/$p-$n.json" >/dev/null 2>&1 || echo "run failed $p $n"
  done
done
node -e '
const fs=require("fs"),tag=process.argv[1],dir="out/"+tag;const rows=[];
for(const p of ["id-card-a4","compress-image","compress","pdf-to-word","hijri-date-converter"]){
  const runs=[1,2,3].map(n=>{try{return JSON.parse(fs.readFileSync(`${dir}/${p}-${n}.json`))}catch{return null}}).filter(Boolean);
  const med=(f)=>{const v=runs.map(f).filter(x=>x!=null).sort((a,b)=>a-b);return v.length?v[Math.floor(v.length/2)]:null};
  rows.push({page:p,runs:runs.length,perf:med(r=>Math.round(r.categories.performance.score*100)),a11y:med(r=>Math.round(r.categories.accessibility.score*100)),seo:med(r=>Math.round(r.categories.seo.score*100)),bp:med(r=>Math.round(r.categories["best-practices"].score*100)),lcp_s:med(r=>+(r.audits["largest-contentful-paint"].numericValue/1000).toFixed(2)),cls:med(r=>+r.audits["cumulative-layout-shift"].numericValue.toFixed(3)),tbt_ms:med(r=>Math.round(r.audits["total-blocking-time"].numericValue))});
}
fs.writeFileSync(dir+"/summary.json",JSON.stringify(rows,null,1));console.table(rows);
for(const p of ["id-card-a4","compress-image","compress","pdf-to-word","hijri-date-converter"]) for(const n of [1,2,3]) try{fs.unlinkSync(`${dir}/${p}-${n}.json`)}catch{}
' "$TAG"
