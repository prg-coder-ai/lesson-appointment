import asyncio, json
from playwright.async_api import async_playwright
from app.console.live_window import _edge_path
from app.legacy_runner import _launch_args
from app import settings as st
BASE='https://152.136.254.127'
JS="""async (a) => {
  const h={'Content-Type':'application/json'}; const t=localStorage.getItem('token');
  if(t) h['Authorization']='Bearer '+t;
  const opt={method:a.method||'GET',headers:h,credentials:'include'};
  if(a.body!==undefined&&a.body!==null) opt.body=JSON.stringify(a.body);
  const r=await fetch(a.url,opt); return {status:r.status,text:(await r.text()).slice(0,5000)};
}"""
SIDS={'2435e744c17c41399e66cfa5b508c45b':'英语-小班课-2 21:00','f3e0aa5cec064ab3b92532dfe52b13b3':'英语-小班课-2 23:00','f7303001dd9649709e5d8d3655bb39ba':'英语-小班课-1 02:00'}
async def main():
  async with async_playwright() as p:
    ctx=await p.chromium.launch_persistent_context('_probe_profile',executable_path=_edge_path(),headless=True,
        args=_launch_args(st.pick_screens()),viewport={'width':1920,'height':1080},ignore_https_errors=True)
    pg=ctx.pages[0] if ctx.pages else await ctx.new_page()
    await pg.goto(BASE+'/student.html',wait_until='domcontentloaded',timeout=60000)
    async def call(path,method='GET',body=None): return await pg.evaluate(JS,{'url':path,'method':method,'body':body})
    for sid,name in SIDS.items():
      r=await call('/api/v1/course/booking/ListByScheduleId/'+sid)
      print('===',name,sid,r['status'])
      try:
        d=json.loads(r['text']); rows=d.get('data',[])
        print('  count',len(rows))
        for b in rows: print('   ',json.dumps({k:b.get(k) for k in ('bookingId','studentId','status','createTime')},ensure_ascii=False))
      except Exception as e: print(r['text'][:300])
    # 当前学生自己的预订列表
    r=await call('/api/v1/course/booking/list','POST',{'userRole':'student','userId':'f19bf4a7051b460589b69de13f48556c'})
    print('=== my booking list',r['status'],r['text'][:1500])
    await ctx.close()
asyncio.run(main())
