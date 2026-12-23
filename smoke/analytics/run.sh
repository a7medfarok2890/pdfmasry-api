#!/usr/bin/env bash
# The real API image against a real Postgres: counts, keeps no IP, survives a restart.
set -u
PASS=0; FAIL=0
pass() { echo "PASS | $1"; PASS=$((PASS+1)); }
fail() { echo "FAIL | $1"; FAIL=$((FAIL+1)); }
check() { if eval "$1"; then pass "$2"; else fail "$2"; fi; }
DB=postgresql://postgres:ci-only@127.0.0.1:5432/railway
PW="ci-$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')"
start() { docker run -d --name api --network host -e PORT=8000 -e DATABASE_URL=$DB -e STATS_PASSWORD="$PW" api:test >/dev/null
  for i in $(seq 1 60); do curl -sf localhost:8000/health >/dev/null && return 0; sleep 2; done; return 1; }
UA='Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36'
hit() { curl -s -o /dev/null -w '%{http_code}' -X POST localhost:8000/api/hit -H "origin: $1" -H "user-agent: $2" -H "x-real-ip: $3" -H 'content-type: text/plain' --data "$4"; }
{
start; check '[ $? = 0 ]' "image starts with DATABASE_URL set"
check 'docker exec api python -c "import os;assert os.path.getsize(\"/app/geo/dbip-country.mmdb\")>5e6"' "DB-IP country database is in the image"
check 'docker logs api 2>&1 | grep -q "analytics: on (postgres storage)"' "counter uses Postgres"
check 'curl -s localhost:8000/health | grep -q "\"analytics\":\"postgres\""' "/health says analytics: postgres"
c=$(hit https://pdfmasry.com "$UA" 41.33.187.204 '{"t":"pageview","p":"/tools/id-card-a4/","r":"l.facebook.com","us":"facebook","uc":"idcard_eg"}'); check '[ "$c" = 204 ]' "beacon answers 204"
hit https://pdfmasry.com "$UA" 41.33.187.204 '{"t":"tool_success","p":"/tools/id-card-a4/","tool":"id-card-a4"}' >/dev/null
hit https://pdfmasry.com "$UA" 2.88.14.9 '{"t":"pageview","p":"/tools/hijri-converter/","us":"facebook","uc":"hijri_sa"}' >/dev/null
hit https://deploy-preview-38--pdfmasry-staging.netlify.app "$UA" 41.33.1.1 '{"t":"pageview","p":"/"}' >/dev/null
hit https://pdfmasry.com "Mozilla/5.0 (compatible; Googlebot/2.1)" 41.33.1.2 '{"t":"pageview","p":"/"}' >/dev/null
rows=$(docker run --rm --network host postgres:16 psql $DB -tAc "select type||','||country||','||device||','||utm_campaign from events order by ts")
echo "INFO | stored: $(echo $rows)"
check '[ "$(echo "$rows" | wc -l)" = 3 ]' "3 events stored (preview and bot left out)"
check 'echo "$rows" | grep -q "pageview,EG,mobile,idcard_eg" && echo "$rows" | grep -q "pageview,SA,mobile,hijri_sa"' "country EG/SA from the image's own database"
dump=$(docker run --rm --network host postgres:16 pg_dump $DB)
check '! echo "$dump" | grep -q "41.33.187.204\|2.88.14.9"' "no IP anywhere in the database dump"
check '! docker logs api 2>&1 | grep -q "41.33.187.204\|2.88.14.9\|/api/hit"' "no IP and no beacon line in the container logs"
c=$(curl -s -o /dev/null -w '%{http_code}' localhost:8000/stats/api/summary); check '[ "$c" = 401 ]' "summary refused without a session ($c)"
c=$(curl -s -o /dev/null -w '%{http_code}' -X POST localhost:8000/stats/login -d password=wrong); check '[ "$c" = 401 ]' "wrong password refused ($c)"
curl -s -c jar -o /dev/null -X POST localhost:8000/stats/login --data-urlencode "password=$PW"
check 'grep -q pm_stats jar' "right password gives a session cookie"
docker stop api >/dev/null; docker rm api >/dev/null; start
check '[ $? = 0 ]' "container restarted (as a redeploy would)"
sum=$(curl -s -b jar "localhost:8000/stats/api/summary?range=today")
echo "INFO | after restart: $(echo "$sum" | python3 -c 'import json,sys;d=json.load(sys.stdin);print(d["totals"], d["campaigns"], d["countries"], "persistent", d["persistent_storage"])')"
check 'echo "$sum" | python3 -c "import json,sys;d=json.load(sys.stdin);assert d[\"totals\"][\"visitors\"]==2 and d[\"totals\"][\"tool_success\"]==1 and d[\"persistent_storage\"]"' "numbers survive the restart, session still valid"
page=$(curl -s -b jar localhost:8000/stats); check 'echo "$page" | grep -q k-visitors' "dashboard opens with the session"
docker stop api >/dev/null
echo "== $PASS passed, $FAIL failed"
} > report.txt 2>&1
cat report.txt
