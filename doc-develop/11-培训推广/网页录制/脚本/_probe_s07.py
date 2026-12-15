# E05_S07 端到端探针：复制常驻 profile，真实页面跑完整时间轴（含候补提交）
import asyncio, json, shutil
from pathlib import Path
from playwright.async_api import async_playwright
from app import settings as cfg
from app.console.live_window import _edge_path
from app.legacy_runner import _launch_args, run_timeline
from app.config_loader import load_raw_shot

SRC=Path('state/edge-profile'); DST=Path('_probe_profile')
if DST.exists(): shutil.rmtree(DST, ignore_errors=True)
def _ig(d,names): return [n for n in names if n in ('lockfile','SingletonLock','SingletonCookie','SingletonSocket','Sessions')]
def _cp(s,d,**kw):
    try: shutil.copy2(s,d,**kw)
    except OSError: pass
shutil.copytree(SRC,DST,ignore=_ig,copy_function=_cp)
cfg.NARRATION=False
BASE='https://152.136.254.127'

async def main():
    raw=load_raw_shot('E05_S07')
    async with async_playwright() as p:
        ctx=await p.chromium.launch_persistent_context(str(DST.resolve()),executable_path=_edge_path(),headless=True,
            args=_launch_args(cfg.pick_screens()),viewport={'width':1920,'height':1080},ignore_https_errors=True)
        pg=ctx.pages[0] if ctx.pages else await ctx.new_page()
        await pg.add_init_script(path=str(cfg.BASE_DIR/'overlay.js'))
        await pg.add_init_script('window.__SHOT_ID__="E05_S07";')
        await pg.goto(BASE+'/student.html',wait_until='domcontentloaded',timeout=60000)
        await pg.wait_for_timeout(2000)
        checks={}
        params={'shot':'E05_S07','url':BASE,'account':'student1','password':'',
                'tenantCode':'demo','role':'student'}
        t0,target,steps,error=await run_timeline(pg,raw,params,checks,notify=None,shot='E05_S07')
        print('error=',error)
        print('steps=',len(steps),'target=',target)
        for s in steps: print(f"  {s['at']:<5} {s['action']:<14} {s['label']} spent={s['spent']}")
        print('texts=',json.dumps(checks.get('texts',{}),ensure_ascii=False))
        print('final=',json.dumps(await pg.evaluate("""() => {
          const ids=['bookBtn','waitBtn','cancelBtn','refreshBtn'];
          const o={}; ids.forEach(i=>{const e=document.getElementById(i); o[i]=e?e.style.display:null});
          const r=document.getElementById('now_availableSites'); o.remaining=r?{value:r.value,data:r.dataset.remaining}:null;
          o.toast=(document.getElementById('mf-toast')||{}).innerText||'';
          return o;}"""),ensure_ascii=False))
        await ctx.close()
asyncio.run(main())
