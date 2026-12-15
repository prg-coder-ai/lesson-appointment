import asyncio, json
from playwright.async_api import async_playwright
from app.console.live_window import _edge_path
from app.legacy_runner import _launch_args
from app import settings as st
BASE='https://152.136.254.127'
DST='_probe_profile'
JS="""async (a) => {
  const h={'Content-Type':'application/json'}; const t=localStorage.getItem('token');
  if(t) h['Authorization']='Bearer '+t;
  const opt={method:a.method||'GET',headers:h,credentials:'include'};
  if(a.body!==undefined&&a.body!==null) opt.body=JSON.stringify(a.body);
  const r=await fetch(a.url,opt); return {status:r.status,text:(await r.text()).slice(0,6000)};
}"""
COURSES=['17a87d0ae33d4de1b35d9f782a633bf9','670f913ba7cd4c62873e7863d31c8bc7','7d1c6e88d02446baae02d169944ba432']
async def main():
  async with async_playwright() as p:
    ctx=await p.chromium.launch_persistent_context(DST,executable_path=_edge_path(),headless=True,
        args=_launch_args(st.pick_screens()),viewport={'width':1920,'height':1080},ignore_https_errors=True)
    pg=ctx.pages[0] if ctx.pages else await ctx.new_page()
    await pg.goto(BASE+'/student.html',wait_until='domcontentloaded',timeout=60000)
    async def call(path,method='GET',body=None): return await pg.evaluate(JS,{'url':path,'method':method,'body':body})
    all_s=[]
    for cid in COURSES:
      for q in ['?status=active','']:
        r=await call('/api/v1/schedule/selectByCourseId/'+cid+q)
        print('=== schedules',cid,q,'HTTP',r['status'])
        try: d=json.loads(r['text'])
        except: d=r['text']; print(r['text'][:400]); continue
        rows=d.get('data',d) if isinstance(d,dict) else d
        if isinstance(rows,list):
          for s in rows:
            print('  ',json.dumps({k:s.get(k) for k in ('scheduleId','courseId','availableSites','available_sites','status','startTime','scheduleDate','scheduleTime','teacherId')},ensure_ascii=False))
            all_s.append(s)
    for s in all_s:
      sid=s.get('scheduleId')
      if not sid: continue
      r=await call('/api/v1/course/booking/countByScheduleId/'+str(sid))
      print('count',sid,'avail=',s.get('availableSites'),'HTTP',r['status'],r['text'][:200])
    await ctx.close()
asyncio.run(main())
