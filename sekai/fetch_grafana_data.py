#!/usr/bin/env python3
"""
从 Grafana 拉取客户性能数据 → 脱敏 → 输出 JSON
环境变量: GRAFANA_USERNAME, GRAFANA_PASSWORD, GRAFANA_CUSTOMER_ID
"""
import json, os, sys, argparse
from datetime import datetime, timezone
from pathlib import Path
try:
    import requests
except ImportError:
    sys.exit("pip install requests")

GRAFANA_BASE = "https://grafana.bigmodel.cn"
DS_UID = "ef724eb2-55a7-4805-a773-a4baeb2e3b6e"
TABLE = "platform.view_platform_monitor_prod_rt"
OUTPUT_DIR = Path(__file__).parent / "data"

def login(username, password):
    s = requests.Session()
    r = s.post(f"{GRAFANA_BASE}/login", json={"user": username, "password": password})
    r.raise_for_status()
    return s

def query_clickhouse(session, sql):
    payload = {
        "queries": [{
            "database": "platform",
            "datasource": {"type": "vertamedia-clickhouse-datasource", "uid": DS_UID},
            "dateTimeColDataType": "create_time",
            "dateTimeType": "DATETIME",
            "extrapolate": True,
            "format": "table",
            "intervalFactor": 1,
            "query": sql,
            "rawQuery": True,
            "refId": "A",
            "round": "0s",
            "table": TABLE,
            "skip_comments": True,
        }],
        "from": "now-24h", "to": "now",
    }
    r = session.post(f"{GRAFANA_BASE}/api/ds/query", json=payload)
    r.raise_for_status()
    return r.json()

def frames_to_records(data):
    frames = data.get("results", {}).get("A", {}).get("frames", [])
    if not frames:
        return []
    columns = [f["schema"]["name"] for f in frames]
    rows_count = len(frames[0]["data"]["values"][0])
    return [{col: frame["data"]["values"][0][i] for col, frame in zip(columns, frames)} for i in range(rows_count)]

def fetch_performance_summary(session, customer_id, hours):
    sql = f"""SELECT model_name, count() as total,
    round(countIf(toString(code)='200')/count()*100, 1) as success_rate,
    round(avg(toUInt32OrZero(sse_first_use_time))/1000, 2) as ttft_avg_s,
    round(quantile(0.99)(toUInt32OrZero(sse_first_use_time))/1000, 2) as ttft_p99_s,
    round(avg(decode_speed), 0) as avg_decode_speed,
    round(avg(toUInt32OrZero(request_use_time))/1000, 0) as avg_latency_s
FROM {TABLE}
WHERE create_time >= toDateTime(now() - {hours}*3600) AND customer = '{customer_id}'
GROUP BY model_name ORDER BY total desc"""
    return frames_to_records(query_clickhouse(session, sql))

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=int, default=24)
    parser.add_argument("--customer", default=os.environ.get("GRAFANA_CUSTOMER_ID", ""))
    parser.add_argument("--output", default=str(OUTPUT_DIR))
    args = parser.parse_args()
    username = os.environ.get("GRAFANA_USERNAME", "")
    password = os.environ.get("GRAFANA_PASSWORD", "")
    if not all([username, password, args.customer]):
        sys.exit("Need GRAFANA_USERNAME, GRAFANA_PASSWORD, GRAFANA_CUSTOMER_ID")
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    print("Logging in Grafana...")
    session = login(username, password)
    print("Login OK")
    print(f"Fetching performance (customer={args.customer}, hours={args.hours})...")
    summary = fetch_performance_summary(session, args.customer, args.hours)
    print(f"  {len(summary)} records")
    (out / "performance_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    metadata = {"updated_at": datetime.now(timezone.utc).isoformat(), "customer_id": args.customer, "hours": args.hours, "models": len(summary)}
    (out / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2))
    print(f"Done! Output: {out}/")
    for f in sorted(out.glob("*.json")):
        print(f"  {f.name}: {f.stat().st_size} bytes")

if __name__ == "__main__":
    main()
