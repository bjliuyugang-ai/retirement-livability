#!/usr/bin/env python3
"""One-time mature-neighbourhood spatial-bias audit. No score writes."""
import json, math, pathlib, datetime as dt
import hospital_access_110 as api
src=pathlib.Path("anju/results/pharmacy_1km/latest.json")
out=pathlib.Path("anju/results/oldtown_spatial_audit_20261202")
# Names preselected using published old-town/community evidence, never selected by score.
targets={
"云南·大理市":[("大理市下关街道西大街社区","西大街社区","https://www.dalidaily.com/xs/dls/2026/0812/76239.html"),("大理市大理古城","大理古城","https://www.yndali.gov.cn/dlsrmzf/c106753/1983796537526947840/ZkYqqNrT.pdf")],
"云南·永平县":[("永平县博南镇老街社区","老街社区","https://xzqh.org/show/china/2023/53/532928.html")],
"云南·蒙自市":[("蒙自市文澜街道义正路","义正路","https://www.hhmz.gov.cn/info/5481/262751.htm")],
"云南·隆阳区":[("保山市隆阳区兰城路下巷街","下巷街","https://baoshan.gov.cn/info/3530/9929834.htm")],
"云南·建水县":[("建水县临安镇临安路418号","临安路","https://www.hhjs.gov.cn/info/2731/137781.htm")],
"云南·通海县":[("通海县秀山街道古城东路14号","古城东路","https://www.tonghai.gov.cn/thxzfxxgk/zfgzjgjqzyzz/20260902/1678182.html")],
"云南·石屏县":[("石屏县异龙镇云泉社区","云泉社区","https://hhsp.gov.cn/info/1041/496361.htm")],
"云南·泸水市":[("泸水市六库街道重阳社区","重阳社区","https://www.xzqh.org/show/china/2021/53/533301.html")],
"浙江·温岭市":[("温岭市太平街道东辉社区","东辉社区","https://zjnews.zjol.com.cn/zjnews/202505/t20250526_31017312.shtml")],
"云南·盈江县":[("盈江县平原镇勐腊路86号","勐腊路","https://www.dhyj.gov.cn/tbgz/Web/_F0_0_5SWUWVPP90C1F92DF1AD4E21A0.htm")],
"云南·沾益区":[("曲靖市沾益区西平街道玉林路","玉林路","https://www.qj.gov.cn/uploadfile/2024/07/20240730102530517.pdf")]
}
types={"market":"060700","supermarket":"060400","convenience":"060200","pharmacy":"090601","park":"110101","garden":"110103","square":"110105","housing":"120302"}
def loc(s):
 try:
  a,b=map(float,str(s).split(",")); return a,b
 except: return None
def dist(a,b):
 x,y=loc(a); xx,yy=loc(b)
 return round(math.hypot((x-xx)*111.32*math.cos(math.radians((y+yy)/2)),(y-yy)*111.32),3)
def valid(p,ad):
 return str(p.get("adcode",""))==ad and loc(p.get("location")) and p.get("name")
def core_pois(pois,ad):
 seen=set(); out=[]
 for p in pois:
  if not valid(p,ad):continue
  n=str(p.get("name",""))
  if any(w in n for w in ("停车场","出入口","售楼","规划","建设中","批发物流","物流园")):continue
  ident=p.get("id") or (n+str(p.get("location")))
  if ident in seen:continue
  seen.add(ident)
  out.append({k:p.get(k,"") for k in ("id","name","address","location","adcode","typecode")})
 return out
rows=json.loads(src.read_text(encoding="utf-8"))["rows"]
assert len(rows)==110
result=[]
# City-wide market search is an independent spatial diagnostic, not a verified old town or a scoring anchor.
for r in rows:
 ad=str(r["adcode"]); origin=r["center_gcj02"]; a=r["area"]
 item={"area":a,"adcode":ad,"government_origin":origin,"market_probe_status":"NOT_ATTEMPTED","markets":[],"oldtown_targets":[]}
 if not api.HALT:
  d,e=api.amap_json("/v5/place/text",{"keywords":"农贸市场","types":"060700","region":ad,"city_limit":"true","page_size":"25","page_num":"1"})
  item["market_probe_status"]=e or "RETURNED"
  pp=core_pois((d or {}).get("pois") or [],ad)
  for p in pp:p["distance_from_government_km"]=dist(origin,p["location"])
  item["markets"]=pp
  # Medoid is used solely to flag displacement; not scored, and not assumed old city.
  if len(pp)>=3:
   c=min(pp,key=lambda p:sum(dist(p["location"],q["location"]) for q in pp))
   item["market_medoid"]=c
   item["markets_within_1km_of_government"]=sum(p["distance_from_government_km"]<=1 for p in pp)
   item["markets_within_2km_of_government"]=sum(p["distance_from_government_km"]<=2 for p in pp)
 result.append(item)
# Only public-source-selected local residential streets/communities receive diagnostic around queries.
for item in result:
 for query,match,url in targets.get(item["area"],[]):
  t={"query":query,"expected":match,"public_source":url,"status":"NOT_ATTEMPTED","counts":{}}
  item["oldtown_targets"].append(t)
  if api.HALT:continue
  ad=item["adcode"]
  d,e=api.amap_json("/v5/place/text",{"keywords":query,"region":ad,"city_limit":"true","page_size":"10","page_num":"1"})
  pp=core_pois((d or {}).get("pois") or [],ad)
  t["candidate_pois"]=pp
  matched=[p for p in pp if match in p["name"] or match in str(p["address"])]
  if matched:
   # Ambiguous points separated by >500 m must not be picked by returned order.
   if max(dist(x["location"],y["location"]) for x in matched for y in matched)>.5:
    t["status"]="AMBIGUOUS";continue
   center=matched[0]["location"]; t["matched_poi"]=matched[0];t["geocode_method"]="EXACT_LOCAL_POI"
  else:
   g,ge=api.amap_json("/v3/geocode/geo",{"address":query,"city":ad})
   gs=(g or {}).get("geocodes") or []
   good=[p for p in gs if str(p.get("adcode",""))==ad and loc(p.get("location")) and match in str(p.get("formatted_address","")) and str(p.get("level")) in ("门牌号","兴趣点","POI","道路","道路交叉路口","村庄","住宅区")]
   if len(good)!=1:
    t["status"]=e or ge or "UNRESOLVED_OR_COARSE";t["geocode_candidates"]=gs;continue
   center=good[0]["location"];t["matched_geocode"]=good[0];t["geocode_method"]="PRESELECTED_ADDRESS"
  t.update(center=center,displacement_km=dist(item["government_origin"],center),status="DIAGNOSTIC_LOCATION")
  for k,code in types.items():
   if api.HALT:break
   d,e=api.amap_json("/v5/place/around",{"location":center,"radius":"2000" if k=="housing" else "1000","types":code,"page_size":"25","page_num":"1"})
   if e:t["counts"][k]={"status":e};continue
   ps=core_pois((d or {}).get("pois") or [],ad)
   ps=[p for p in ps if str(p.get("typecode"))==code or str(p.get("typecode")).startswith(code)]
   t["counts"][k]={"observed":len(ps),"raw_first_page":len((d or {}).get("pois") or []),"status":"POSITIVE_LOWER_BOUND" if ps else "NOT_DETECTED_UNKNOWN","pois":ps}
out.mkdir(parents=True,exist_ok=True)
doc={"schema":"anju_oldtown_spatial_audit_v1","utc":dt.datetime.now(dt.timezone.utc).isoformat(),"requests":api.REQUESTS,"halt":api.HALT,"notes":["Citywide market search is a diagnostic independent of government radius; medoid is not a verified residential center or proof of old city.","Explicit old-town addresses were selected before map queries from named public sources; counts are diagnostic, not formal scores.","Same radii as old metrics, same administrative code; first page only; no detected POI is unknown.","Dali old town and Xiaguan remain separate, phase-1 climate applicability must be preserved."],"rows":result}
(out/"latest.json").write_text(json.dumps(doc,ensure_ascii=False,indent=2),encoding="utf-8")
print(json.dumps({"areas":len(result),"requests":api.REQUESTS,"halt":api.HALT,"market_probes":sum(r["market_probe_status"]=="RETURNED" for r in result),"resolved_targets":sum(t["status"]=="DIAGNOSTIC_LOCATION" for r in result for t in r["oldtown_targets"])},ensure_ascii=False))
