"""A made-up RMS for the tests: patches requests so no call leaves the machine. FAKE_DELAY = seconds per request, FAKE_LOCS = locations."""
import json, os, re, threading, time, math, random
from urllib.parse import urlsplit, parse_qs, unquote
import requests
DELAY=float(os.environ.get("FAKE_DELAY","0")); CALLS=[]; LOCK=threading.Lock(); LIVE=[0,0]; BUSY=[0]
RP=[10000,5000,1000,500,250,200,100,50,25,10,5,2]
ST=[("1200 Harbor Bay Pkwy","Alameda","94502",37.7312,-122.2430),("455 Market St","San Francisco","94105",37.7907,-122.3985),("2100 Powell St","Emeryville","94608",37.8397,-122.2927),("9800 S La Cienega Blvd","Inglewood","90301",33.9460,-118.3705),("700 S Flower St","Los Angeles","90017",34.0485,-118.2590),("3333 Michelson Dr","Irvine","92612",33.6770,-117.8470),("1455 Frazee Rd","San Diego","92108",32.7670,-117.1600),("555 Capitol Mall","Sacramento","95814",38.5795,-121.5030)]
def locs(n=None):
    n=n or int(os.environ.get("FAKE_LOCS","8")); out=[]
    for i in range(n):
        s,c,z,la,lo=ST[i%8]; k=i//8
        out.append({"tiv":(18+7*(i%5))*1e6,"location":{"tiv":(18+7*(i%5))*1e6,"property":{"locationId":9000+i,"locationNumber":str(i+1),"locationName":f"Site {i+1}","accountId":501,
          "buildingClass":{"name":["ATC 9 - Braced Steel Frame","ATC 16 - Tilt-Up","ATC 7 - RM Shear Wall"][i%3],"code":str([9,16,7][i%3])},"buildingClassScheme":{"name":"ATC"},"occupancyType":{"name":["ATC 8 - Professional Services","ATC 6 - Wholesale Trade","ATC 5 - Retail"][i%3],"id":[8,6,5][i%3]},"occupancyTypeScheme":{"name":"ATC"},
          "stories":[2,12,1,4,30][i%5],"yearBuilt":[1968,1985,2004,1994,2016][i%5],"perils":["EQ"]},
          "address":{"country":{"name":"United States"},"admin1Name":"California","admin2Name":["Alameda","San Francisco","Alameda","Los Angeles","Los Angeles","Orange","San Diego","Sacramento"][i%8],"cityName":c,"postalCode":z,"streetAddress":s if not k else f"{k}{s}","latitude":la+k*.001,"longitude":lo+k*.001,"geoResolutionCode":{"name":"Building"},"zone1Name":"CA"+str(i%4)}}})
    return out
def ep(scale): return [round(scale*x) for x in (1,.86,.55,.43,.33,.305,.23,.15,.08,.02,.004,0)]
SC={"2900001":38e6,"2667825":910e6,"2999999":936e6}
NAME={"2900001":"EDM-ANV_PCLOG_Y26: PORTFOLIO: PCLOG","2667825":"EQShake_SL_AmTrustDIC","2999999":"MarginalImpact_x"}
EDMS=[{"exposureId":70000-i,"exposureName":n,"createDate":f"2026-12-{20-i%19:02d}T10:00:00Z","owner":"mock"} for i,n in enumerate(["EDM-ANV_PCLOG_Y26","EDM-ANV_HARBOR_Y26","EDM-ANV_SUNSET_Y26","EDM-ANV_MESA_Y26","EDM_OTHER_1","EDM_OTHER_2"])]
LIKE=[True]                                                        # False: this RMS refuses LIKE filters
BOUND={"2700010":("2026_10","EDM-ANV_PacificPoint_Bound_2026_10: PORTFOLIO: BOUND","Earthquake"),"2700011":("2026_11","EDM-ANV_PacificPoint_Bound_2026_11: PORTFOLIO: BOUND","Earthquake"),
       "2700012":("2026_11","EQ SH+SL rerun","Earthquake"),"2700013":("2026_11","EDM-ANV_PacificPoint_Bound_2026_11: PORTFOLIO: BOUND","Flood")}
BP="EDM-ANV_PacificPoint_Bound"
for a,(m_,n_,_p) in BOUND.items(): NAME[a]=n_; SC[a]=9e8+int(a)%100*1e6
EDMS+=[{"exposureId":69000+i,"exposureName":f"{BP}_{m_}","createDate":"2026-12-01T10:00:00Z","owner":"mock"} for i,m_ in enumerate(("2026_10","2026_11","2026_12"))]
STATE={"imp":0,"geo":0,"an":0}
def meta(a):
    a=str(a); return {"analysisId":a,"appAnalysisId":str(int(a)%100000),"analysisName":NAME.get(a,"x"),"peril":"Earthquake","perilCode":"EQ","currency":{"currencyCode":"USD","currencyVintage":"RL24","asOfDate":"2024-04-03"},"exposureResourceType":8017,"exposureResourceId":601,"exposureName":"EDM-ANV_PCLOG_Y26","createDate":"2026-12-20",**({"exposureName":f"{BP}_{BOUND[a][0]}","peril":BOUND[a][2],"perilCode":"EQ" if BOUND[a][2]=="Earthquake" else "FL"} if a in BOUND else {}),"username":"mock","engineVersion":"RL23","region":"North America"}
def answer(m,url,body):
    u=urlsplit(url); p=u.path; q=parse_qs(u.query); b={}
    try: b=json.loads(body or "{}")
    except Exception: pass
    H={}
    if "/li/" in p:
        if "geocode" in p:
            s=(b.get("streetAddress") or ""); h=sum(map(ord,s)); r=[x for x in ST if x[0]==s]
            la,lo=(r[0][3],r[0][4]) if r else (34+h%300/100,-118-h%300/100)
            if "NOMATCH" in s: return 200,{},H
            return 200,{"latitude":la,"longitude":lo,"rmsGeoModelResolutionCode":2 if "Coarse" not in s else 8,"admin1Code":"CA","admin2Name":"Alameda","zone1Code":"CA1","geoMatchCode":"M1","geoDataSourceId":"TT"},H
        if "na_eq_hazard" in p: h=int(abs(b["location"]["address"]["latitude"])*1000); return 200,{"soilDescription":["Soft Rock","Stiff Soil","Soft Soil"][h%3],"liquefactionDescription":["Very High","High","Moderate","Low"][h%4],"landslideDescription":["Low","Very Low"][h%2]},H
        if "us_mmi" in p: return 200,{"mmi100yr":7+int(abs(b["location"]["address"]["latitude"])*10)%3},H
        if "depth" in p: return 200,{"status":"ok",**{k:"0 - 1 ft" for k in ("depthInlandUndef100yr","depthInlandDef100yr","depthInlandUndef500yr","depthInlandDef500yr")}},H
        if "firm" in p: return 200,{"floodZone":"X"},H
        return 200,{"scoreOverall":3,"score100yr":2,"score250yr":3,"score500yr":4},H
    if "resourcegroups" in p: return 200,[{"resourceGroupId":"rg"}],H
    if p.endswith("/locations/geocode"): return 200,{"geoLocationCode":"L1"},H
    if "grouping" in p:
        if m=="POST": return 201,{}, {"Location":"/platform/grouping/v1/jobs/77"}
        if p.endswith("/77"): return 200,{"status":"FINISHED","details":{"resources":[{"uri":"/platform/riskdata/v1/analyses/2999999"}]}},H
        return 200,[],H
    if "/import/v1/folders" in p:
        import base64 as B; e=lambda s:B.b64encode(s.encode()).decode(); d={"uploadUrl":"https://s3.fake/x","presignParams":{"accessKeyId":e("a"),"secretAccessKey":e("b"),"sessionToken":e("c"),"region":e("eu-west-1")}}
        return 201,{"folderId":"1","uploadDetails":{"accountsFile":d,"locationsFile":d}},H
    if "/import/v1/jobs" in p:
        if m=="POST": return 201,{"id":"55"},H
        return 200,{"status":"FINISHED"},H
    if "s3.fake" in url: return 200,"",H
    if p.endswith("/geohaz"): STATE["geo"]=0; return 201,{"id":"61"},H
    if p.endswith("/process"): STATE["an"]=0; return 201,{"id":"62"},H
    if "/jobs/61" in p or "workflows/61" in p: STATE["geo"]+=1; return 200,{"status":"FINISHED" if STATE["geo"]>2 else "RUNNING"},H
    if "/62" in p: STATE["an"]+=1; return 200,{"status":"FINISHED" if STATE["an"]>2 else "RUNNING"},H
    if "datasources" in p: return 201,{},H
    if re.search(r"/riskmodeler/v2/analyses/\d+/elt",p): return 200,[{"eventId":"15006191","perspvalue":14.2e6},{"eventId":"15022534","perspvalue":11.8e6}],H
    if re.search(r"/riskmodeler/v2/analyses/\d+",p): return 200,{"analysisName":NAME["2900001"],"exposureId":"601"},H
    x=re.search(r"/analyses/(\d+)(/\w[\w-]*)?$",p)
    if x:
        a,t=x[1],(x[2] or "")
        s=SC.get(a,1e6)*{"GU":1.6,"GR":1,"RL":.9}.get(q.get("perspectiveCode",["GR"])[0],1)
        if t=="/ep": return 200,[{"epType":e,"value":{"returnPeriods":RP,"positionValues":ep(s*f)}} for e,f in (("OEP",1),("AEP",1.04))],H
        if t=="/stats": return 200,[{"purePremium":s*.0062,"totalStdDev":s*.04,"cv":6.4}],H
        if t=="/location-aal": return 200,[{"locationId":9000+i,"locationName":f"Site {i+1}","locationNumber":str(i+1),"aal":52000/(i+1),"stdDev":310000/(i+1),"cv":6} for i in range(8)],H
        if t=="": return 200,(meta(a) if a in NAME else {}),H
    if p.endswith("/analyses"):
        f=unquote(q.get("filter",[""])[0])
        if "analysisName=" in f and "MarginalImpact" in f: return 200,[],H
        rows=[meta(a) for a in ("2900001","2667825",*BOUND)]
        if " LIKE " in f: return (200,[r for r in rows if r["analysisName"].startswith(BP)],H) if LIKE[0] else (400,{"message":"bad filter"},H)
        if "analysisName=" in f: rows=[r for r in rows if r["analysisName"] in f]
        if "exposureName=" in f: rows=[r for r in rows if r["exposureName"]==f.split('"')[1]][:1 if "Bound" not in f else None]
        return 200,rows,H
    if re.search(r"/exposures$",p):
        f=q.get("filter",[""])[0]
        if " LIKE " in unquote(f): return (200,[e for e in EDMS if e["exposureName"].startswith(BP)],H) if LIKE[0] else (400,{"message":"bad filter"},H)
        if f: return 200,[e for e in EDMS if e["exposureName"].lower()==f.split("=",1)[1].lower()],H
        return 200,EDMS if q.get("offset",["0"])[0]=="0" else [],H
    if re.search(r"/portfolios/\d+/accounts",p): return 200,[{"accountId":501,"accountNumber":"PCLOG","accountName":"PCLOG","locationsCount":8,"totalTIV":2.3e8,"createDate":"2026-12-20"}],H
    if p.endswith("/policies"): return 200,[{"policyId":1,"accountId":501,"policyNumber":"P1","peril":"EQ","blanketPremium":4.5e6}],H
    if p.endswith("/portfolios"):
        if m=="POST": return 201,{"portfolioId":601},H
        return 200,[{"portfolioId":601+k,"portfolioName":"PCLOG" if not k else f"PCLOG L{k+1}","portfolioNumber":"PCLOG","createDate":"2026-12-20"} for k in range(int(os.environ.get("FAKE_PORTS","3")))],H
    x=re.search(r"/exposures/\d+/locations/(\d+)",p)
    if x: v=(18+7*((int(x[1])-9000)%5))*1e6; return 200,{"maxCvgBldgValuation":v*.6,"locationCoverages":[{"lossType":"contents","value":v*.25},{"lossType":"bi","value":v*.15}]},H
    if re.search(r"/exposures/\d+/locations",p): return 200,locs(),H
    return 404,{"message":"mock: "+p},H
def request(self,method,url,data=None,json=None,headers=None,**k):
    import json as J
    with LOCK: LIVE[0]+=1; LIVE[1]=max(LIVE); CALLS.append((method,url))
    time.sleep(DELAY)
    body=J.dumps(json) if json is not None else (data.decode("utf-8","ignore") if isinstance(data,(bytes,bytearray)) else data)
    if BUSY[0]>0 and "/li/" in url:                                   # tests: the next requests are told "too many"
        with LOCK: BUSY[0]-=1; LIVE[0]-=1
        r=requests.Response(); r.status_code=429; r._content=b"{}"; r.url=url; return r
    s,o,h=answer(method,url,body); r=requests.Response(); r.status_code=s; r._content=(o if isinstance(o,str) else J.dumps(o)).encode(); r.headers.update(h); r.url=url
    with LOCK: LIVE[0]-=1
    return r
requests.Session.request=request
