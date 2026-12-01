#!/usr/bin/env python3
"""One targeted pass for unresolved hospital campus points. Never requery valid baseline routes."""
import csv, datetime as dt, json, pathlib, copy
from collections import Counter
import hospital_access_110 as api

BASE=pathlib.Path("anju/results/hospital_access_110/latest.json")
OUT=pathlib.Path("anju/results/hospital_access_110_targeted")
# Exact names from baseline AMap POI response; pick a documented main/operating campus proxy,
# not an assertion of the closest campus or of its particular emergency capability.
CHOICES={
"D02":("祥云县人民医院急诊科","清红路223号","Baseline AMap emergency department POI"),
"B01":("保山市人民医院(东院区)","青阳路","https://www.ynbsyy.com/ksjs/wkxt1/jzwk.htm"),
"B03":("腾冲市人民医院急诊","明和小区139号","Baseline AMap; address matches registry"),
"H01":("云南省滇南中心医院","锡缘路1号","Baseline AMap; address matches registry"),
"L01":("临沧市人民医院(新院)","西河北路1000号","https://csp.bibd.org.cn/WebManage/StrokeRecognition/CzdtUUDetailWeb?uid=01169"),
"L02":("云县人民医院官庄河院区","新兴街256号","Baseline AMap hospital campus; emergency entrance not inferred"),
"X01":("西双版纳州人民医院新门诊楼","嘎兰南路4号","Baseline AMap; main campus address matches registry"),
"S03":("西昌市人民医院","169号","Baseline AMap; numbered address matches registry"),
"FJ01":("福建省泉州市第一医院东街院区","东街248-252号","https://health.quanzhou.gov.cn/xxgk/zsdw/zsdwmc/202601/t20260121_3259155.htm"),
"ZJ01":("温州市中心医院百里坊院区","百里东路252号","Baseline AMap; address matches registry"),
"ZJ02":("温岭市第一人民医院(总院区)","川安南路333号","Baseline AMap; address matches registry"),
}
QUERY={
"C01":("楚雄彝族自治州人民医院","鹿城南路318号","https://csp.ncmi.cn/WebManage/StrokeRecognition/CzdtUUDetailWeb?uid=02438"),
"R01":("德宏州人民医院","勇罕街13号","https://csp.ncmi.cn/WebManage/StrokeRecognition/CzdtUUDetailWeb?uid=03599"),
"S04":("凉山彝族自治州第一人民医院院本部","下顺城街6号","https://ditu.amap.com/place/B0342009A9"),
}
def acceptable(p):
    return not any(k in str(p.get("name","")) for k in ["停车场","家属区","建设中","体检","配镜","出入口"])
def pick(h):
    hid=h["id"]
    if hid in CHOICES:
        name,addr,source=CHOICES[hid]
        matches=[p for p in h.get("candidate_pois",[]) if p.get("name")==name and addr in str(p.get("address","")) and acceptable(p) and p.get("location")]
    elif hid in QUERY:
        name,addr,source=QUERY[hid]
        d,err=api.amap_json("/v5/place/text",{"keywords":name+" "+addr,"city":h.get("city",""),"city_limit":"true","page_size":"20","page_num":"1"})
        matches=[p for p in (d or {}).get("pois",[]) if addr in str(p.get("address","")) and acceptable(p) and p.get("location") and "人民医院" in str(p.get("name",""))]
        if len({p["location"] for p in matches})!=1 and not api.HALT:
            d,err=api.amap_json("/v5/place/text",{"keywords":name,"city":h.get("city",""),"city_limit":"true","page_size":"20","page_num":"1"})
            matches=[p for p in (d or {}).get("pois",[]) if addr in str(p.get("address","")) and acceptable(p) and p.get("location") and "人民医院" in str(p.get("name",""))]
    else: return None
    if len({p["location"] for p in matches})!=1:return None
    p=matches[0]
    return dict(h,location_gcj02=p["location"],geocode_status="OK",geocode_quality="TARGETED_CAMPUS_PROXY",geocode_source=source,geocode_level="POI",formatted_address=p.get("address",""),matched_poi_name=p.get("name",""),campus_note="Named campus/department proxy. Not a nearest-campus or emergency-capability claim.")
def main():
    baseline=json.loads(BASE.read_text(encoding="utf-8"))
    assert baseline["areas_total"]==110 and baseline["hospital_master_total"]==35 and baseline["hospital_geocoded_ok"]==21 and not baseline["halt_reason"]
    doc=copy.deepcopy(baseline)
    updated={}
    for h in doc["hospital_master"]:
        if h["geocode_status"]!="OK" and not api.HALT:
            p=pick(h)
            if p: updated[h["id"]]=p; h.update(p)
    added=0
    for row in doc["rows"]:
        for c in row["candidate_routes"]:
            if c.get("route_status")=="OK" or c.get("hospital_id") not in updated or api.HALT:continue
            h=updated[c["hospital_id"]]
            result,err=api.route(row["reference_point_gcj02"],h["location_gcj02"])
            c.update(hospital_name=h["n"],hospital_area=h["city"],geocode_status="OK",geocode_quality=h["geocode_quality"],geocode_level="POI",hospital_address=h["formatted_address"],route_status=err or "OK")
            if result:
                c.update(distance_m=result["distance_m"],duration_s=result["duration_s"],duration_min=round(result["duration_s"]/60,1));added+=1
        valid=[c for c in row["candidate_routes"] if c.get("route_status")=="OK"]
        row["route_success_count"]=len(valid)
        if valid:
            b=min(valid,key=lambda c:c["duration_s"])
            row.update(best_hospital_id=b["hospital_id"],best_hospital_name=b["hospital_name"],best_hospital_area=b["hospital_area"],best_distance_m=b["distance_m"],best_duration_s=b["duration_s"],best_duration_min=round(b["duration_s"]/60,1),status="ROUTE_OK_TWO_CANDIDATES" if len(valid)>=2 else "ROUTE_OK_ONE_CANDIDATE")
    counts=dict(Counter(r["status"] for r in doc["rows"]))
    doc.update(schema="anju_hospital_access_110_targeted_v1",generated_utc=dt.datetime.now(dt.timezone.utc).isoformat(),baseline_run=46546010950,baseline_requests=baseline["amap_requests"],targeted_requests=api.REQUESTS,amap_requests=baseline["amap_requests"]+api.REQUESTS,halt_reason=api.HALT,hospital_geocoded_ok=sum(h["geocode_status"]=="OK" for h in doc["hospital_master"]),hospital_geocode_status_counts=dict(Counter(h["geocode_status"] for h in doc["hospital_master"])),status_counts=counts,targeted_resolved_ids=list(updated),new_successful_routes=added)
    doc["limitations"].append("Targeted named-campus selection resolves POI ambiguity; each hospital may have other operating campuses. Capability evidence must still be linked to the actual campus where relevant.")
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/"latest.json").write_text(json.dumps(doc,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    fields=sorted(set().union(*(r.keys() for r in doc["rows"])))
    with (OUT/"latest.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for r in doc["rows"]:w.writerow(dict(r,candidate_routes=json.dumps(r["candidate_routes"],ensure_ascii=False)))
    print(json.dumps({k:doc[k] for k in ("hospital_geocoded_ok","targeted_resolved_ids","new_successful_routes","targeted_requests","status_counts","halt_reason")},ensure_ascii=False))
    if api.HALT:raise SystemExit(2)
if __name__=="__main__":main()
