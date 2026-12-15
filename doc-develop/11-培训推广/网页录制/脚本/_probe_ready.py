import asyncio, json
from playwright.async_api import async_playwright
from app.console.live_window import _edge_path
from app.legacy_runner import _launch_args
from app import settings as st
BASE='https://152.136.254.127'
async def main():
  async with async_playwright() as p:
    ctx=await p.chromium.launch_persistent_context('_probe_profile',executable_path=_edge_path(),headless=True,
        args=_launch_args(st.pick_screens()),viewport={'width':1920,'height':1080},ignore_https_errors=True)
    pg=ctx.pages[0] if ctx.pages else await ctx.new_page()
    await pg.goto(BASE+'/student.html',wait_until='domcontentloaded',timeout=60000)
    await pg.wait_for_timeout(2200)
    await pg.locator('div.menu-item[key="booking"]').click()
    await pg.locator('#courseCardList .course-card').first.wait_for(state='visible',timeout=20000)
    await pg.wait_for_timeout(1200)
    print('cards:', await pg.locator('#courseCardList .course-card').count())
    await pg.locator('#courseCardList .course-card').nth(1).click()
    await pg.wait_for_timeout(1200)
    vals=await pg.locator('#scheduleSelect option').evaluate_all('(els)=>els.map(e=>e.value)')
    txts=await pg.locator('#scheduleSelect option').all_text_contents()
    print('options:',list(zip(vals,txts)))
    await pg.select_option('#scheduleSelect', index=1)
    await pg.wait_for_timeout(1800)
    print('state:', json.dumps(await pg.evaluate("""() => {
      const ids=['bookBtn','waitBtn','cancelBtn','deleteBtn','refreshBtn','previewBtn'];
      const o={}; ids.forEach(i=>{const e=document.getElementById(i); o[i]=e?{display:e.style.display,disabled:e.disabled,title:e.title,text:(e.innerText||'').slice(0,30)}:null});
      const r=document.getElementById('now_availableSites'); o.remaining=r?{value:r.value,data:r.dataset.remaining}:null;
      o.quotaText=(document.getElementById('quotaText')||{}).innerText||'';
      o.scheduleId=(document.getElementById('scheduleId')||{}).value||'';
      return o;}"""), ensure_ascii=False))
    await ctx.close()
asyncio.run(main())
