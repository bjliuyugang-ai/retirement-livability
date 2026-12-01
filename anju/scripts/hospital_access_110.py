#!/usr/bin/env python3
"""One-pass hospital access routing for the existing 110-area / 35-hospital crosswalk.

Origins are existing county/district government reference points, not residential coordinates.
Only the previously mapped one or two candidate hospitals per area are routed.
No hospital counts or formal medical scores are changed.
"""
import csv, datetime as dt, json, os, pathlib, re, time, urllib.parse, urllib.request
from collections import Counter

INPUT = pathlib.Path("anju/inputs/hospital_candidates_35_110.json")
AREA_SOURCE = pathlib.Path("anju/results/pharmacy_1km/latest.json")
OUT = pathlib.Path("anju/results/hospital_access_110")
KEY = os.environ.get("AMAP_WEB_KEY", "")
MAX_REQUESTS = int(os.environ.get("ANJU_MAX_REQUESTS", "300"))
REQUESTS = 0
HALT = ""
UA = "Anju-Medical-Access-Research/1.0"

def clean(value):
    return re.sub(r"\s+", "", str(value or "")).replace("（", "(").replace("）", ")")

def amap_json(path, params):
    global REQUESTS, HALT
    if REQUESTS >= MAX_REQUESTS:
        HALT = "AMAP_REQUEST_CAP"
        return None, HALT
    if not KEY:
        HALT = "AMAP_KEY_MISSING"
        return None, HALT
    q = dict(params)
    q["key"] = KEY
    q["output"] = "JSON"
    REQUESTS += 1
    try:
        url = "https://restapi.amap.com" + path + "?" + urllib.parse.urlencode(q)
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=25) as response:
            data = json.loads(response.read(2_000_000).decode("utf-8", "replace"))
        if not isinstance(data, dict):
            return None, "BAD_JSON_BODY"
        if str(data.get("status")) != "1":
            code = str(data.get("infocode", "UNKNOWN"))[:20]
            info = str(data.get("info", ""))[:120]
            if code.startswith("100"):
                HALT = "AMAP_PROVIDER_ERROR_" + code + "_" + info
            return None, "AMAP_" + code + "_" + info
        return data, None
    except Exception as exc:
        return None, "AMAP_" + type(exc).__name__
    finally:
        time.sleep(0.22)

def address_for_geocode(raw):
    text = str(raw or "").split("；")[0].split(";")[0].strip()
    if "：" in text:
        text = text.split("：", 1)[1].strip()
    if ":" in text:
        text = text.split(":", 1)[1].strip()
    return text

def name_variants(h):
    name = str(h.get("n") or "")
    variants = [name]
    if "（" in name and "）" in name:
        left, rest = name.split("（", 1)
        alias = rest.split("）", 1)[0]
        if left.strip():
            variants.append(left.strip())
        if alias.strip():
            variants.append(alias.strip())
    elif "(" in name and ")" in name:
        left, rest = name.split("(", 1)
        alias = rest.split(")", 1)[0]
        if left.strip():
            variants.append(left.strip())
        if alias.strip():
            variants.append(alias.strip())
    out = []
    seen = set()
    for v in variants:
        key = clean(v)
        if key and key not in seen:
            seen.add(key)
            out.append(v)
    return out

def poi_match_score(poi, variants, city, address):
    pname = clean(poi.get("name"))
    if not pname:
        return -1
    matched = False
    score = 0
    for variant in variants:
        v = clean(variant)
        if v and (pname == v or v in pname or pname in v):
            matched = True
            score = max(score, 100 if pname == v else 85)
    if not matched:
        return -1
    paddr = clean(poi.get("address"))
    pcity = clean(poi.get("cityname"))
    pad = clean(poi.get("adname"))
    city0 = clean(city)
    if city0 and (city0 in pcity or city0 in pad or pcity in city0 or pad in city0):
        score += 12
    addr0 = clean(address_for_geocode(address))
    if addr0 and len(addr0) >= 4 and (addr0 in paddr or paddr in addr0):
        score += 30
    return score

def geocode_hospital(h):
    global HALT
    variants = name_variants(h)
    city = h.get("city", "")
    known_address = h.get("addr", "")
    first_query = variants[0] if variants else h.get("n", "")
    d, err = amap_json("/v5/place/text", {
        "keywords": first_query, "city": city, "page_size": "10", "page_num": "1",
        "show_fields": "business"
    })
    if d:
        pois = d.get("pois") or []
        ranked = []
        for p in pois:
            score = poi_match_score(p, variants, city, known_address)
            loc = str(p.get("location") or "")
            if score >= 0 and re.fullmatch(r"\d{1,3}\.\d+,\d{1,2}\.\d+", loc):
                ranked.append((score, p))
        if ranked:
            ranked.sort(key=lambda x: x[0], reverse=True)
            top_score = ranked[0][0]
            top = [p for score, p in ranked if score == top_score]
            unique_locs = {str(p.get("location")) for p in top}
            if len(unique_locs) == 1:
                p = top[0]
                return {
                    **h, "location_gcj02": p.get("location", ""),
                    "geocode_status": "OK", "geocode_quality": "EXACT_OR_ALIAS_POI",
                    "geocode_source": "AMap v5 place text", "geocode_level": "POI",
                    "formatted_address": p.get("address", ""),
                    "adcode": p.get("adcode", ""), "matched_poi_name": p.get("name", ""),
                    "campus_note": "多院区描述存在时，本点位仍需确认是否为实际急诊院区"
                }
            return {
                **h, "location_gcj02": "", "geocode_status": "AMBIGUOUS_MULTIPLE_POI",
                "geocode_quality": "AMBIGUOUS", "geocode_source": "AMap v5 place text",
                "geocode_level": "", "formatted_address": "",
                "candidate_pois": [{"name": p.get("name"), "address": p.get("address"), "location": p.get("location")} for p in top[:5]]
            }

    if HALT:
        return {**h, "location_gcj02": "", "geocode_status": HALT, "geocode_quality": "UNKNOWN"}
    address = address_for_geocode(known_address)
    fallback = (city + address) if address else (city + first_query)
    d2, err2 = amap_json("/v3/geocode/geo", {"address": fallback, "city": city})
    if d2 and d2.get("geocodes"):
        candidates = d2.get("geocodes") or []
        for g in candidates:
            loc = str(g.get("location") or "")
            level = str(g.get("level") or "")
            formatted = str(g.get("formatted_address") or "")
            if not re.fullmatch(r"\d{1,3}\.\d+,\d{1,2}\.\d+", loc):
                continue
            if level in ("POI", "兴趣点", "门牌号"):
                return {
                    **h, "location_gcj02": loc, "geocode_status": "OK",
                    "geocode_quality": "ADDRESS_OR_POI_GEOCODE",
                    "geocode_source": "AMap v3 geocode", "geocode_level": level,
                    "formatted_address": formatted, "adcode": g.get("adcode", ""),
                    "matched_poi_name": "", "campus_note": "路线终点为地址/POI代理，急诊入口尚未逐院确认"
                }
        level = str(candidates[0].get("level") or "")
        return {**h, "location_gcj02": "", "geocode_status": "GEOCODE_TOO_COARSE_" + level,
                "geocode_quality": "COARSE", "geocode_source": "AMap v3 geocode",
                "geocode_level": level, "formatted_address": candidates[0].get("formatted_address", "")}
    return {**h, "location_gcj02": "", "geocode_status": err or err2 or "NO_MATCH",
            "geocode_quality": "UNKNOWN", "geocode_source": "", "geocode_level": "", "formatted_address": ""}

def route(origin, destination):
    d, err = amap_json("/v5/direction/driving", {
        "origin": origin, "destination": destination,
        "strategy": "32", "show_fields": "cost"
    })
    if err:
        return None, err
    paths = (d.get("route") or {}).get("paths") or []
    valid = []
    for p in paths:
        cost = p.get("cost") or {}
        try:
            distance = int(float(p.get("distance")))
            duration = int(float(cost.get("duration")))
        except Exception:
            continue
        valid.append({"distance_m": distance, "duration_s": duration})
    if not valid:
        return None, "ROUTE_FIELDS_MISSING"
    return min(valid, key=lambda x: x["duration_s"]), None

def main():
    global HALT
    if not KEY:
        raise SystemExit("AMAP_KEY_MISSING")
    if not INPUT.is_file() or not AREA_SOURCE.is_file():
        raise SystemExit("MISSING_INPUT")
    payload = json.loads(INPUT.read_text(encoding="utf-8"))
    source = json.loads(AREA_SOURCE.read_text(encoding="utf-8"))
    hospitals = payload.get("hospitals") or []
    areas = payload.get("areas") or []
    area_source = {x.get("area"): x for x in source.get("rows", [])}
    if len(hospitals) != 35 or len(areas) != 110 or len(area_source) != 110:
        raise SystemExit("INPUT_CONTROL_TOTAL_MISMATCH")
    if len({x.get("id") for x in hospitals}) != 35 or len({x.get("a") for x in areas}) != 110:
        raise SystemExit("DUPLICATE_HOSPITAL_OR_AREA")
    if any(not x.get("p") for x in areas):
        raise SystemExit("AREA_REFERENCE_POINT_MISSING")

    master = []
    for h in hospitals:
        if HALT:
            master.append({**h, "location_gcj02": "", "geocode_status": HALT, "geocode_quality": "NOT_ATTEMPTED"})
        else:
            master.append(geocode_hospital(h))
    by_id = {x["id"]: x for x in master}
    geocode_counts = Counter(x.get("geocode_status", "") for x in master)

    results = []
    for area in areas:
        origin = area.get("p") or area_source[area["a"]].get("center_gcj02")
        row = {
            "area": area["a"], "phase_grade": area.get("g", ""),
            "reference_description": area.get("ref", ""),
            "reference_point_gcj02": origin,
            "reference_point_type": "COUNTY_OR_DISTRICT_GOVERNMENT_PROXY",
            "mapped_candidate_count": len(area.get("h") or []),
            "candidate_routes": [], "route_success_count": 0,
            "best_hospital_id": "", "best_hospital_name": "",
            "best_hospital_area": "", "best_distance_m": "",
            "best_duration_s": "", "status": "NOT_ATTEMPTED"
        }
        ids = area.get("h") or []
        if not ids:
            row["status"] = "NO_CANDIDATE_UNKNOWN"
            results.append(row)
            continue
        for hospital_id in ids:
            if HALT:
                row["candidate_routes"].append({"hospital_id": hospital_id, "route_status": HALT})
                continue
            h = by_id.get(hospital_id)
            if not h:
                row["candidate_routes"].append({"hospital_id": hospital_id, "route_status": "HOSPITAL_ID_NOT_FOUND"})
                continue
            candidate = {
                "hospital_id": hospital_id, "hospital_name": h.get("n"),
                "hospital_area": h.get("city"), "geocode_status": h.get("geocode_status"),
                "geocode_quality": h.get("geocode_quality"),
                "geocode_level": h.get("geocode_level"),
                "hospital_address": h.get("formatted_address") or h.get("addr", "")
            }
            if h.get("geocode_status") != "OK" or not h.get("location_gcj02"):
                candidate["route_status"] = "HOSPITAL_LOCATION_UNCERTAIN"
                row["candidate_routes"].append(candidate)
                continue
            result, err = route(origin, h["location_gcj02"])
            if err:
                candidate["route_status"] = err
            else:
                candidate.update({
                    "route_status": "OK", "distance_m": result["distance_m"],
                    "duration_s": result["duration_s"],
                    "duration_min": round(result["duration_s"] / 60, 1)
                })
                row["route_success_count"] += 1
            row["candidate_routes"].append(candidate)
        valid = [x for x in row["candidate_routes"] if x.get("route_status") == "OK"]
        if valid:
            best = min(valid, key=lambda x: int(x["duration_s"]))
            row.update({
                "best_hospital_id": best["hospital_id"],
                "best_hospital_name": best["hospital_name"],
                "best_hospital_area": best["hospital_area"],
                "best_distance_m": best["distance_m"],
                "best_duration_s": best["duration_s"],
                "best_duration_min": best["duration_min"],
                "status": "ROUTE_OK_TWO_CANDIDATES" if len(valid) >= 2 else "ROUTE_OK_ONE_CANDIDATE"
            })
        elif HALT:
            row["status"] = "PARTIAL_REQUEST_CAP_OR_PROVIDER_STOP"
        elif any(x.get("route_status") == "HOSPITAL_LOCATION_UNCERTAIN" for x in row["candidate_routes"]):
            row["status"] = "UNKNOWN_HOSPITAL_LOCATION"
        else:
            row["status"] = "UNKNOWN_ROUTE_FAILED"
        results.append(row)

    OUT.mkdir(parents=True, exist_ok=True)
    status_counts = Counter(x["status"] for x in results)
    doc = {
        "schema": "anju_hospital_access_110_v1",
        "generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "source_input": "anju/inputs/hospital_candidates_35_110.json",
        "hospital_master_total": len(hospitals),
        "hospital_geocode_status_counts": dict(geocode_counts),
        "hospital_geocoded_ok": sum(1 for x in master if x.get("geocode_status") == "OK"),
        "areas_total": len(results),
        "areas_with_candidates": sum(1 for x in results if x["mapped_candidate_count"] > 0),
        "areas_without_candidates": sum(1 for x in results if x["mapped_candidate_count"] == 0),
        "amap_requests": REQUESTS, "amap_request_cap": MAX_REQUESTS,
        "halt_reason": HALT, "status_counts": dict(status_counts),
        "route_selection_rule": "Among the existing one or two candidate hospitals for each area, select the shortest successful AMap driving duration; do not infer the nearest hospital nationally.",
        "limitations": [
            "Origin is an existing county/district government reference point, not a verified residential location.",
            "Only the one or two pre-existing candidate hospitals per area are routed; the result is not a nationwide exhaustive nearest-hospital search.",
            "Hospital POI or known address may not be the exact emergency entrance; multi-campus and ambiguous POI results remain flagged.",
            "Driving time is ordinary AMap driving route time, not ambulance response time or guaranteed emergency travel time.",
            "No 24-hour emergency, chest-pain, stroke or other clinical capability is inferred from a route result.",
            "No formal medical grade or V12.4 score is changed by this production run."
        ],
        "hospital_master": master,
        "rows": results
    }
    (OUT / "hospital_master.json").write_text(json.dumps({"total": len(master), "rows": master}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (OUT / "latest.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    fields = sorted(set().union(*(x.keys() for x in results)))
    with (OUT / "latest.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for x in results:
            y = dict(x)
            y["candidate_routes"] = json.dumps(y["candidate_routes"], ensure_ascii=False)
            writer.writerow(y)
    print(json.dumps({
        "areas": len(results), "hospitals": len(master),
        "hospital_geocoded_ok": sum(1 for x in master if x.get("geocode_status") == "OK"),
        "geocode_statuses": dict(geocode_counts), "route_statuses": dict(status_counts),
        "amap_requests": REQUESTS, "halt": HALT,
        "unmapped_areas": [x["area"] for x in results if x["mapped_candidate_count"] == 0]
    }, ensure_ascii=False, indent=2))
    if HALT:
        raise SystemExit(2)

if __name__ == "__main__":
    main()
