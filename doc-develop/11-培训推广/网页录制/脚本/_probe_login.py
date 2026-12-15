import json, ssl, urllib.request, urllib.error
ctx=ssl._create_unverified_context(); BASE='https://152.136.254.127'
def post(path, body, headers=None):
    h={'Content-Type':'application/json'}; h.update(headers or {})
    req=urllib.request.Request(BASE+path,method='POST',headers=h,data=json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req,context=ctx,timeout=20) as r: return r.status, r.read().decode()[:800]
    except urllib.error.HTTPError as e: return e.code, e.read().decode()[:800]
    except Exception as e: return 'ERR', str(e)[:200]
cands=[('teacher1','Demo123456','demo','tenant'),('teacher1','123456','demo','tenant'),
       ('admin','Demo123456','demo','tenant'),('admin','123456','demo','tenant')]
for acc,pwd,tc,role in cands:
    code,text=post('/api/v1/auth/login',{'account':acc,'password':pwd,'tenantCode':tc,'role':role})
    print(acc,pwd,'->',code,text[:260])
