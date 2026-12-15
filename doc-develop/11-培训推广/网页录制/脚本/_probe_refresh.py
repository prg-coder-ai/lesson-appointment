import json, ssl, urllib.request, urllib.error
ctx=ssl._create_unverified_context(); BASE='https://152.136.254.127'
def tok(role, key='refreshToken'):
    d=json.load(open('state/sessions/'+role+'.json',encoding='utf-8-sig'))
    return [i['value'] for o in d['origins'] for i in o.get('localStorage',[]) if i['name']==key]
def call(path, method, body, headers=None):
    h={'Content-Type':'application/json'}; h.update(headers or {})
    req=urllib.request.Request(BASE+path,method=method,headers=h,data=json.dumps(body).encode() if body else None)
    try:
        with urllib.request.urlopen(req,context=ctx,timeout=20) as r: return r.status, r.read().decode()[:600]
    except urllib.error.HTTPError as e: return e.code, e.read().decode()[:600]
    except Exception as e: return 'ERR', str(e)[:200]
for role in ['platform_admin','tenant_admin','student']:
    for key in ['refreshToken','token']:
        vals=tok(role,key)
        if not vals: continue
        for path, body in [('/api/v1/auth/refreshToken', {'refreshToken':vals[0]}),
                           ('/api/v1/auth/refreshToken', None)]:
            if key=='token' and body: continue
            code, text = call(path,'POST',body, {'Authorization':'Bearer '+vals[0]} if key=='token' else None)
            print(role,key,path,'body?',bool(body),'->',code,text[:300])
