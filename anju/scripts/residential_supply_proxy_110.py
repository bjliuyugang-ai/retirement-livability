#!/usr/bin/env python3
"""One uniform residential-supply proxy pass, using the existing 110-area reference registry."""
import json, pathlib, datetime as dt, csv
from collections import Counter
import hospital_access_110 as api
SRC=pathlib.Path("anju/results/pharmacy_1km/latest.json")
OUT=pathlib.Path("anju/results/residential_supply_2km")
def main():
    source=json.loads(SRC.read_text(encoding="utf-8"))
    rows=source["rows"]
    assert len(rows)==110 and len({r["area"] for r in rows})==110
    out=[]
    for row in rows:
        item={"area":row["area"],"origin_gcj02":row["center_gcj02"],"adcode":str(row.get("adcode") or ""),"radius_m":2000,"typecode":"120302","valid_pois":[],"status":"NOT_ATTEMPTED"}
        if api.HALT:
            item["status"]=api.HALT;out.append(item);continue
        d,err=api.amap_json("/v5/place/around",{"location":item["origin_gcj02"],"radius":"2000","types":"120302","page_size":"25","page_num":"1"})
        if err:
            item["status"]=err;out.append(item);continue
        pois=d.get("pois") or []
        item["returned_first_page"]=len(pois)
        seen=set()
        for p in pois:
            name=str(p.get("name") or "")
            if str(p.get("typecode") or "")!="120302" or any(k in name for k in ("建设中","规划","售楼","营销中心","停车场","出入口")):continue
            if not item["adcode"] or str(p.get("adcode") or "")!=item["adcode"]:continue
            loc=p.get("location")
            if not loc or not name:continue
            ident=p.get("id") or (name+"|"+str(loc))
            if ident in seen:continue
            seen.add(ident)
            item["valid_pois"].append({k:p.get(k,"") for k in ("id","name","address","adcode","location","typecode")})
        n=len(item["valid_pois"])
        item.update(valid_count=n,first_page_capped=len(pois)>=25,status="POSITIVE_LOWER_BOUND" if n else "NOT_DETECTED_UNKNOWN")
        out.append(item)
    OUT.mkdir(parents=True,exist_ok=True)
    counts=dict(Counter(x["status"] for x in out))
    doc={"schema":"anju_residential_supply_proxy_v1","generated_utc":dt.datetime.now(dt.timezone.utc).isoformat(),"source":str(SRC),"provider":"AMap v5 place/around","requests":api.REQUESTS,"halt_reason":api.HALT,"status_counts":counts,"limitations":["2km around the uniform government reference point, not all county housing stock","first page only; counts are observed POIs, not actual stock or available rental units","exclude clear planned/sales-only/accessory names and cross-adcode results; actual completion, accessibility and occupancy not proven","not detected does not establish absence","no new formal score or grade assigned"],"rows":out}
    (OUT/"latest.json").write_text(json.dumps(doc,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:doc[k] for k in ("requests","halt_reason","status_counts")},ensure_ascii=False))
    if api.HALT:raise SystemExit(2)
if __name__=="__main__":main()
