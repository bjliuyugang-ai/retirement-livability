#!/usr/bin/env python3
"""One-time targeted audit of nine AMap railway POIs that did not match 12306 codes.

This is deliberately separate from the 110-area production job:
- Only the nine unmatched areas are queried.
- It records raw AMap POI names and types before any alias decision.
- It resolves exact official 12306 station names/codes and reports fuzzy candidates.
- For exact code matches only, it checks G/D/C service on the existing sample dates.
- It never converts a failed or unmatched lookup into zero.
"""
import csv
import datetime as dt
import difflib
import json
import os
import pathlib
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

SOURCE = pathlib.Path("anju/results/pharmacy_1km/latest.json")
OUT = pathlib.Path("anju/results/transport_hsr_v3")
AMAP_KEY = os.environ.get("AMAP_WEB_KEY", "")
AMAP_BASE = "https://restapi.amap.com"
AREAS = [
    "云南·芒市",
    "云南·东川区",
    "云南·大姚县",
    "云南·梁河县",
    "云南·武定县",
    "云南·瑞丽市",
    "云南·红河县",
    "云南·陇川县",
    "四川·宁南县",
]
SERVICE_DATES = ("20261201", "20261205")
AMAP_REQUESTS = 0
RAIL_REQUESTS = 0
AMAP_LIMIT = 27
RAIL_LIMIT = 60
USER_AGENT = "Anju-Second-Stage-Research/1.0 (read-only targeted audit)"
BOARD_CACHE = {}

def http_json(url, headers=None, timeout=25):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read(2_000_000)
    return json.loads(raw.decode("utf-8", "replace"))

def http_text(url, headers=None, timeout=25, attempts=3):
    last_error = None
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, headers=headers or {})
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return response.read(3_000_000).decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError, ssl.SSLError, OSError) as exc:
            last_error = exc
            if attempt + 1 < attempts:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError("HTTP_TEXT_RETRIES_EXHAUSTED_" + type(last_error).__name__)

def normalize_station_name(value):
    s = str(value or "").strip()
    s = re.sub(r"[（(].*?[）)]", "", s)
    s = re.sub(r"(进站口|出站口|检票口|候车室)$", "", s)
    s = re.sub(r"\s+", "", s)
    if s.endswith("站"):
        s = s[:-1]
    return s.strip()

def station_dictionary():
    url = "https://kyfw.12306.cn/otn/resources/js/framework/station_name.js"
    raw = http_text(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Referer": "https://kyfw.12306.cn/otn/czxx/init/",
        },
        timeout=25,
        attempts=3,
    )
    if "=" not in raw:
        raise RuntimeError("12306_STATION_DICTIONARY_BAD_FORMAT")
    payload = raw.split("=", 1)[1].strip().rstrip(";").strip()
    if len(payload) >= 2 and payload[0] in ("'", '"') and payload[-1] == payload[0]:
        payload = payload[1:-1]
    result = {}
    for record in payload.split("@"):
        fields = record.split("|")
        if len(fields) < 3:
            continue
        name, code = fields[1].strip(), fields[2].strip().upper()
        key = normalize_station_name(name)
        if key and re.fullmatch(r"[A-Z0-9]{3}", code):
            result.setdefault(key, {"name": name, "telecode": code})
    if len(result) < 1000:
        raise RuntimeError("12306_STATION_DICTIONARY_INCOMPLETE_" + str(len(result)))
    return result

def amap_pois(location):
    global AMAP_REQUESTS
    if AMAP_REQUESTS >= AMAP_LIMIT:
        raise RuntimeError("AMAP_REQUEST_CAP")
    if not AMAP_KEY:
        raise RuntimeError("AMAP_KEY_MISSING")
    params = {
        "key": AMAP_KEY,
        "output": "json",
        "location": location,
        "radius": "50000",
        "types": "150200",
        "sortrule": "distance",
        "page_size": "25",
        "page_num": "1",
    }
    url = AMAP_BASE + "/v5/place/around?" + urllib.parse.urlencode(params)
    data = None
    last_error = None
    for attempt in range(3):
        if AMAP_REQUESTS >= AMAP_LIMIT:
            raise RuntimeError("AMAP_REQUEST_CAP")
        AMAP_REQUESTS += 1
        try:
            data = http_json(url, headers={"User-Agent": USER_AGENT}, timeout=25)
            break
        except (urllib.error.URLError, TimeoutError, ssl.SSLError, OSError) as exc:
            last_error = exc
            if attempt + 1 < 3:
                time.sleep(2.0 * (attempt + 1))
        finally:
            time.sleep(0.25)
    if data is None:
        raise RuntimeError("AMAP_NETWORK_RETRIES_EXHAUSTED_" + type(last_error).__name__)
    if not isinstance(data, dict) or str(data.get("status")) != "1":
        raise RuntimeError("AMAP_POI_ERROR_" + str((data or {}).get("infocode", "BAD_RESPONSE")))
    pois = data.get("pois") or []
    if not isinstance(pois, list):
        raise RuntimeError("AMAP_POI_BAD_LIST")
    try:
        total = int(data.get("count") or len(pois))
    except (TypeError, ValueError):
        total = len(pois)
    return total, pois

def station_board(telecode, service_date):
    global RAIL_REQUESTS
    cache_key = (telecode, service_date)
    if cache_key in BOARD_CACHE:
        return BOARD_CACHE[cache_key]
    if RAIL_REQUESTS >= RAIL_LIMIT:
        raise RuntimeError("12306_REQUEST_CAP")
    url = (
        "https://mobile.12306.cn/wxxcx/wechat/bigScreen/queryTrainByStation"
        f"?train_start_date={service_date}&train_station_code={urllib.parse.quote(telecode)}"
    )
    RAIL_REQUESTS += 1
    try:
        req = urllib.request.Request(
            url,
            data=b"",
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": "https://www.12306.cn/",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as response:
            body = response.read(2_000_000)
        data = json.loads(body.decode("utf-8", "replace"))
        if data.get("status") is not True or not isinstance(data.get("data"), list):
            result = {
                "state": "API_ERROR",
                "error": str(data.get("errorMsg") or data.get("errorCode") or data.get("status"))[:120],
                "all_count": 0,
                "gdc": [],
            }
        else:
            rows = data["data"]
            gdc = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                code = str(row.get("station_train_code") or "").strip().upper()
                if len(code) > 1 and code[0] in "GDC":
                    gdc.append({
                        "train": code,
                        "origin": str(row.get("start_station_name") or "")[:60],
                        "destination": str(row.get("end_station_name") or "")[:60],
                    })
            result = {"state": "OK", "all_count": len(rows), "gdc": gdc[:12]}
    except urllib.error.HTTPError as exc:
        result = {"state": "API_ERROR", "error": "HTTP_" + str(exc.code), "all_count": 0, "gdc": []}
    except Exception as exc:
        result = {"state": "API_ERROR", "error": type(exc).__name__, "all_count": 0, "gdc": []}
    BOARD_CACHE[cache_key] = result
    time.sleep(1.05)
    return result

def verify_code(telecode):
    first = station_board(telecode, SERVICE_DATES[0])
    if first["state"] != "OK":
        return {"state": first["state"], "dates": [SERVICE_DATES[0]], "error": first.get("error", ""), "trains": []}
    if first["gdc"]:
        return {"state": "CONFIRMED_GDC", "dates": [SERVICE_DATES[0]], "trains": first["gdc"]}
    second = station_board(telecode, SERVICE_DATES[1])
    if second["state"] != "OK":
        return {"state": second["state"], "dates": list(SERVICE_DATES), "error": second.get("error", ""), "trains": []}
    if second["gdc"]:
        return {"state": "CONFIRMED_GDC", "dates": [SERVICE_DATES[1]], "trains": second["gdc"]}
    return {"state": "NO_GDC_ON_SAMPLE_DATES", "dates": list(SERVICE_DATES), "trains": []}

def main():
    if not SOURCE.is_file():
        raise SystemExit("MISSING_110_AREA_GEOCODE_SOURCE")
    source = json.loads(SOURCE.read_text(encoding="utf-8"))
    source_rows = {row.get("area"): row for row in source.get("rows", [])}
    missing = [area for area in AREAS if area not in source_rows]
    if missing:
        raise SystemExit("MISSING_AREAS:" + ";".join(missing))
    stations = station_dictionary()
    output_rows = []
    for area in AREAS:
        source_row = source_rows[area]
        row = {
            "area": area,
            "reference_anchor": source_row.get("geocode_address", ""),
            "reference_point_gcj02": source_row.get("center_gcj02", ""),
            "search_radius_m": 50000,
            "amap_poi_total_count": 0,
            "amap_poi_returned_count": 0,
            "status": "NOT_ATTEMPTED",
            "pois": [],
        }
        output_rows.append(row)
        try:
            total, pois = amap_pois(row["reference_point_gcj02"])
        except Exception as exc:
            row["status"] = "AMAP_QUERY_ERROR_" + type(exc).__name__
            row["error"] = str(exc)[:180]
            continue
        row["amap_poi_total_count"] = total
        row["amap_poi_returned_count"] = len(pois)
        for poi in pois:
            if not isinstance(poi, dict):
                continue
            name = str(poi.get("name") or "")
            normalized = normalize_station_name(name)
            exact = stations.get(normalized)
            fuzzy = difflib.get_close_matches(normalized, list(stations.keys()), n=3, cutoff=0.58) if normalized else []
            entry = {
                "amap_name": name,
                "normalized_name": normalized,
                "distance_m": poi.get("distance"),
                "location_gcj02": poi.get("location"),
                "address": poi.get("address"),
                "typecode": poi.get("typecode"),
                "type": poi.get("type"),
                "official_station_name": exact["name"] if exact else "",
                "official_telecode": exact["telecode"] if exact else "",
                "fuzzy_official_candidates": [
                    {"name": stations[key]["name"], "telecode": stations[key]["telecode"]}
                    for key in fuzzy
                ],
                "service_check": None,
            }
            if exact:
                entry["service_check"] = verify_code(exact["telecode"])
            row["pois"].append(entry)
        matched = [p for p in row["pois"] if p["official_telecode"]]
        if not pois:
            row["status"] = "NO_RAILWAY_POI_WITHIN_50KM"
        elif not matched:
            row["status"] = "NO_EXACT_12306_CODE_MATCH"
        elif any(p["service_check"] and p["service_check"]["state"] == "CONFIRMED_GDC" for p in matched):
            row["status"] = "GDC_CONFIRMED_FOR_MATCHED_POI"
        elif any(p["service_check"] and p["service_check"]["state"] == "API_ERROR" for p in matched):
            row["status"] = "12306_CHECK_ERROR"
        else:
            row["status"] = "MATCHED_STATION_NO_GDC_ON_SAMPLE_DATES"
    OUT.mkdir(parents=True, exist_ok=True)
    result = {
        "schema": "anju_hsr_9_station_code_targeted_audit_v1",
        "generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "service_dates": list(SERVICE_DATES),
        "areas_total": len(output_rows),
        "amap_requests": AMAP_REQUESTS,
        "official_12306_station_board_requests": RAIL_REQUESTS,
        "status_counts": {},
        "source": [
            "AMap v5 railway POI",
            "official 12306 station dictionary",
            "official 12306 station board",
        ],
        "limitations": [
            "A POI name without an exact official 12306 code remains unresolved; fuzzy candidates are hints only",
            "No POI within 50km is not proof that no railway exists beyond 50km",
            "No G/D/C on two sample dates is not proof of permanent absence",
            "Government-office reference point is a proxy for the residential area",
        ],
        "rows": output_rows,
    }
    for row in output_rows:
        result["status_counts"][row["status"]] = result["status_counts"].get(row["status"], 0) + 1
    (OUT / "station_code_audit_9.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (OUT / "station_code_audit_9.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "area", "status", "amap_poi_total_count", "amap_poi_returned_count",
            "amap_names", "exact_12306_matches", "fuzzy_12306_candidates",
        ])
        writer.writeheader()
        for row in output_rows:
            writer.writerow({
                "area": row["area"],
                "status": row["status"],
                "amap_poi_total_count": row["amap_poi_total_count"],
                "amap_poi_returned_count": row["amap_poi_returned_count"],
                "amap_names": ";".join(p["amap_name"] for p in row["pois"]),
                "exact_12306_matches": ";".join(
                    p["official_station_name"] + ":" + p["official_telecode"]
                    for p in row["pois"] if p["official_telecode"]
                ),
                "fuzzy_12306_candidates": ";".join(
                    p["amap_name"] + "=>" + ",".join(
                        c["name"] + ":" + c["telecode"] for c in p["fuzzy_official_candidates"]
                    )
                    for p in row["pois"] if p["fuzzy_official_candidates"]
                ),
            })
    print(json.dumps({
        "areas": len(output_rows),
        "amap_requests": AMAP_REQUESTS,
        "12306_requests": RAIL_REQUESTS,
        "status_counts": result["status_counts"],
        "output": str(OUT),
    }, ensure_ascii=False))

if __name__ == "__main__":
    main()
