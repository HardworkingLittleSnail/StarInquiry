import os, sys, json, time, uuid, asyncio, threading, subprocess, platform, shutil, re
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
import httpx, psutil
from . import engine as e
from . import knowledge as k
from . import workspace as w
from . import answer_style as style
ROOT=e.ROOT; BASE='http://127.0.0.1:8081'; tasks={}; cancellations={}; gen_lock=asyncio.Lock(); heavy_lock=asyncio.Lock(); proc=None; model_name=''; traces={}

@asynccontextmanager
async def lifespan(app):
    e.init();e.seed();k.seed_starter();yield
    if proc and proc.poll() is None:proc.terminate()
app=FastAPI(title='星火知询',lifespan=lifespan)
@app.middleware('http')
async def local_only(req,call_next):
    host=req.headers.get('host','').split(':')[0]; origin=req.headers.get('origin','')
    if host not in ('127.0.0.1','localhost','testserver') or (origin and origin not in ('http://127.0.0.1:8765','http://localhost:8765','http://testserver')):
        from fastapi.responses import JSONResponse
        return JSONResponse({'detail':'仅允许本机访问'},403)
    return await call_next(req)

async def llm_health():
    try:
        async with httpx.AsyncClient(timeout=1.5,trust_env=False) as c:
            r=await c.get(BASE+'/health');return r.status_code==200
    except Exception:return False

def model_files():
    out=[]
    for p in (ROOT/'models').glob('*.gguf'):
        try:
            with p.open('rb') as f:
                if p.stat().st_size>100*2**20 and f.read(4)==b'GGUF':out.append(p.name)
        except OSError:pass
    return sorted(out)
@app.get('/api/health')
async def health():
    with e.connect() as c:
        info={k:c.execute('SELECT count(*) FROM '+t).fetchone()[0] for k,t in [('documents','docs'),('chunks','chunks'),('kbs','kbs')]};info['version']=c.execute("SELECT value FROM meta WHERE key='version'").fetchone()[0]; info['vectors']=c.execute('SELECT count(*) FROM chunks WHERE vec IS NOT NULL').fetchone()[0]
    return dict(info,app_id='star-inquiry-v5',release='5.7.0',model_ready=await llm_health(),model=model_name or '未由本程序加载',model_files=model_files(),runtime_backend=runtime_profile().get('actual_backend','cpu'),embedding=e.SEM.available('embedding'),reranker=e.SEM.available('reranker'),semantic_error=e.SEM.error,busy=heavy_lock.locked())
@app.get('/api/setup/status')
def setup_status():
    try:return json.loads((ROOT/'data'/'setup-status.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):return {'state':'not_started','components':{}}
@app.get('/api/system/resources')
async def resources():
    mem=psutil.virtual_memory();disk=psutil.disk_usage(str(ROOT));return {'cpu':psutil.cpu_percent(),'cores':psutil.cpu_count(logical=False),'threads':psutil.cpu_count(),'ram_total':round(mem.total/2**30,2),'ram_available':round(mem.available/2**30,2),'ram_percent':mem.percent,'disk_free':round(disk.free/2**30,2),'platform':platform.platform(),'model_ready':await llm_health(),'busy':heavy_lock.locked()}
@app.get('/api/knowledge/coverage')
def knowledge_coverage():return k.coverage()
@app.post('/api/knowledge/import-pack')
async def knowledge_import(req:Request):
    raw=await req.body()
    if len(raw)>20*1024*1024:raise HTTPException(413,'知识包不得超过20 MB，请分批导入')
    try:
        payload=json.loads(raw)
        async with heavy_lock:return await asyncio.to_thread(k.import_pack,payload)
    except (ValueError,TypeError) as ex:raise HTTPException(400,str(ex))
@app.get('/api/kbs')
def kbs():
    with e.connect() as c:return [dict(r) for r in c.execute('SELECT k.*,count(d.id) AS count FROM kbs k LEFT JOIN docs d ON d.kb=k.id GROUP BY k.id ORDER BY k.name')]
@app.post('/api/kbs')
async def add_kb(req:Request):
    b=await req.json();name=str(b.get('name','')).strip()[:80]
    if not name:raise HTTPException(400,'请输入名称')
    try:
        with e.connect() as c:c.execute('INSERT INTO kbs VALUES(?,?)',(uuid.uuid4().hex,name))
    except Exception:raise HTTPException(409,'知识库名称已存在')
    return {'ok':True}
@app.get('/api/documents')
def docs():
    with e.connect() as c:return [dict(r) for r in c.execute('SELECT d.*,k.name AS kb_name,count(c.id) AS chunks FROM docs d JOIN kbs k ON d.kb=k.id LEFT JOIN chunks c ON c.doc=d.id GROUP BY d.id ORDER BY d.created DESC')]
@app.get('/api/documents/{id}/source')
def source(id:str):
    with e.connect() as c:r=c.execute('SELECT title,path FROM docs WHERE id=?',(id,)).fetchone()
    if not r:raise HTTPException(404,'资料不存在')
    path=e.DATA/'originals'/r['path']
    if not path.is_file():raise HTTPException(404,'原文件已丢失，索引可能仍可查看')
    return FileResponse(path,filename=r['title'])
@app.get('/api/documents/{id}/preview')
def preview(id:str):
    with e.connect() as c:
        if not c.execute('SELECT 1 FROM docs WHERE id=?',(id,)).fetchone():raise HTTPException(404,'资料不存在')
        return [dict(x) for x in c.execute('SELECT id,section,page,text FROM chunks WHERE doc=? ORDER BY ordinal',(id,))]
@app.patch('/api/documents/{id}/metadata')
async def metadata(id:str,req:Request):
    b=await req.json()
    try:
        start,end=e.date_range(b.get('date',''));es,ee=e.date_range(b.get('event',''));vs,_=e.date_range(b.get('valid_from',''));_,ve=e.date_range(b.get('valid_to',''))
        if vs and ve and vs>ve:raise ValueError('生效时间区间无效')
    except (ValueError,TypeError) as ex:raise HTTPException(400,str(ex))
    async with heavy_lock:
        with e.connect() as c:
            d=c.execute('SELECT synthetic,kb,sha FROM docs WHERE id=?',(id,)).fetchone()
            if not d:raise HTTPException(404,'资料不存在')
            source=str(b.get('source','')).strip();license=str(b.get('license','')).strip();synthetic=bool(b.get('synthetic',d['synthetic']))
            kb=b.get('kb',d['kb'])
            if not isinstance(kb,str) or not c.execute('SELECT 1 FROM kbs WHERE id=?',(kb,)).fetchone():raise HTTPException(400,'目标知识库不存在')
            if c.execute('SELECT 1 FROM docs WHERE kb=? AND sha=? AND id!=?',(kb,d['sha'],id)).fetchone():raise HTTPException(409,'目标知识库已存在相同资料，未移动或覆盖')
            if not synthetic and (not source or not license):raise HTTPException(400,'真实资料必须提供来源及公开使用许可')
            c.execute('UPDATE docs SET start=?,end=?,event_start=?,event_end=?,valid_start=?,valid_end=?,source=?,license=?,synthetic=?,kb=? WHERE id=?',(start,end,es,ee,vs,ve,source or '团队合成',license or '合成教学演示',int(synthetic),kb,id));c.execute("UPDATE meta SET value=value+1 WHERE key='version'")
    return {'ok':True}

@app.delete('/api/documents/{id}')
async def delete(id:str):
    async with heavy_lock:
        with e.connect() as c:
            row=c.execute('SELECT path FROM docs WHERE id=?',(id,)).fetchone()
            if not row:raise HTTPException(404,'资料不存在')
            c.execute('DELETE FROM docs WHERE id=?',(id,));c.execute("UPDATE meta SET value=value+1 WHERE key='version'")
        (e.DATA/'originals'/row['path']).unlink(missing_ok=True)
    return {'ok':True}
@app.post('/api/documents/import')
async def import_docs(files:list[UploadFile]=File(...),kb:str=Form('main'),date:str=Form(''),event:str=Form(''),valid_from:str=Form(''),valid_to:str=Form(''),source:str=Form(''),license:str=Form(''),synthetic:bool=Form(False)):
    if len(files)>20:raise HTTPException(400,'每批最多20份')
    results=[]
    async with heavy_lock:
        for f in files:
            raw=await f.read(50*1024*1024+1)
            try:results.append(await asyncio.to_thread(e.add_doc,f.filename,raw,kb,source,license,synthetic,date,event,valid_from,valid_to))
            except Exception as exc:results.append({'title':f.filename,'error':str(exc)})
    return {'results':results}
@app.post('/api/reindex')
async def reindex(missing_only:bool=False):
    if not e.SEM.available('embedding'):raise HTTPException(400,'请先安装 BGE 检索模型')
    def run():
        with e.LOCK,e.connect() as c:
            count=0;last=''
            while True:
                batch=c.execute('SELECT c.id,c.text,c.section,d.title FROM chunks c JOIN docs d ON c.doc=d.id WHERE c.id>?'+(' AND c.vec IS NULL' if missing_only else '')+' ORDER BY c.id LIMIT 8',(last,)).fetchall()
                if not batch:break
                v=e.SEM.embed([x['title']+' '+x['section']+' '+x['text'] for x in batch])
                if v is None:raise ValueError(e.SEM.error or '向量模型不可用')
                c.executemany('UPDATE chunks SET vec=? WHERE id=?',[(z.tobytes(),x['id']) for x,z in zip(batch,v)])
                c.execute("UPDATE meta SET value=value+1 WHERE key='version'");c.commit();count+=len(batch);last=batch[-1]['id']
            return count
    async with heavy_lock:
        try:return {'indexed':await asyncio.to_thread(run)}
        except Exception as ex:raise HTTPException(400,str(ex))

def check(b):
    if not isinstance(b,dict):raise ValueError('请求格式不正确')
    q=str(b.get('question','')).strip()
    if not q or len(q)>1500:raise ValueError('请输入 1–1500 字的问题')
    for k in ('kb_ids','doc_ids'):
        if k in b and (not isinstance(b[k],list) or len(b[k])>100 or any(not isinstance(x,str) for x in b[k])):raise ValueError('资料范围格式不正确')
    b['question']=q
    if 'formal_only' not in b:b['formal_only']=True
    if b.get('answer_mode','strict') not in ('strict','enhanced','general'):raise ValueError('未知问答模式')
    if b.get('prior_question'):b['prior_question']=str(b['prior_question'])[:400]
    raw_tf=b.get('time_filter') or {}
    if not isinstance(raw_tf,dict):raise ValueError('时间范围格式不正确')
    tf=dict(raw_tf);tf.pop('inferred',None)
    if tf.get('field','publication') not in ('publication','event','validity'):raise ValueError('未知时间字段')
    for key in ('start','end'):
        if tf.get(key) and not isinstance(tf[key],str):raise ValueError('日期必须为文本')
        if tf.get(key):e.date_range(tf[key])
    if tf.get('start') and tf.get('end') and e.date_range(tf['start'])[0]>e.date_range(tf['end'])[1]:raise ValueError('起始日期不得晚于结束日期')
    b['time_filter']=tf
    if tf.get('field','publication')=='publication':
        years=re.findall(r'(?<!\d)(20\d{2})年(?:版|发布|的教学|课程)',q)
        if len(set(years))==1:
            year=years[0]
            if not tf.get('start') and not tf.get('end'):
                tf=dict(tf,start=year+'-01-01',end=year+'-12-31');b['time_filter']=tf
            elif (tf.get('start') and e.date_range(tf['start'])[0]>year+'-12-31') or (tf.get('end') and e.date_range(tf['end'])[1]<year+'-01-01'):
                raise ValueError('问题中的版本年份与手动选择的发布日期范围冲突，请确认后重试')
    return e.normalize_request(b)
@app.post('/api/search')
async def search(req:Request):
    try:
        b=check(await req.json());mode=b.get('retrieval','hybrid');limit=b.get('limit',20)
        if mode not in ('hybrid','keyword','semantic') or not isinstance(limit,int) or not 1<=limit<=60:raise ValueError('检索方式或数量无效')
        async with heavy_lock:
            v,rows=await asyncio.to_thread(e.scope_rows,b,True)
            r=await asyncio.to_thread(e.rank,b['question'],rows,mode,limit)
        return {'results':r,'version':v,'eligible':len(rows),'semantic_used':any(d['semantic'] is not None for d in r),'scope':b['time_filter'],'candidate_count':len(rows)}
    except ValueError as ex:raise HTTPException(400,str(ex))
# Conversations are persisted on disk, independent of model and knowledge installation.
@app.get('/api/conversations')
def conversations():
    with e.connect() as c:return [dict(x) for x in c.execute('SELECT * FROM conversations ORDER BY updated DESC,rowid DESC')]
@app.post('/api/conversations')
async def conversation_create(req:Request):
    b=await req.json();title=str(b.get('title','')).strip()[:80] or '新对话';cid=uuid.uuid4().hex
    with e.connect() as c:c.execute('INSERT INTO conversations(id,title) VALUES(?,?)',(cid,title))
    return {'id':cid,'title':title}
@app.get('/api/conversations/{cid}')
def conversation_read(cid:str):
    with e.connect() as c:
        r=c.execute('SELECT * FROM conversations WHERE id=?',(cid,)).fetchone()
        if not r:raise HTTPException(404,'对话不存在')
        turns=[json.loads(x['result']) for x in c.execute('SELECT h.result FROM conversation_turns t JOIN history h ON h.id=t.history_id WHERE t.conversation_id=? ORDER BY t.seq',(cid,))]
        return dict(r,turns=turns)
@app.patch('/api/conversations/{cid}')
async def conversation_rename(cid:str,req:Request):
    b=await req.json();title=str(b.get('title','')).strip()[:80]
    if not title:raise HTTPException(400,'名称不能为空')
    with e.connect() as c:
        if not c.execute('UPDATE conversations SET title=? WHERE id=?',(title,cid)).rowcount:raise HTTPException(404,'对话不存在')
    return {'ok':True}
@app.delete('/api/conversations/{cid}')
def conversation_delete(cid:str):
    if heavy_lock.locked():raise HTTPException(409,'请先结束当前问答')
    with e.connect() as c:
        c.execute('DELETE FROM history WHERE id IN (SELECT history_id FROM conversation_turns WHERE conversation_id=?)',(cid,))
        c.execute('DELETE FROM conversations WHERE id=?',(cid,))
    return {'ok':True}
def is_followup(q):
    return bool(re.search(r'^(?:那|那么|其中|它|它们|他们|这些|那些|上述|前面|刚才|还有|继续|再说|请继续|请详细|详细|为什么呢|怎么理解|具体呢|然后|呢|其主要|该项|该法|这项|这条|这种|这是什么意思)|(?:这个|这项|该项|该法|其主要|有什么区别|再解释|具体是什么|还有哪些)',q) or re.fullmatch(r'(?:为什么|为什么会这样|具体内容是什么|有什么意义|有什么影响|能举个例子吗|具体说说|再详细一点)[？?。！!呢吗]*',q))

def conversation_context(b):
    cid=b.get('conversation_id')
    for key in ('_retrieval_question','_dialogue_context','_dialogue_questions'):b.pop(key,None)
    b.pop('prior_question',None)
    if not cid:return
    if not isinstance(cid,str):raise ValueError('对话编号无效')
    with e.connect() as c:
        if not c.execute('SELECT 1 FROM conversations WHERE id=?',(cid,)).fetchone():raise ValueError('对话不存在')
        rows=list(c.execute('SELECT h.question,h.result FROM conversation_turns t JOIN history h ON h.id=t.history_id WHERE t.conversation_id=? ORDER BY t.seq DESC LIMIT 30',(cid,)))
    # Only use prior questions for contextual retrieval; old answers never become evidence.
    b.pop('prior_question',None)
    for key in ('_retrieval_question','_dialogue_context','_dialogue_questions'):b.pop(key,None)
    if rows:
        q=b['question'];follow=is_followup(q)
        if follow and not re.search(r'(?<!\d)(?:19|20)\d{2}(?!\d)|今年|去年',q):
            anchor=next((x['question'] for x in rows if not is_followup(x['question'])),rows[0]['question'])
            b['prior_question']=anchor[:400]
            year=e.event_year(anchor)
            if year and any(w in q for w in ('活动','事件','事情','大事','发生','有哪些')):
                b['_retrieval_question']=year+'年'+q
                tf=b.get('time_filter') or {}
                if not (tf.get('start') or tf.get('end')):
                    b['time_filter']={'field':'event','start':year,'end':year,'match':'overlap','inferred':True}
            else:b['_retrieval_question']=anchor[:280]+'；追问：'+q
        b['_dialogue_context']='\n'.join('问：'+x['question'][:180]+'\n答：'+str(json.loads(x['result']).get('final_answer',''))[:280] for x in reversed(rows[:3]))[-1000:]
        b['_dialogue_questions']='；'.join(x['question'][:180] for x in reversed(rows[:3]))[-400:]
def record_history(rid,b,result):
    result['conversation_id']=b.get('conversation_id')
    result['scope']={k:b.get(k) for k in ('kb_ids','doc_ids','time_filter','answer_mode','strategy','document_task')}
    with e.connect() as db:
        db.execute("INSERT INTO history VALUES(?,?,?,datetime('now'))",(rid,b['question'],json.dumps(result,ensure_ascii=False)))
        cid=b.get('conversation_id')
        if cid and db.execute('SELECT 1 FROM conversations WHERE id=?',(cid,)).fetchone():
            db.execute('INSERT INTO conversation_turns(conversation_id,history_id) VALUES(?,?)',(cid,rid))
            db.execute("UPDATE conversations SET updated=datetime('now') WHERE id=?",(cid,))
@app.get('/api/history')
def history():
    with e.connect() as c:return [dict(x) for x in c.execute('SELECT id,question,created FROM history ORDER BY created DESC LIMIT 50')]
@app.get('/api/history/{id}')
def history_one(id:str):
    with e.connect() as c:r=c.execute('SELECT result FROM history WHERE id=?',(id,)).fetchone()
    if not r:raise HTTPException(404,'记录不存在')
    return json.loads(r['result'])
@app.delete('/api/history/{id}')
def history_delete(id:str):
    with e.connect() as c:c.execute('DELETE FROM history WHERE id=?',(id,))
    return {'ok':True}
@app.get('/api/backup')
async def backup():
    import sqlite3, zipfile, tempfile
    from starlette.background import BackgroundTask
    temp=Path(tempfile.mkdtemp(prefix='star-backup-'));path=temp/'backup.zip';db=temp/'snapshot.sqlite3'
    def build():
        with e.connect() as c,sqlite3.connect(db,factory=e.ClosingConnection) as dest:c.backup(dest)
        with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as z:
            z.write(db,'knowledge.sqlite3')
            for p in (e.DATA/'originals').glob('*'):
                if p.is_file():z.write(p,'originals/'+p.name)
        db.unlink()
    try:
        async with heavy_lock:await asyncio.to_thread(build)
    except Exception:
        shutil.rmtree(temp,ignore_errors=True);raise HTTPException(500,'备份失败，请检查磁盘空间与资料文件')
    return FileResponse(path,filename='StarInquiry-backup.zip',background=BackgroundTask(shutil.rmtree,temp,ignore_errors=True))

def runtime_profile():
    try:
        p=json.loads((ROOT/'data'/'install-profile.json').read_text(encoding='utf-8'))
        return p if isinstance(p,dict) and p.get('verified') else {}
    except (OSError,ValueError):return {}

@app.post('/api/models/switch')
async def switch(req:Request):
    global proc,model_name
    b=await req.json();name=b.get('model','');threads=max(1,min(int(b.get('threads',4)),psutil.cpu_count() or 4))
    if name not in model_files():raise HTTPException(400,'请选择 models 文件夹内的 GGUF 模型')
    if heavy_lock.locked():raise HTTPException(409,'当前有任务运行，请稍后切换')
    exe=None; profile=runtime_profile();backend=profile.get('actual_backend','cpu');layers=int(profile.get('layers',0)) if backend in ('cuda','vulkan') else 0
    if profile:
        candidate=(ROOT/profile.get('runtime_exe','')).resolve()
        if not candidate.is_file() or not candidate.is_relative_to((ROOT/'runtime').resolve()):raise HTTPException(400,'已选择的运行时缺失，请运行 setup.bat 修复')
        exe=candidate
    try:
        manifest=json.loads((ROOT/'models'/'manifest.json').read_text(encoding='utf-8'));candidate=(ROOT/manifest.get('runtime_exe','')).resolve()
        if not exe and candidate.is_file() and candidate.is_relative_to((ROOT/'runtime').resolve()):exe=candidate
    except (OSError,ValueError):pass
    if not exe:exe=next(iter((ROOT/'runtime').rglob('llama-server.exe' if os.name=='nt' else 'llama-server')),None)
    if not exe:raise HTTPException(400,'runtime 中未找到 llama-server；先运行安装入口')
    async with heavy_lock:
        if proc and proc.poll() is None:
            proc.terminate()
            try:await asyncio.to_thread(proc.wait,10)
            except subprocess.TimeoutExpired:proc.kill();await asyncio.to_thread(proc.wait)
        elif await llm_health():raise HTTPException(409,'8081 端口已有外部模型服务，请先关闭')
        if psutil.virtual_memory().available < (ROOT/'models'/name).stat().st_size+2*2**30:raise HTTPException(400,'可用内存不足，关闭其他程序或选择较小模型')
        log=open(e.DATA/'llama.log','ab')
        try:proc=subprocess.Popen([str(exe),'-m',str(ROOT/'models'/name),'--host','127.0.0.1','--port','8081','-ngl',str(layers),'-c','4096','-np','1','-t',str(threads),'-tb',str(threads),'-b','256','-ub','128','--jinja'],cwd=exe.parent,stdout=log,stderr=log);model_name=name
        finally:log.close()
    return {'loading':True,'model':name,'backend':backend,'gpu_layers':layers}
@app.post('/api/chat/{rid}/cancel')
async def cancel(rid:str):
    if rid in cancellations:cancellations[rid].set();return {'requested':True}
    return {'requested':False}
@app.get('/api/chat/{rid}/trace')
def trace(rid:str):
    if rid not in traces:raise HTTPException(404,'记录不存在')
    return traces[rid]
@app.post('/api/chat')
async def chat(req:Request):
    try:
        b=check(await req.json());await asyncio.to_thread(conversation_context,b)
    except ValueError as ex:raise HTTPException(400,str(ex))
    rid=uuid.uuid4().hex;flag=asyncio.Event();cancellations[rid]=flag
    async def stream():
        seq=0;start=time.perf_counter();answer='';pack=None
        def ev(name,data):
            nonlocal seq
            seq+=1;return 'data: '+json.dumps(dict(data,event=name,request_id=rid,seq=seq),ensure_ascii=False)+'\n\n'
        yield ev('accepted',{'message':'等待本地任务队列'})
        try:
            async with heavy_lock:
                if flag.is_set():yield ev('cancelled',{});return
                yield ev('retrieval',{'message':'检索并组织证据'})
                # Explicit document, knowledge-base or time limits always enforce strict evidence mode.
                tf=b.get('time_filter') or {}
                constrained=bool(b.get('doc_ids') or b.get('kb_ids') or ((tf.get('start') or tf.get('end')) and not tf.get('inferred')))
                answer_mode='strict' if constrained else b.get('answer_mode','strict')
                if answer_mode=='general':
                    # Explicit general mode should not spend CPU on retrieval.
                    with e.connect() as db:version=db.execute("SELECT value FROM meta WHERE key='version'").fetchone()[0]
                    pack=dict(version=version,route='GENERAL',evidence=[],requirements=[],missing=[],coverage=0,estimated_chars=0,rounds=[],reranker=False,semantic_used=False,retrieval_ms=0,candidate_count=0,scope_count=0,time_filter={},doc_ids=[],strategy=b.get('strategy','ea'))
                else:
                    pack=await asyncio.to_thread(e.plan,b)
                    if answer_mode=='enhanced' and pack['route']=='NO_EVIDENCE' and not pack.get('annual_overview'):
                        pack=dict(pack,route='GENERAL',evidence=[],requirements=[],missing=[],coverage=0,estimated_chars=0)
                pack['answer_mode']=answer_mode
                use_m2=b.get('strategy','ea') not in ('baseline','no_m2');fs,cs=e.facts(pack) if use_m2 else ([],[]);pack['facts']=fs;pack['calculations']=cs
                yield ev('evidence_update',{'pack':pack});yield ev('route',{'route':pack['route']})
                if flag.is_set() or await req.is_disconnected():yield ev('cancelled',{});return
                model_used=None;ttft=None;usage=None;finish_reason=None;stream_done=True
                if pack['route']=='NO_EVIDENCE':
                    if pack.get('annual_overview'):
                        year=e.event_year(b['question']); coverage=k.coverage(); total=coverage['event_years'].get(year,0)
                        answer=f'现有资料不足以回答 {year} 年的事件。'
                        if not coverage['formal_documents']:answer='正式资料库为空，请先导入资料。'
                        elif constrained:answer=f'所选资料中未找到 {year} 年的相关事件。'
                    elif not pack['scope_count']:answer='所选范围内没有资料。'
                    else:answer='现有资料不足以可靠回答这个问题。'
                    validation={'citation_structure':'not_applicable','fact_checks':'not_applicable','semantic_support':'not_automatically_verified','issues':[]}
                else:
                    if not await llm_health():
                        if pack['evidence']:
                            answer='\n\n'.join(f"- {d['title'].removeprefix('[来源摘要] ').removesuffix('.txt')}：{d['text'].removeprefix('资料类型：独立事实摘要（非网页原文）。').strip()} [{d['eid']}]" for d in pack['evidence'])
                            validation=e.validate(answer,pack,[],[],False)
                            result={'final_answer':answer,'answer_notices':style.notices(pack,validation,excerpt=True),'pack':pack,'validation':validation,'model':None,'ttft_ms':None,'total_ms':round((time.perf_counter()-start)*1000),'usage':None,'question':b['question'],'request_id':rid}
                            record_history(rid,b,result)
                            yield ev('done',result);return
                        yield ev('error',{'message':'本地生成模型未就绪。请在设置中加载模型；已检索的资料仍可查看。','pack':pack});return
                    if psutil.virtual_memory().available<768*2**20:yield ev('error',{'message':'可用内存不足，请关闭其他程序或切换较小模型'});return
                    system=style.system_prompt(pack)
                    user=style.user_prompt(b,pack,fs,cs)
                    # Fit the actual tokenizer budget, keeping evidence IDs and displayed facts in sync.
                    async with httpx.AsyncClient(timeout=httpx.Timeout(120,connect=5),trust_env=False) as c:
                        max_tokens=256 if pack['route']=='FAST' else 512
                        try:
                            while True:
                                tok=await c.post(BASE+'/tokenize',json={'content':system+'\n'+user,'add_special':True});tok.raise_for_status();nt=len(tok.json()['tokens'])
                                if nt+max_tokens+128<=4096:break
                                if len(pack['evidence'])<=1:
                                    yield ev('error',{'message':'问题与最低证据预算仍超过 4096 token，请缩短问题或选择更小范围'});return
                                pack=e.trim_evidence(pack);fs,cs=e.facts(pack) if use_m2 else ([],[]);pack['facts']=fs;pack['calculations']=cs
                                system=style.system_prompt(pack);user=style.user_prompt(b,pack,fs,cs)
                            if pack.get('prompt_omitted'):
                                yield ev('evidence_update',{'pack':pack});yield ev('route',{'route':pack['route']})
                        except (httpx.HTTPError,KeyError,TypeError,ValueError):
                            nt=None
                            if pack.get('prompt_omitted'):yield ev('evidence_update',{'pack':pack})
                        mr=await c.get(BASE+'/v1/models');mr.raise_for_status();model_used=mr.json()['data'][0]['id']
                        body={'model':model_used,'messages':[{'role':'system','content':system},{'role':'user','content':user}],'temperature':.2,'top_p':.9,'max_tokens':max_tokens,'stream':True,'stream_options':{'include_usage':True},'chat_template_kwargs':{'enable_thinking':False}}
                        stream_done=False
                        async with c.stream('POST',BASE+'/v1/chat/completions',json=body) as r:
                            r.raise_for_status();it=r.aiter_lines().__aiter__()
                            while True:
                                line_task=asyncio.create_task(it.__anext__());cancel_task=asyncio.create_task(flag.wait());done,pending=await asyncio.wait([line_task,cancel_task],return_when=asyncio.FIRST_COMPLETED)
                                for p in pending:p.cancel()
                                await asyncio.gather(*pending,return_exceptions=True)
                                if cancel_task in done or await req.is_disconnected():yield ev('cancelled',{});return
                                try:line=line_task.result()
                                except StopAsyncIteration:break
                                if not line.startswith('data: '):continue
                                if line[6:]=='[DONE]':stream_done=True;break
                                j=json.loads(line[6:]);usage=j.get('usage') or usage;choices=j.get('choices') or []
                                finish_reason=(choices[0].get('finish_reason') or finish_reason) if choices else finish_reason
                                delta=choices[0].get('delta',{}).get('content') if choices else None
                                if delta:
                                    if ttft is None:ttft=round((time.perf_counter()-start)*1000)
                                    answer+=delta;yield ev('delta',{'text':delta})
                    if not answer.strip():yield ev('error',{'message':'模型未返回可用文本'});return
                    validation=e.validate(answer,pack,fs,cs,use_m2) if pack['route']!='GENERAL' else {'citation_structure':'not_applicable','fact_checks':'not_applicable','semantic_support':'model_knowledge_unverified','issues':[]}
                    if not stream_done and not finish_reason:
                        validation['issues'].append('模型流式连接未返回结束标记，内容可能不完整')
                    if finish_reason=='length':
                        validation['issues'].append('模型已达到输出长度上限，回答可能不完整')
                yield ev('validation',{'validation':validation})
                result={'final_answer':answer,'answer_notices':style.notices(pack,validation,model=model_used,finish_reason=finish_reason,stream_done=stream_done),'pack':pack,'validation':validation,'model':model_used,'ttft_ms':ttft,'total_ms':round((time.perf_counter()-start)*1000),'usage':usage,'question':b['question'],'request_id':rid}
                traces[rid]=result
                if len(traces)>100:traces.pop(next(iter(traces)))
                record_history(rid,b,result)
                yield ev('done',result)
        except Exception as ex:yield ev('error',{'message':str(ex)[:300]})
        finally:cancellations.pop(rid,None)
    return StreamingResponse(stream(),media_type='text/event-stream',headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no'})

@app.post('/api/workspace/overview')
async def workspace_overview(req:Request):
    try:
        b=await req.json();ids=b.get('doc_ids');focus=str(b.get('focus',''))[:300]
        if not isinstance(ids,list) or any(not isinstance(x,str) for x in ids):raise ValueError('资料范围无效')
        async with heavy_lock:return await asyncio.to_thread(w.overview,ids,focus)
    except KeyError:raise HTTPException(404,'资料不存在')
    except (ValueError,TypeError,AttributeError):raise HTTPException(400,'请选择一至两份不同资料')

@app.get('/api/workspace/practice/{id}')
async def workspace_practice(id:str):
    try:
        async with heavy_lock:return await asyncio.to_thread(w.practice,id)
    except KeyError:raise HTTPException(404,'资料不存在')

@app.post('/api/workspace/review')
async def workspace_review(req:Request):
    try:
        b=await req.json()
        if any(not isinstance(b.get(x),str) for x in ('doc','card','status')):raise ValueError('复习记录格式错误')
        async with heavy_lock:return await asyncio.to_thread(w.review,b['doc'],b['card'],b['status'],b.get('answer'))
    except KeyError:raise HTTPException(404,'学习卡片不存在或资料已删除')
    except (ValueError,AttributeError) as ex:raise HTTPException(400,str(ex))

@app.get('/api/system/diagnostics')
async def system_diagnostics():
    async with heavy_lock:r=await asyncio.to_thread(w.diagnostics)
    r['model_ready']=await llm_health();r['embedding_files']=e.SEM.available('embedding');r['reranker_files']=e.SEM.available('reranker')
    return r

app.mount('/', StaticFiles(directory=ROOT/'static',html=True),name='web')
