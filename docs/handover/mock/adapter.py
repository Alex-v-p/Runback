"""Loopback assets, simulated mount and deterministic inference double."""
import csv, json, re
from pathlib import Path
NAME='Runback'
PORT=8791
F=Path(__file__).resolve().parents[1]/'fixtures'
G=F/'generated'
def load(p):
    return json.loads(p.read_text(encoding="utf-8"))
manifest=load(G/'manifest.json')
truth=load(F/'demo'/'labels.json')
library=list(csv.DictReader((F/'library.csv').read_text(encoding="utf-8").splitlines()))
assets={a["path"]:a for s in manifest["sessions"] for a in s["assets"]}
sim={"online":True,"worker":"ok"}
def route(method,path,q,body,headers):
    if method=='POST' and path=='/demo':
        if body.get('worker','ok') not in ('ok','busy','failed') or type(body.get('online',True)) is not bool:
            raise ValueError("Expected boolean online and/or worker ok, busy or failed")
        sim.update({k:v for k,v in body.items() if k in ('online','worker')})
        return 200,sim,{}
    if method=='GET' and path=='/demo':return 200,sim,{}
    if not sim['online']:return 503,{"reason":"media mount offline"},{}
    if method=='GET' and path=='/archive':
        return 200,{"scope":"metadata_only","sessions":library},{}
    if method=='GET' and path=='/demo/manifest':return 200,manifest,{}
    if method=='GET' and path.startswith('/media/'):
        key=path[len('/media/'):]
        if key not in assets:return 404,{"error":"unknown path"},{}
        blob=(G/key).read_bytes()
        n=len(blob)
        h={"Content-Type":"video/mp4","Accept-Ranges":"bytes"}
        if 'Range' not in headers:return 200,blob,h
        m=re.fullmatch(r'bytes=(\d*)-(\d*)',headers['Range'])
        if m and any(m.groups()):
            left,right=m.groups()
            a=int(left) if left else max(0,n-int(right))
            b=min(int(right),n-1) if left and right else n-1
            if a<=b:
                h['Content-Range']=f'bytes {a}-{b}/{n}'
                return 206,blob[a:b+1],h
        return 416,b'',dict(h,**{'Content-Range':f'bytes */{n}'})
    if method=='POST' and path=='/demo/analyse':
        if sim['worker']=='busy':return 429,{"reason":"busy"},{"Retry-After":"5"}
        if sim['worker']=='failed':return 503,{"reason":"worker unavailable"},{}
        key=body['session_id']
        for session in truth['sessions']:
            if session['session_id']==key:
                return 200,{"simulated":True,"session_id":key,"detector":"fixture-annotations-v1",
                            "incomplete":session.get('truncate',False),
                            "candidates":[e for e in session['events'] if e['kind']!='negative_test']},{}
    return 404,{"error":"unknown resource"},{}
def tests(call):
    assert len(call('/archive')['sessions'])==77
    assert len(call('/demo/manifest')['sessions'])==4
    src='/media/source/run-2.mp4'
    data=call(src)
    assert len(data)==assets['source/run-2.mp4']['bytes']
    assert call(src,expected=206,headers={"Range":"bytes=17-64"})==data[17:65]
    assert call(src,expected=206,headers={"Range":"bytes=-24"})==data[-24:]
    call(src,expected=416,headers={"Range":"bytes=9900000-"})
    call('/media/unknown',expected=404)
    call('/demo',{"online":False})
    call('/archive',expected=503)
    call('/demo',{"online":True,"worker":"busy"})
    query={"session_id":"ridge-02"}
    call('/demo/analyse',query,429)
    call('/demo',{"worker":"failed"})
    call('/demo/analyse',query,503)
    call('/demo',{"worker":"ok"})
    assert call('/demo/analyse',query)['candidates'][1]['kind']=='boss'
    assert len(call('/demo/analyse',{"session_id":"ridge-04"})['candidates'])==1
