#!/usr/bin/env bash
# ref.txt: <tag> <base url> [pages, comma separated] [mobile|desktop]. 3 runs per page, median per category.
set -u
read -r TAG BASE PAGES PRESET < ref.txt
PAGES=${PAGES:-tools/id-card-a4/,tools/compress-image/,tools/compress/,tools/pdf-to-word/,tools/hijri-date-converter/}
PRESET=${PRESET:-mobile}
FLAGS=""; [ "$PRESET" = desktop ] && FLAGS="--preset=desktop"
mkdir -p out/$TAG
IFS=, read -ra LIST <<< "$PAGES"
for p in "${LIST[@]}"; do
  slug=$(echo "${p:-home}" | tr '/' '_' | sed 's/_$//'); [ -z "$slug" ] && slug=home
  for n in 1 2 3; do
    npx lighthouse "$BASE/$p" --quiet $FLAGS --chrome-flags="--headless=new --no-sandbox" \
      --only-categories=performance,accessibility,seo,best-practices --output=json --output-path="out/$TAG/$slug-$n.json" >/dev/null 2>&1 || echo "run failed $p $n"
  done
done
KEEP_ONE=1 node -e '
const fs=require("fs"),tag=process.argv[1],dir="out/"+tag;const rows=[];
const files=fs.readdirSync(dir).filter(f=>/-\d\.json$/.test(f));
const slugs=[...new Set(files.map(f=>f.replace(/-\d\.json$/,"")))];
for(const s of slugs){
  const runs=[1,2,3].map(n=>{try{return JSON.parse(fs.readFileSync(`${dir}/${s}-${n}.json`))}catch{return null}}).filter(Boolean);
  const med=(f)=>{const v=runs.map(f).filter(x=>x!=null).sort((a,b)=>a-b);return v.length?v[Math.floor(v.length/2)]:null};
  const imgs=(r)=>(r.audits["network-requests"]?.details?.items||[]).filter(i=>i.resourceType==="Image");
  const hero=(r)=>imgs(r).filter(i=>/images\/hero\//.test(i.url)).map(i=>i.url.split("/").pop()+":"+Math.round((i.transferSize||0)/1024)+"KB").join(" ");
  rows.push({page:s,runs:runs.length,perf:med(r=>Math.round(r.categories.performance.score*100)),a11y:med(r=>Math.round(r.categories.accessibility.score*100)),seo:med(r=>Math.round(r.categories.seo.score*100)),bp:med(r=>Math.round(r.categories["best-practices"].score*100)),lcp_s:med(r=>+(r.audits["largest-contentful-paint"].numericValue/1000).toFixed(2)),cls:med(r=>+r.audits["cumulative-layout-shift"].numericValue.toFixed(3)),tbt_ms:med(r=>Math.round(r.audits["total-blocking-time"].numericValue)),img_kb:med(r=>Math.round(imgs(r).reduce((a,i)=>a+(i.transferSize||0),0)/1024)),hero:runs[0]?hero(runs[0]):"",lcp_el:runs[0]?.audits["largest-contentful-paint-element"]?.details?.items?.[0]?.items?.[0]?.node?.snippet?.slice(0,90)||"",
    shifts:runs.map(r=>(r.audits["layout-shifts"]?.details?.items||[]).slice(0,3).map(i=>(i.score||0).toFixed(3)+" "+(i.node?.snippet||"").slice(0,110)+" | "+(i.node?.selector||"").slice(0,80))),
    bp_fail:runs.map(r=>r.categories["best-practices"].auditRefs.filter(a=>a.weight>0&&r.audits[a.id].score!==null&&r.audits[a.id].score<1).map(a=>a.id+": "+JSON.stringify((r.audits[a.id].details?.items||[]).slice(0,2).map(i=>i.description||i.url||i.source||"")).slice(0,220)))});
}
fs.writeFileSync(dir+"/summary.json",JSON.stringify(rows,null,1));console.table(rows);
for(const f of files){ if(process.env.KEEP_ONE && f.endsWith("-2.json")){ const r=JSON.parse(fs.readFileSync(`${dir}/${f}`)); fs.writeFileSync(`${dir}/${f.replace(".json",".shifts.json")}`, JSON.stringify({shifts:r.audits["layout-shifts"], cls:r.audits["cumulative-layout-shift"], filmstrip:(r.audits["screenshot-thumbnails"]?.details?.items||[]).map(i=>({t:i.timing,data:i.data}))})); } fs.unlinkSync(`${dir}/${f}`); }
' "$TAG"
