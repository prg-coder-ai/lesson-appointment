import asyncio, json, shutil, os
from pathlib import Path
from playwright.async_api import async_playwright
from app.console.live_window import _edge_path
from app.legacy_runner import _launch_args
from app import settings as st
from app import settings as st

SRC = Path('state/edge-profile'); DST = Path('_probe_profile')
if DST.exists(): shutil.rmtree(DST, ignore_errors=True)
def _ignore(d, names):
    return [n for n in names if n in ('lockfile','SingletonLock','SingletonCookie','SingletonSocket','Sessions')]
def _cp(src, dst, **kw):
    try: shutil.copy2(src, dst, **kw)
    except OSError as e: print('  skip locked:', str(src)[-60:], e.winerror if hasattr(e,'winerror') else '')
shutil.copytree(SRC, DST, ignore=_ignore, copy_function=_cp)
BASE = 'https://152.136.254.127'

JS = """async (a) => {
  const h = {'Content-Type':'application/json'};
  const t = localStorage.getItem('token');
  if (t) h['Authorization'] = 'Bearer ' + t;
  const opt = {method:a.method||'GET', headers:h, credentials:'include'};
  if (a.body !== undefined && a.body !== null) opt.body = JSON.stringify(a.body);
  const r = await fetch(a.url, opt);
  const txt = await r.text();
  return {status:r.status, text:txt.slice(0,4000)};
}"""

async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            str(DST.resolve()), executable_path=_edge_path(), headless=True,
            args=_launch_args(st.pick_screens()), viewport={'width':1920,'height':1080},
            ignore_https_errors=True)
        pg = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await pg.goto(BASE + '/student.html', wait_until='domcontentloaded', timeout=60000)
        print('url=', pg.url)
        info = await pg.evaluate("""() => ({token:(localStorage.getItem('token')||'').slice(0,40),
            user:localStorage.getItem('currentUser'), keys:Object.keys(localStorage)})""")
        print('localStorage:', json.dumps(info, ensure_ascii=False)[:600])
        async def call(path, method='GET', body=None):
            return await pg.evaluate(JS, {'url':path,'method':method,'body':body})
        for name, args in [('course/list', dict(path='/api/v1/course/list')),
                           ('schedule/list', dict(path='/api/v1/schedule/list', method='POST', body={'status':'active'}))]:
            r = await call(**args)
            print('===', name, 'HTTP', r['status'])
            try: d = json.loads(r['text'])
            except: d = r['text']
            print(json.dumps(d, ensure_ascii=False)[:3000])
            if isinstance(d, dict):
                rows = d.get('data', d)
                if name=='schedule/list' and isinstance(rows, list):
                    print('  schedule count:', len(rows))
                    for s in rows[:25]:
                        print('   ', json.dumps({k:s.get(k) for k in ('scheduleId','courseId','availableSites','available_sites','status','startTime','scheduleDate','courseName')}, ensure_ascii=False))
                    globals()['schedules']=rows
                if name=='course/list' and isinstance(rows, list):
                    print('  course count:', len(rows))
                    for c in rows[:10]: print('   ', json.dumps({k:c.get(k) for k in ('courseId','courseName','name','status')}, ensure_ascii=False))
                    globals()['courses']=rows
        # 名额占用数
        for s in globals().get('schedules', [])[:25]:
            sid = s.get('scheduleId')
            if not sid: continue
            r = await call('/api/v1/course/booking/countByScheduleId/'+str(sid))
            print('count', sid, r['status'], r['text'][:200])
        await ctx.close()

asyncio.run(main())
