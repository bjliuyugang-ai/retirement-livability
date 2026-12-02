#!/usr/bin/env python3
import json, pathlib, datetime as dt, math
import hospital_access_110 as api
src=pathlib.Path("anju/results/oldtown_spatial_audit_20261202/latest.json")
out=pathlib.Path("anju/results/oldtown_exact_repair_20261202")
d=json.loads(src.read_text(encoding="utf-8"))
rows={r["area"]:r for r in d["rows"]}
# Exact IDs from first audit, chosen by named address and residential/community identity; never by score.
choices=[
("云南·大理市","下关西大街社区（龙溪路1号）","B03680I1IU","resident_community"),
("云南·大理市","古城北门居民采购圈（市场参照）","B0FFI12RQH","market_neighbourhood_diagnostic"),
("云南·永平县","博南镇老街社区（新华街36号）","B0FFF02CGU","resident_community"),
("云南·建水县","临安路278号（老城街道参照）","B0MBFH6WHO","street_diagnostic"),
("云南·通海县","古城东路14号（泰和社区街道参照）","B0FFKMJN88","street_diagnostic"),
("云南·盈江县","勐腊路86号（平原镇街道参照）","B02B40M9T6","street_diagnostic")]
types={"market":"060700","supermarket":"060400","convenience":"060200","pharmacy":"090601","park":"110101","garden":"110103","square":"110105","housing":"120302"}
def valid(p,ad,code):
 return str(p.get("adcode"))==ad and p.get("location") and p.get("name") and any(c.startswith(code) for c in str(p.get("typecode","")).split("|"))
def poi_counts(center,ad):
 out={}
 for k,code in types.items():
  d,e=api.amap_json("/v5/place/around",{"location":center,"radius":"2000" if k=="housing" else "1000","types":code,"page_size":"25","page_num":"1"})
  if e:out[k]={"status":e};continue
  ps=(d or {}).get("pois") or [];seen=set();valids=[]
  for p in ps:
   if not valid(p,ad,code):continue
   n=str(p["name"])
   if any(w in n for w in ("停车场","出入口","售楼","规划","建设中","批发物流","物流园")):continue
   ident=p.get("id") or (n+str(p["location"]))
   if ident in seen:continue
   seen.add(ident)
   valids.append({k:p.get(k,"") for k in ("id","name","address","location","typecode","adcode")})
  out[k]={"observed":len(valids),"raw_first_page":len(ps),"status":"POSITIVE_LOWER_BOUND" if valids else "NOT_DETECTED_UNKNOWN","pois":valids}
 return out
result=[]
for area,label,pid,kind in choices:
 r=rows[area];ad=r["adcode"]
 hits=[p for t in r["oldtown_targets"] for p in t.get("candidate_pois",[]) if p.get("id")==pid]
 assert hits and all(p["location"]==hits[0]["location"] for p in hits)
 p=hits[0];center=p["location"]
 result.append({"area":area,"label":label,"kind":kind,"point":p,"old_origin":r["government_origin"],"old_comparable_counts":poi_counts(r["government_origin"],ad),"new_counts":poi_counts(center,ad)})
# Dali medical: search named hospitals, retain all candidates, route only when unambiguous exact known campus.
hosp=[]
for query,addr,src in [("大理州人民医院","人民南路22号","https://www.sohu.com/a/980671019_121123756"),("大理大学第一附属医院","","https://www.dali.edu.cn/")]:
 g,e=api.amap_json("/v5/place/text",{"keywords":query,"region":"532901","city_limit":"true","page_size":"25","page_num":"1"})
 ps=[p for p in (g or {}).get("pois",[]) if str(p.get("adcode"))=="532901" and p.get("location")]
 c=[p for p in ps if (query in str(p.get("name")) or ("大理白族自治州人民医院" in str(p.get("name")) and query=="大理州人民医院")) and (addr in str(p.get("address")) if addr else str(p.get("name"))==query)]
 h={"query":query,"known_address":addr,"source":src,"candidates":[{k:p.get(k,"") for k in ("id","name","address","location","adcode","typecode")} for p in ps],"routes":[]}
 if len({p["location"] for p in c})==1:
  h["selected"]={k:c[0].get(k,"") for k in ("id","name","address","location")}
  for r in result:
   if r["area"]=="云南·大理市":
    route,err=api.route(r["point"]["location"],c[0]["location"])
    h["routes"].append({"origin":r["label"],"route":route,"error":err})
 else:h["status"]="UNRESOLVED_CAMPUS"
 hosp.append(h)
out.mkdir(parents=True,exist_ok=True)
doc={"schema":"anju_oldtown_exact_repair_v1","utc":dt.datetime.now(dt.timezone.utc).isoformat(),"requests":api.REQUESTS,"halt":api.HALT,"notes":["Six preselected exact points from prior returned evidence; market/street reference is diagnostic, not certified residential center.","Old and new points queried with identical filters and radius; first-page lower bounds only; zero unknown.","No scores written."],"rows":result,"hospital":hosp}
(out/"latest.json").write_text(json.dumps(doc,ensure_ascii=False,indent=2),encoding="utf-8")
print(json.dumps({"rows":len(result),"requests":api.REQUESTS,"halt":api.HALT},ensure_ascii=False))
