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
            html=(ROOT/'static/index.html').read_text();html=html.replace('src="/logo.svg"','src="data:image/svg+xml;base64,'+base64.b64encode((ROOT/'static/logo.svg').read_bytes()).decode()+'"');html=html.replace('<link rel="stylesheet" href="/style.css">','<style>'+ (ROOT/'static/style.css').read_text()+'</style>').replace('<script src="/app.js" defer></script>','<script>'+ (ROOT/'static/app.js').read_text()+'</script>')
            page.set_content(html);page.get_by_text('今天想了解什么？').wait_for();page.screenshot(path=str(out/'01-home.png'),full_page=True)
            for route,title in [('chat','今天想了解什么？'),('search','知识检索'),('library','知识库管理'),('analysis','知识分析'),('teach','教学助手'),('system','系统中心')]:
                page.locator('nav button[data-page='+route+']').click();page.get_by_role('heading',name=title,exact=True).wait_for()
                if route=='chat':
                    page.screenshot(path=str(out/'02-chat.png'),full_page=True);page.locator('#show-examples').click();page.locator('[data-example="0"]').click();page.locator('#send').click();page.get_by_text('未完成生成：本地生成模型未就绪。',exact=False).wait_for(timeout=10000);assert page.locator('.evidence-item').count()>=2;page.screenshot(path=str(out/'03-evidence.png'),full_page=True)
                if route=='search':
                    page.locator('#search-q').fill('课程学时');page.locator('#search-start').fill('2025-01-01');page.locator('#search-end').fill('2025-12-31');page.locator('#run-search').click();page.locator('.resultcard').first.wait_for();assert '2022年合成课程方案' not in page.locator('#search-results').inner_text();page.screenshot(path=str(out/'04-search.png'),full_page=True)
                if route=='library':
                    page.screenshot(path=str(out/'05-library.png'),full_page=True);page.locator('#files').set_input_files({'name':'browser-test.txt','mimeType':'text/plain','buffer':'浏览器合成导入：总学时为48学时。'.encode()});page.locator('input[name=date]').fill('2025');page.locator('input[name=synthetic]').check();page.locator('#import-btn').click();page.get_by_text('browser-test.txt',exact=True).wait_for(timeout=10000)
                if route=='analysis':page.screenshot(path=str(out/'06-analysis.png'),full_page=True)
                if route=='teach':page.screenshot(path=str(out/'07-teach.png'),full_page=True)
                if route=='system':page.get_by_text('可用内存',exact=True).wait_for();page.screenshot(path=str(out/'08-system.png'),full_page=True)
            assert not errors,errors
            page.set_viewport_size({'width':1366,'height':768});page.locator('nav button[data-page=chat]').click();page.locator('#new-chat').click();page.get_by_text('今天想了解什么？').wait_for();assert page.evaluate('document.documentElement.scrollWidth <= innerWidth');page.screenshot(path=str(out/'09-home-1366.png'),full_page=True)
            browser.close();print('Browser smoke: all six pages, date-filter search, evidence panel without LLM, import, resource metrics, 1366px layout passed; no browser JS errors.')
    finally:p.terminate();p.wait(timeout=10)
