# 补救：临时把原始排期 startTime 挪到未来 → 代订回 student1 的 booked → 改回原时间
import json, ssl, urllib.request, urllib.error, time
ctx=ssl._create_unverified_context(); B='https://152.136.254.127'
def req(method,path,body=None,tok=None):
    h={'Content-Type':'application/json'}
    if tok: h['Authorization']='Bearer '+tok
    r=urllib.request.Request(B+path,method=method,headers=h,data=json.dumps(body).encode() if body is not None else None)
    for i in range(3):
        try:
            with urllib.request.urlopen(r,context=ctx,timeout=25) as x: return x.status,json.loads(x.read().decode())
        except urllib.error.HTTPError as e: return e.code,json.loads(e.read().decode())
        except urllib.error.URLError:
            if i==2: raise
            time.sleep(0.6*(i+1))
def ok(c,d,w):
    if c!=200 or str(d.get('code'))!='200': raise RuntimeError(w+': '+str(d)[:250])
    return d
t=ok(*req('POST','/api/v1/auth/login',{'account':'teacher1','password':'123456','tenantCode':'demo','role':'tenant'}),'login')['data']['token']
SID='f7303001dd9649709e5d8d3655bb39ba'; STU='f19bf4a7051b460589b69de13f48556c'
base={'scheduleId':SID,'courseId':'670f913ba7cd4c62873e7863d31c8bc7',
      'repeatType':2,'repeatInterval':1,'repeatDays':[1,2,3],'availableSites':5,'status':'active',
      'timeZone':'Asia/Shanghai','name':'英语-B2初级-小班课-1 · 周一 · 02:00',
      'languageType':'english','workLanguage':'','classDuration':60}
def upd(sd,ed):
    b=dict(base,startDate=sd,startTime='02:00:00',endDate=ed,endTime='02:50:00')
    return ok(*req('POST','/api/v1/schedule/update',b,t),'update '+sd)
print('update→future:',upd('2026-12-20','2027-01-20'))
print('detail:',ok(*req('GET','/api/v1/schedule/detail/'+SID,None,t),'detail')['data']['startTime'])
c,d=req('POST','/api/v1/course/booking/create',{'scheduleId':SID,'studentId':STU,'teacherId':'460948ab26bc4c72b0c9fb21e237fa5f','status':'booked'},t)
print('代订 student1:',c,json.dumps(d,ensure_ascii=False)[:250])
print('update→原时间:',upd('2026-11-23','2026-12-23'))
print('detail:',ok(*req('GET','/api/v1/schedule/detail/'+SID,None,t),'detail')['data']['startTime'])
rows=ok(*req('GET','/api/v1/course/booking/ListByScheduleId/'+SID,None,t),'list')['data']
print('记录:',[(b['bookingId'][:8],b['studentId'][:8],b['status']) for b in rows])
