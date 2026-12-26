"""Document AI usage per day, from Cloud Monitoring, with the API's own service account.

Prints and saves totals only: no secret, no project id, no processor id, no
service-account e-mail (credentials appear as a short hash).
"""
import datetime as dt, hashlib, json, os, sys
from google.oauth2 import service_account
from google.auth.transport.requests import AuthorizedSession

missing = [n for n in ("GOOGLE_APPLICATION_CREDENTIALS_JSON", "GOOGLE_CLOUD_PROJECT_ID", "GOOGLE_CLOUD_LOCATION", "GOOGLE_DOCAI_FORM_PROCESSOR_ID") if not os.environ.get(n)]
if missing:
    print("missing secrets (names only):", missing); sys.exit(1)
info = json.loads(os.environ["GOOGLE_APPLICATION_CREDENTIALS_JSON"])
creds = service_account.Credentials.from_service_account_info(info, scopes=["https://www.googleapis.com/auth/cloud-platform"])
s = AuthorizedSession(creds)
P = os.environ["GOOGLE_CLOUD_PROJECT_ID"]; LOC = os.environ["GOOGLE_CLOUD_LOCATION"]; FORM = os.environ.get("GOOGLE_DOCAI_FORM_PROCESSOR_ID", "")
out = {"generated": dt.datetime.utcnow().isoformat() + "Z", "errors": []}
short = lambda v: hashlib.sha256(v.encode()).hexdigest()[:6] if v else "-"

end = dt.datetime(2026, 12, 27, tzinfo=dt.timezone.utc)
start = dt.datetime(2026, 10, 1, tzinfo=dt.timezone.utc)

def series(filt, group, aligner="ALIGN_SUM"):
    params = {
        "filter": filt,
        "interval.startTime": start.isoformat().replace("+00:00", "Z"),
        "interval.endTime": end.isoformat().replace("+00:00", "Z"),
        "aggregation.alignmentPeriod": "86400s",
        "aggregation.perSeriesAligner": aligner,
        "aggregation.crossSeriesReducer": "REDUCE_SUM",
        "aggregation.groupByFields": group,
        "pageSize": 1000,
    }
    rows, token = [], None
    while True:
        if token: params["pageToken"] = token
        r = s.get(f"https://monitoring.googleapis.com/v3/projects/{P}/timeSeries", params=params)
        if r.status_code != 200:
            out["errors"].append({"query": filt.split('"')[1], "status": r.status_code, "message": r.json().get("error", {}).get("message", "")[:200].replace(P, "<project>")})
            return rows
        j = r.json()
        for ts in j.get("timeSeries", []):
            labels = {**ts.get("metric", {}).get("labels", {}), **ts.get("resource", {}).get("labels", {})}
            for pt in ts.get("points", []):
                v = pt["value"]; val = float(v.get("int64Value", v.get("doubleValue", 0)))
                day = pt["interval"]["endTime"][:10]
                rows.append({"day": day, "labels": labels, "value": val})
        token = j.get("nextPageToken")
        if not token: return rows

# 1. API calls by method, response class and credential
req = series('metric.type="serviceruntime.googleapis.com/api/request_count" AND resource.type="consumed_api" AND resource.label.service="documentai.googleapis.com"',
             ["resource.label.method", "metric.label.response_code_class", "resource.label.credential_id"])
out["requests"] = [{"day": r["day"], "method": r["labels"].get("method", "").split(".")[-1], "code": r["labels"].get("response_code_class"),
                    "cred": short(r["labels"].get("credential_id", "")), "n": r["value"]} for r in req]
# 2. Quota usage (pages) by quota metric
q = series('metric.type="serviceruntime.googleapis.com/quota/rate/net_usage" AND resource.type="consumer_quota" AND resource.label.service="documentai.googleapis.com"',
           ["metric.label.quota_metric"])
out["quota"] = [{"day": r["day"], "metric": r["labels"].get("quota_metric"), "n": r["value"]} for r in q]

# 3. Processors: type and version only
r = s.get(f"https://{LOC}-documentai.googleapis.com/v1/projects/{P}/locations/{LOC}/processors")
if r.status_code == 200:
    out["processors"] = [{"type": p.get("type"), "state": p.get("state"), "is_form_secret": p.get("name", "").endswith("/" + FORM) if FORM else None,
                          "default_version": (p.get("defaultProcessorVersion") or "").split("/")[-1], "created": p.get("createTime", "")[:10]}
                         for p in r.json().get("processors", [])]
else:
    out["errors"].append({"query": "processors.list", "status": r.status_code, "message": r.json().get("error", {}).get("message", "")[:200].replace(P, "<project>")})

json.dump(out, open(os.path.join(os.path.dirname(__file__), "usage.json"), "w"), indent=1)
# summary to the log
from collections import defaultdict
by = defaultdict(float)
for x in out["requests"]: by[(x["day"][:7], x["method"], x["code"], x["cred"])] += x["n"]
for k in sorted(by): print("requests", *k, int(by[k]))
qb = defaultdict(float)
for x in out["quota"]: qb[(x["day"][:7], x["metric"])] += x["n"]
for k in sorted(qb): print("quota", *k, int(qb[k]))
print("processors", out.get("processors")); print("errors", out["errors"])
