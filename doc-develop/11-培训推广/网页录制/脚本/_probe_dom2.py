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
    await pg.wait_for_timeout(2500)
    print('url=',pg.url)
    # 切课程预约
    await pg.locator('div.menu-item[key="booking"]').click()
    await pg.wait_for_timeout(2000)
    print('course cards:', await pg.locator('#courseCardList .course-card').count())
    for i in range(await pg.locator('#courseCardList .course-card').count()):
        t=(await pg.locator('#courseCardList .course-card').nth(i).inner_text())
        print('  card',i,repr(t[:160]))
    # 点第一张
    await pg.locator('#courseCardList .course-card').first.click()
    await pg.wait_for_timeout(1500)
    opts=await pg.locator('#scheduleSelect option').all_text_contents()
    vals=await pg.locator('#scheduleSelect option').evaluate_all('(els)=>els.map(e=>e.value)')
    print('schedule options:',list(zip(vals,opts)))
    print('buttons:', await pg.evaluate("""() => {
      const ids=['bookBtn','waitBtn','cancelBtn','deleteBtn','refreshBtn','previewBtn'];
      const o={}; ids.forEach(i=>{const e=document.getElementById(i); o[i]=e?{display:e.style.display,disabled:e.disabled,title:e.title,text:e.innerText.slice(0,40)}:null});
      const r=document.getElementById('now_availableSites');
      o.remaining=r?{value:r.value,data:r.dataset.remaining}:null;
      return o; }"""))
    await ctx.close()
asyncio.run(main())
