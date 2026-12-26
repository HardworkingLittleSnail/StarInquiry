"""Development test; requires Playwright + Chromium (not needed by end users)."""
import os,sys,tempfile,subprocess,time,urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1];out=ROOT/'docs'/'screenshots';out.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory() as data:
    p=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8765'],cwd=ROOT,env=dict(os.environ,STAR_DATA=data),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for i in range(100):
            try:
                urllib.request.urlopen('http://127.0.0.1:8765/api/health',timeout=1).close();break
            except Exception:time.sleep(.2)
        else:raise RuntimeError('Server startup failed')
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH','/usr/bin/chromium'),args=['--no-sandbox']);page=browser.new_page(viewport={'width':1440,'height':1000},device_scale_factor=1);errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            # Test-only transport: render the actual static assets in about:blank,
            # bridge fetch requests to the real backend; no direct navigation.
            import httpx,base64
            def forward(payload):
                with httpx.Client(trust_env=False,timeout=20) as client:
                    files=[];form={}
                    for k,v in payload.get('form',[]):
                        if isinstance(v,dict):files.append((k,(v['name'],base64.b64decode(v['data']),v['type'])))
                        else:form[k]=v
                    kw={'headers':payload.get('headers',{})}
                    if files:kw.update(files=files,data=form)
                    elif payload.get('body') is not None:kw['content']=payload['body']
                    r=client.request(payload['method'],'http://127.0.0.1:8765'+payload['url'],**kw)
                    return {'status':r.status_code,'body':r.text,'type':r.headers.get('content-type','text/plain')}
            page.expose_function('testFetch',forward)
            page.evaluate("""()=>{window.fetch=async (url,opts={})=>{let p={url,method:opts.method||'GET',headers:opts.headers||{}};if(opts.body instanceof FormData){p.form=[];for(let [k,v] of opts.body){if(v instanceof File){let a=new Uint8Array(await v.arrayBuffer());let s='';for(let x of a)s+=String.fromCharCode(x);p.form.push([k,{name:v.name,type:v.type,data:btoa(s)}])}else p.form.push([k,v])}}else p.body=opts.body;let r=await testFetch(p);return new Response(r.body,{status:r.status,headers:{'Content-Type':r.type}})};}""")
            html=(ROOT/'static/index.html').read_text();html=html.replace('src="/logo.svg"','src="data:image/svg+xml;base64,'+base64.b64encode((ROOT/'static/logo.svg').read_bytes()).decode()+'"');html=html.replace('<link rel="stylesheet" href="/style.css?v=5.7.0">','<style>'+ (ROOT/'static/style.css').read_text()+'</style>').replace('<script src="/app.js?v=5.7.0" defer></script>','<script>'+ (ROOT/'static/app.js').read_text()+'</script>')
            page.set_content(html);page.get_by_text('今天想了解什么？').wait_for();page.wait_for_function('catalogLoaded');page.screenshot(path=str(out/'v57-home.png'))
            def ask(q,n):
                page.locator('#question').fill(q);page.locator('#send').click();page.wait_for_function(f"document.querySelectorAll('.chat-turn').length === {n} && !document.querySelector('#send').disabled",timeout=15000)
            ask('2025年发生了什么？',1)
            assert page.locator('.answer-status').filter(has_text='资料摘录').count()==1
            assert '未调用大模型' not in page.locator('.assistant-message .message').inner_text()
            assert '不是完整年度清单' in page.locator('.answer-status').filter(has_text='已收录事件').get_attribute('title')
            assert not page.locator('#evidence').is_visible();assert page.locator('.source-action').count()==1
            ask('2026年发生了什么？',2)
            assert page.locator('.user-message').count()==2;assert not page.locator('#evidence').is_visible();assert page.locator('#question').is_visible();page.screenshot(path=str(out/'v57-chat.png'))
            page.locator('[data-evidence-turn="0"]').click();assert page.locator('#evidence').is_visible();assert page.locator('.evidence-item').count()>=1;page.screenshot(path=str(out/'v57-evidence.png'));page.keyboard.press('Escape');assert not page.locator('#evidence').is_visible()
            page.locator('#side-new').click();page.get_by_text('今天想了解什么？').wait_for();page.wait_for_function('catalogLoaded');assert page.locator('.chat-turn').count()==0;assert page.locator('.session-title').count()==1
            page.locator('.session-title').first.click();page.wait_for_function("document.querySelectorAll('.chat-turn').length===2");assert not page.locator('#evidence').is_visible()
            page.locator('.session-more').first.click();page.locator('#session-name').fill('年度回顾');page.locator('#rename-session button[type=submit], #rename-session button.primary').click();page.locator('.session-title').filter(has_text='年度回顾').wait_for()
            # reset client state and fetch persisted conversation again
            page.evaluate("resetThread(); loadSessions(); go('chat')");page.locator('.session-title').filter(has_text='年度回顾').wait_for();page.locator('.session-title').filter(has_text='年度回顾').click();page.wait_for_function("document.querySelectorAll('.chat-turn').length===2")
            page.locator('#session-filter').fill('not-a-real-title');assert page.locator('.session-title').count()==0;page.locator('#session-filter').fill('年度回顾');assert page.locator('.session-title').count()==1;page.locator('#session-filter').fill('');
            page.locator('.session-more').first.click();assert page.locator('#export-session').is_visible();page.evaluate("window.savedMarkdown=''; saveText=(name,text)=>{window.savedMarkdown=text}");page.locator('#export-session').click();page.wait_for_function("window.savedMarkdown?.includes('2025年') && window.savedMarkdown?.includes('2026年') && window.savedMarkdown?.includes('未调用大模型')");page.locator('#close-modal').click();
            page.locator('[data-evidence-turn="0"]').click();page.locator('#evidence [data-chunk]').first.click();page.locator('.selected-passage').wait_for();assert page.locator('.selected-passage').count()==1;page.locator('#close-modal').click();page.keyboard.press('Escape');
            page.locator('nav button[data-page=analysis]').click();page.locator('#timeline-year').wait_for();page.wait_for_function("document.querySelector('.timeline-scroll').scrollHeight > document.querySelector('.timeline-scroll').clientHeight"); before=page.locator('.analysis-form').bounding_box()['height'];page.locator('.timeline-scroll').evaluate('(el)=>el.scrollTop=el.scrollHeight');assert page.locator('.analysis-form').bounding_box()['height']==before;page.screenshot(path=str(out/'v57-analysis.png'));page.locator('#timeline-year').select_option('2025');assert '2025' in page.locator('#timeline-list').inner_text()
            page.locator('nav button[data-page=library]').click();page.locator('#new-kb').wait_for();assert '份资料' not in page.locator('.tile').first.inner_text();assert '片段数' not in page.locator('.table').inner_text();assert page.locator('#library-rows tr').count()==20;page.locator('#lib-next').click();assert '第 2 /' in page.locator('#library-pager').inner_text();page.locator('#library-query').fill('国防教育法');assert page.locator('#library-rows tr').count()>=1;assert '国防教育法' in page.locator('#library-rows').inner_text();page.locator('#library-query').fill('无匹配的测试资料');assert '没有匹配' in page.locator('#library-rows').inner_text();page.locator('#library-query').fill('');page.locator('#library-kind').select_option('synthetic');assert page.locator('#library-rows tr').count()==4;page.locator('#library-kind').select_option('');page.locator('#library-query').fill('');assert not page.locator('#import-form').is_visible();page.locator('#import-disclosure summary').click();assert page.locator('#import-form').is_visible();page.locator('#import-disclosure summary').click();page.evaluate("document.querySelector('#toast').classList.remove('show'); window.scrollTo(0,0)");page.screenshot(path=str(out/'v57-library.png'));
            for route,title in [('search','知识检索'),('teach','教学助手'),('system','系统中心')]:
                page.locator('nav button[data-page='+route+']').click();page.get_by_role('heading',name=title,exact=True).wait_for()
            page.locator('nav button[data-page=search]').click();page.locator('#search-q').fill('国防教育');page.locator('#run-search').click();page.locator('.search-hit').first.wait_for();assert page.evaluate('document.documentElement.scrollWidth <= innerWidth');assert page.locator('.search-hit').nth(1).bounding_box()['y']>page.locator('.search-hit').first.bounding_box()['y'];page.locator('[data-select-doc]').first.check();assert page.locator('#ask-selected').is_enabled();page.screenshot(path=str(out/'v57-search.png'));page.locator('#ask-selected').click();page.locator('#selected-scope').wait_for();assert '所选资料' in page.locator('#selected-scope').inner_text()
            page.locator('nav button[data-page=analysis]').click();page.locator('#doc-a').select_option(index=1);page.locator('#analysis-overview').click();page.locator('.overview-excerpt').first.wait_for();page.locator('#timeline-field').select_option('event_start');page.screenshot(path=str(out/'v57-analysis.png'))
            # Compare two existing synthetic teaching plans with actual original passages.
            with httpx.Client(trust_env=False) as client:
                all_docs=client.get('http://127.0.0.1:8765/api/documents').json();demo=[x for x in all_docs if x['synthetic'] and '课程方案' in x['title']]
            assert len(demo)>=2
            page.locator('#analysis-mode').select_option('compare');page.locator('#doc-a').select_option(demo[0]['id']);page.locator('#doc-b').select_option(demo[1]['id']);page.locator('#analysis-overview').click();page.locator('.compare-tabs').wait_for();page.locator('[data-compare-kind=unmatched_a]').click();page.locator('#comparison-detail').wait_for();assert page.locator('#comparison-detail').inner_text();assert page.evaluate('document.documentElement.scrollWidth <= innerWidth');page.locator('[data-compare-kind=aligned]').click();page.screenshot(path=str(out/'v57-comparison.png'))
            page.locator('nav button[data-page=teach]').click();page.locator('#teach-doc').select_option(index=1);page.locator('#teach-run').click();page.locator('#reveal-answer').wait_for();page.locator('#reveal-answer').click();page.locator('#review-again').click();page.wait_for_function("document.querySelector('#study-result').innerText.includes('需要复习') && document.querySelector('#study-result').innerText.includes('复习 1 次')");page.screenshot(path=str(out/'v57-teach.png'))
            page.locator('nav button[data-page=system]').click();page.locator('#run-diagnostic').click();page.locator('.diagnostic-grid').wait_for();assert '数据库' in page.locator('.diagnostic-grid').inner_text();page.screenshot(path=str(out/'v57-system.png'))
            page.set_viewport_size({'width':1366,'height':768});page.locator('nav button[data-page=chat]').click();page.locator('#question').wait_for();assert page.evaluate('document.documentElement.scrollWidth <= innerWidth');assert page.locator('#question').is_visible();page.screenshot(path=str(out/'v57-chat-1366.png'))
            assert not errors,errors
            browser.close();print('V5.6 UI integration: real backend bridge; 2 turns, hidden evidence, per-turn evidence, new session, persisted history, rename, timeline scroll and filter, library counters, six modules and 1366 layout, conversation search and export, passage positioning, library filtering and pagination, collapsed upload form, vertically stacked search results, selected-document question, chapter overview, event timeline, saved source practice and system diagnostics passed.')
    finally:p.terminate();p.wait(timeout=10)
