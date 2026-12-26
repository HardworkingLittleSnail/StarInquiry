"""Local retrieval, conservative evidence planning and fact checks; no synthetic LLM output."""
import calendar, heapq
import re, math, hashlib, sqlite3, json, os, time, threading, collections, datetime, io, uuid
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
DATA=Path(os.getenv('STAR_DATA', str(ROOT/'data'))); DATA.mkdir(parents=True,exist_ok=True)
DB=DATA/'knowledge.sqlite3'
LOCK=threading.RLock()
WORDS={'课程学时':['学时','课时','总学时'],'实践学时':['实践学时','实践课程','实践教学'],'总学时':['总学时','课程学时','总课时'],'考核方式':['考核','考试','成绩评价'],'教学目标':['教学目标','课程目标','培养目标'],'教学方式':['教学方式','教学形式','授课方式'],'实践占比':['实践占比','实践比例','实践课程占比'],'定义':['定义','是指','概念'],'主要内容':['主要内容','包括','内容'],'意义':['意义','作用','价值'],'日期':['日期','时间','发布'],'课程安排':['课程安排','教学安排','课程设置']}

def tokens(s):
    out=[]
    for v in re.findall(r'[\u3400-\u9fff]+|[a-zA-Z0-9]+',s.lower()):
        if '\u3400'<=v[0]<='\u9fff': out.extend(v); out.extend(v[i:i+2] for i in range(len(v)-1))
        else:out.append(v)
    return out

class ClosingConnection(sqlite3.Connection):
    def __exit__(self, typ, value, tb):
        try:return super().__exit__(typ,value,tb)
        finally:self.close()

def connect():
    c=sqlite3.connect(DB,timeout=20,factory=ClosingConnection); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); return c

def init():
    with connect() as c:
        c.executescript('''PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS kbs(id TEXT PRIMARY KEY,name TEXT UNIQUE NOT NULL);
        CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY,kb TEXT REFERENCES kbs(id),title TEXT,sha TEXT,source TEXT,license TEXT,synthetic INTEGER,start TEXT,end TEXT,event_start TEXT,event_end TEXT,valid_start TEXT,valid_end TEXT,path TEXT,created TEXT,UNIQUE(kb,sha));
        CREATE TABLE IF NOT EXISTS chunks(id TEXT PRIMARY KEY,doc TEXT REFERENCES docs(id) ON DELETE CASCADE,ordinal INTEGER,section TEXT,page INTEGER,text TEXT,vec BLOB);
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value INTEGER);
        INSERT OR IGNORE INTO meta VALUES('version',0);
        CREATE TABLE IF NOT EXISTS study_reviews(card TEXT PRIMARY KEY,doc TEXT REFERENCES docs(id) ON DELETE CASCADE,status TEXT NOT NULL,attempts INTEGER NOT NULL,updated TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_study_doc ON study_reviews(doc);
        CREATE TABLE IF NOT EXISTS history(id TEXT PRIMARY KEY, question TEXT, result TEXT, created TEXT);
        CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY,title TEXT NOT NULL,created TEXT DEFAULT CURRENT_TIMESTAMP,updated TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS conversation_turns(seq INTEGER PRIMARY KEY AUTOINCREMENT,conversation_id TEXT REFERENCES conversations(id) ON DELETE CASCADE,history_id TEXT UNIQUE REFERENCES history(id) ON DELETE CASCADE);
        CREATE INDEX IF NOT EXISTS idx_conversation_turns ON conversation_turns(conversation_id,seq);
        INSERT OR IGNORE INTO kbs VALUES('demo','合成教学示例');
        INSERT OR IGNORE INTO kbs VALUES('main','我的国防教育资料');
        ''')
        c.executescript('CREATE INDEX IF NOT EXISTS idx_docs_pub ON docs(start,end); CREATE INDEX IF NOT EXISTS idx_docs_event ON docs(event_start,event_end); CREATE INDEX IF NOT EXISTS idx_docs_kb ON docs(kb); CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc);')
        try:
            c.execute('CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(content)')
            c.execute('CREATE TRIGGER IF NOT EXISTS chunk_fts_delete AFTER DELETE ON chunks BEGIN DELETE FROM chunk_fts WHERE rowid=old.rowid; END')
            # Incremental backfill for old databases; no model required.
            cursor=c.execute('SELECT c.rowid,d.title,c.section,c.text FROM chunks c JOIN docs d ON c.doc=d.id WHERE c.rowid NOT IN (SELECT rowid FROM chunk_fts)')
            while True:
                batch=cursor.fetchmany(256)
                if not batch:break
                c.executemany('INSERT INTO chunk_fts(rowid,content) VALUES(?,?)',[(r[0],' '.join(tokens(r[1]+' '+r[2]+' '+r[3]))) for r in batch])
        except sqlite3.OperationalError:
            # A Python build without FTS5 retains bounded fallback retrieval.
            pass

def date_range(s):
    if not s:return ('','')
    s=s.strip()
    if re.fullmatch(r'\d{4}',s):
        if not 1<=int(s)<=9999:raise ValueError('年份无效')
        return (s+'-01-01',s+'-12-31')
    if re.fullmatch(r'\d{4}-\d{2}',s):
        y,m=map(int,s.split('-'));
        if not 1<=y<=9999:raise ValueError('年份无效')
        return (s+'-01',s+f'-{calendar.monthrange(y,m)[1]:02d}')
    d=datetime.date.fromisoformat(s).isoformat();return (d,d)

def parse_file(name,raw):
    ext=Path(name).suffix.lower(); parts=[]
    if ext=='.pdf':
        from pypdf import PdfReader
        r=PdfReader(io.BytesIO(raw))
        if r.is_encrypted:raise ValueError('不支持加密 PDF')
        parts=[(f'第 {i+1} 页',i+1,p.extract_text() or '') for i,p in enumerate(r.pages)]
    elif ext=='.docx':
        from docx import Document
        import zipfile
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if sum(x.file_size for x in z.infolist())>120*1024*1024:raise ValueError('DOCX 解压体积超限')
        d=Document(io.BytesIO(raw));section='正文'; buf=[]
        for p in d.paragraphs:
            if p.style.name.startswith('Heading'):
                if buf:parts.append((section,None,'\n'.join(buf)));buf=[]
                section=p.text
            elif p.text.strip():buf.append(p.text)
        if buf:parts.append((section,None,'\n'.join(buf)))
        for i,t in enumerate(d.tables):parts.append((f'表格 {i+1}',None,'\n'.join(' | '.join(cell.text for cell in row.cells) for row in t.rows)))
    elif ext in ('.txt','.md'):
        try:s=raw.decode('utf-8-sig')
        except UnicodeDecodeError:s=raw.decode('gb18030')
        section='正文';buf=[]
        for line in s.splitlines():
            if line.startswith('#'):
                if buf:parts.append((section,None,'\n'.join(buf)));buf=[]
                section=line.strip('# ')
            else:buf.append(line)
        if buf:parts.append((section,None,'\n'.join(buf)))
    else:raise ValueError('支持 PDF、DOCX、TXT、MD')
    result=[]
    for sec,page,s in parts:
        s=s.strip()
        if not s:continue
        start=0
        while start<len(s):
            end=min(len(s),start+580)
            if end<len(s):
                split=max(s.rfind(p,start+300,end) for p in ('。','\n','；','！','？'))
                if split>start:end=split+1
            text=s[start:end].strip()
            if text:result.append((sec,page,text))
            if end==len(s):break
            start=max(start+1,end-65)
    if not result:raise ValueError('未提取到文字；扫描 PDF 需要先做 OCR')
    if len(result)>5000:raise ValueError('单文件片段数量超限，请拆分')
    return result

class Semantic:
    def __init__(self):self.sessions={};self.error='';self.lock=threading.RLock()
    def available(self,name):return (ROOT/'models'/name/'model.onnx').is_file() and (ROOT/'models'/name/'tokenizer.json').is_file()
    def get(self,name):
        with self.lock:
            if name not in self.sessions:
                import onnxruntime as ort
                from tokenizers import Tokenizer
                p=ROOT/'models'/name; so=ort.SessionOptions();so.intra_op_num_threads=2;so.inter_op_num_threads=1
                sess=ort.InferenceSession(str(p/'model.onnx'),sess_options=so,providers=['CPUExecutionProvider'])
                tok=Tokenizer.from_file(str(p/'tokenizer.json'));tok.enable_truncation(max_length=512); pad_token='[PAD]' if tok.token_to_id('[PAD]') is not None else '<pad>';tok.enable_padding(pad_id=tok.token_to_id(pad_token) or 0,pad_token=pad_token)
                self.sessions[name]=(sess,tok)
            return self.sessions[name]
    def run(self,name,items):
        with self.lock:
            sess,tok=self.get(name);enc=tok.encode_batch(items)
            arrays={'input_ids':np.array([x.ids for x in enc],dtype=np.int64),'attention_mask':np.array([x.attention_mask for x in enc],dtype=np.int64),'token_type_ids':np.array([x.type_ids for x in enc],dtype=np.int64)}
            out=sess.run(None,{i.name:arrays[i.name] for i in sess.get_inputs()})[0]
            if name=='embedding':
                out=out[:,0,:] if out.ndim==3 else out
                out=out/np.maximum(np.linalg.norm(out,axis=1,keepdims=True),1e-9)
            return out
    def embed(self,items,query=False):
        if not self.available('embedding'):return None
        try:
            if query:items=['为这个句子生成表示以用于检索相关文章：'+i for i in items]
            return self.run('embedding',items).astype(np.float32)
        except Exception as e:self.error=str(e);return None
    def rerank(self,q,docs):
        if not self.available('reranker'):return None
        try:return np.concatenate([self.run('reranker',[(q,x['text']) for x in docs[i:i+2]]).reshape(-1) for i in range(0,len(docs),2)])
        except Exception as e:self.error=str(e);return None
SEM=Semantic()

def add_doc(name,raw,kb='main',source='',license='',synthetic=False,date='',event='',valid_from='',valid_to=''):
    if len(raw)>50*1024*1024:raise ValueError('文件超过 50 MB')
    if not synthetic and (not source.strip() or not license.strip()):raise ValueError('真实资料必须确认来源及公开使用许可')
    start,end=date_range(date); es,ee=date_range(event);vs,_=date_range(valid_from);_,ve=date_range(valid_to)
    if vs and ve and vs>ve:raise ValueError('生效时间区间无效')
    sha=hashlib.sha256(raw).hexdigest(); doc=uuid.uuid4().hex; name=Path(name.replace('\\','/')).name
    with LOCK,connect() as c:
        old=c.execute('SELECT id FROM docs WHERE kb=? AND sha=?',(kb,sha)).fetchone()
        if old:return {'id':old['id'],'title':name,'duplicate':True}
        if not c.execute('SELECT 1 FROM kbs WHERE id=?',(kb,)).fetchone():raise ValueError('知识库不存在')
        parts=parse_file(name,raw); vecs=[]
        for i in range(0,len(parts),8):
            batch=SEM.embed([name+' '+x[0]+' '+x[2] for x in parts[i:i+8]])
            vecs.extend([v.tobytes() for v in batch] if batch is not None else [None]*len(parts[i:i+8]))
        path=DATA/'originals'/f'{doc}{Path(name).suffix.lower()}';path.parent.mkdir(exist_ok=True);path.write_bytes(raw)
        try:
            c.execute('INSERT INTO docs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(doc,kb,name,sha,source or '团队合成',license or '合成教学演示',int(synthetic),start,end,es,ee,vs,ve,str(path.name),datetime.datetime.now().isoformat(timespec='seconds')))
            c.executemany('INSERT INTO chunks VALUES(?,?,?,?,?,?,?)',[(uuid.uuid4().hex,doc,i,*part,vecs[i]) for i,part in enumerate(parts)])
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='chunk_fts'").fetchone():
                c.executemany('INSERT INTO chunk_fts(rowid,content) VALUES(?,?)',[(r['rowid'],' '.join(tokens(name+' '+r['section']+' '+r['text']))) for r in c.execute('SELECT rowid,section,text FROM chunks WHERE doc=?',(doc,))])
            c.execute("UPDATE meta SET value=value+1 WHERE key='version'")
        except Exception:path.unlink(missing_ok=True);raise
    return {'id':doc,'title':name,'chunks':len(parts),'duplicate':False}

def seed():
    with connect() as c:
        if c.execute("SELECT value FROM meta WHERE key='seeded'").fetchone():return
    examples=[('2022年合成课程方案.md','2022','# 教学目标\n通过课程理解国防教育基本概念，培养依法学习意识。\n# 学时安排\n本课程总学时为24学时，实践学时为8学时。\n# 考核方式\n采用期末考试。'),('2025年合成课程方案.md','2025','# 教学目标\n本课程教学目标为理解国防教育基本概念、培养依法学习意识和资料辨析能力。\n# 学时安排\n本课程总学时为32学时，实践学时为12学时。\n# 考核方式\n本课程考核方式为过程考核与期末考试相结合。\n# 教学方式\n采用课堂学习与专题讨论相结合的教学方式。'),('2025年合成资料学习指南.md','2025','# 资料学习\n学习公开教育资料时，应核对作者、来源、发布日期、适用范围，并区分事实、观点与合成示例。\n# 引用规范\n引用资料应记录标题、原文位置、发布日期。对于没有资料支持的结论，应说明证据不足。'),('2024年合成历史学习指南.md','2024','# 历史学习方法\n历史课程应区分事件发生时间和资料发布时间，结合多份公开资料比较不同叙述的依据。')]
    for n,d,t in examples:add_doc(n,(''+t).encode(),kb='demo',synthetic=True,date=d)
    with connect() as c:c.execute("INSERT OR IGNORE INTO meta VALUES('seeded',1)")

def scope_rows(req,shortlist=False):
    q='SELECT c.*,d.title,d.kb,d.source,d.license,d.synthetic,d.start,d.end,d.event_start,d.event_end,d.valid_start,d.valid_end FROM chunks c JOIN docs d ON c.doc=d.id WHERE 1=1';args=[]
    if req.get('formal_only') and not req.get('kb_ids') and not req.get('doc_ids'):q+=' AND d.synthetic=0'
    for field,col in [('kb_ids','d.kb'),('doc_ids','d.id')]:
        vals=req.get(field) or []
        if vals:q+=' AND '+col+' IN ('+','.join('?' for _ in vals)+')';args+=vals
    tf=req.get('time_filter') or {}; field=tf.get('field','publication'); a=tf.get('start') or '';b=tf.get('end') or ''
    if a:a=date_range(a)[0]
    if b:b=date_range(b)[1]
    if a and b and a>b:raise ValueError('起始日期不得晚于结束日期')
    cols={'publication':('d.start','d.end'),'event':('d.event_start','d.event_end'),'validity':('d.valid_start','d.valid_end')}
    if field not in cols:raise ValueError('未知时间字段')
    lo,hi=cols[field]
    if a or b:
        q+=f" AND {lo}!='' AND {hi}!=''"
        if field=='validity' or tf.get('match')=='overlap':
            if a:q+=f' AND {hi}>=?';args.append(a)
            if b:q+=f' AND {lo}<=?';args.append(b)
        else:
            if a:q+=f' AND {lo}>=?';args.append(a)
            if b:q+=f' AND {hi}<=?';args.append(b)
    with connect() as c:
        c.execute('BEGIN');v=c.execute("SELECT value FROM meta WHERE key='version'").fetchone()[0]
        dense_extra=[]
        if shortlist and not req.get('document_task'):
            count=c.execute('SELECT count(*) FROM ('+q.replace('SELECT c.*,d.title,d.kb,d.source,d.license,d.synthetic,d.start,d.end,d.event_start,d.event_end,d.valid_start,d.valid_end','SELECT c.id',1)+')',args).fetchone()[0]
            if count>2000:
                # Dense recall must not be restricted to the lexical shortlist. Stream stored vectors
                # within the exact SQL scope and merge a bounded top-k, without loading the entire corpus.
                if req.get('retrieval','hybrid')!='keyword' and not broad_event_question(req.get('question',''),event_year(req.get('question',''))):
                    query_vec=SEM.embed([req.get('question','')],query=True)
                    if query_vec is not None:
                        vector_query=q.replace('SELECT c.*,d.title,d.kb,d.source,d.license,d.synthetic,d.start,d.end,d.event_start,d.event_end,d.valid_start,d.valid_end','SELECT c.id,c.vec',1)+' AND c.vec IS NOT NULL'
                        cur=c.execute(vector_query,args);heap=[]
                        while True:
                            batch=cur.fetchmany(256)
                            if not batch:break
                            for r in batch:
                                if len(r['vec'])!=query_vec.shape[1]*4:continue
                                vec=np.frombuffer(r['vec'],dtype=np.float32);score=float(vec@query_vec[0]);item=(score,r['id'])
                                if not math.isfinite(score):continue
                                if len(heap)<40:heapq.heappush(heap,item)
                                elif item>heap[0]:heapq.heapreplace(heap,item)
                        dense_ids=[x[1] for x in heap]
                        if dense_ids:
                            dense_extra=[dict(r) for r in c.execute(q+' AND c.id IN ('+','.join('?' for _ in dense_ids)+')',args+dense_ids)]
                terms=list(dict.fromkeys(t for t in tokens(req.get('question','')) if len(t)>=2 and t not in ('什么','如何','哪些','发生','事情','事件','介绍','请问','根据','资料','哪些','什么','年份','国防','教育')))[:24]
                # Date-only event overview uses bounded chronologically diverse scope instead of word matches.
                if broad_event_question(req.get('question',''),event_year(req.get('question',''))) and (req.get('time_filter') or {}).get('field')=='event':
                    q+=' ORDER BY d.event_start,d.id,c.ordinal LIMIT 1200'
                elif terms and c.execute("SELECT 1 FROM sqlite_master WHERE name='chunk_fts'").fetchone():
                    # Join the date-filtered scope to the FTS shortlist. Large-scope semantic recall is limited to this shortlist.
                    q=q.replace('FROM chunks c JOIN docs d','FROM chunks c JOIN chunk_fts ON chunk_fts.rowid=c.rowid JOIN docs d',1)
                    q+=' AND chunk_fts MATCH ? ORDER BY bm25(chunk_fts) LIMIT 1200';args.append(' OR '.join('"'+t.replace('"','""')+'"' for t in terms))
                else:q+=' ORDER BY d.start DESC,d.id,c.ordinal LIMIT 1200'
        rows=[dict(x) for x in c.execute(q,args)]
        seen={r['id'] for r in rows};rows.extend(r for r in dense_extra if r['id'] not in seen)
    return v,rows

def rank(q,rows,mode='hybrid',limit=20):
    if not rows:return []
    qt=collections.Counter(tokens(q)); docs=[collections.Counter(tokens(d['title']+' '+d['section']+' '+d['text'])) for d in rows]; lengths=[sum(d.values()) for d in docs]; avg=sum(lengths)/len(docs) or 1
    df={t:sum(t in d for d in docs) for t in qt}; bm=[]
    for d,l in zip(docs,lengths):
        bm.append(sum(math.log(1+(len(docs)-df[t]+.5)/(df[t]+.5))*d[t]*2.2/(d[t]+1.2*(.25+.75*l/avg))*min(n,2) for t,n in qt.items() if d[t]))
    lexical=sorted([i for i,v in enumerate(bm) if v>0],key=lambda i:bm[i],reverse=True)[:limit];dense=[];ds={}
    if mode!='keyword':
        e=SEM.embed([q],query=True)
        if e is not None:
            for i,row in enumerate(rows):
                if row['vec']:
                    if len(row['vec'])!=e.shape[1]*4:continue
                    v=np.frombuffer(row['vec'],dtype=np.float32)
                    if len(v)==e.shape[1]:
                        score=float(v@e[0])
                        if math.isfinite(score):ds[i]=score
            dense=sorted(ds,key=ds.get,reverse=True)[:limit]
    scores=collections.defaultdict(float)
    for seq in ([lexical] if mode=='keyword' or not dense else [dense] if mode=='semantic' else [lexical,dense]):
        for i,j in enumerate(seq,1):scores[j]+=1/(60+i)
    return [dict(rows[i],vec=None,score=round(scores[i],6),lexical=round(bm[i],4),semantic=round(ds[i],4) if i in ds else None) for i in sorted(scores,key=scores.get,reverse=True)[:limit]]

def display_date_span(lo,hi):
    if not lo:return '日期未知'
    if lo==hi:return lo
    if lo.endswith('-01-01') and hi==lo[:4]+'-12-31':return lo[:4]+'年（具体日期未确认）'
    if lo[:7]==hi[:7] and lo.endswith('-01'):return lo[:7]+'（具体日期未确认）'
    return lo+' 至 '+hi

def event_year(q):
    # Identify event intent independently of the literal noun “事情”.
    years=re.findall(r'(?<!\d)((?:19|20)\d{2})(?!\d)',q)
    if '去年' in q and not years:years=[str(datetime.date.today().year-1)]
    if '今年' in q and not years:years=[str(datetime.date.today().year)]
    if len(set(years))==1 and any(x in q for x in ('发生','事件','事情','活动','纪念','大事','有哪些事','有什么事','重要的事','回顾','大事记','发生过','值得关注','值得一提','回顾','纪事','重要进展','值得记住','盘点','总结','梳理','纪事')):
        return years[0]
    return None

def broad_event_question(q,y):
    if not y:return False
    q=re.sub(r'\s+','',q).strip('？?。！!，,')
    q=re.sub(r'^(?:请问|请你|帮我|能否|请|麻烦|可以)+','',q)
    year=r'(?:'+y+r'年?|去年|今年)'
    prefix=r'(?:介绍|总结|列举|梳理|回顾|说说|讲讲)?(?:一下)?'
    suffix=r'(?:吗|呢|呀|啊|吧|一下)?'
    what=r'(?:什么|哪些|哪几件|哪几项)'
    noun=r'(?:重要(?:的)?|重大(?:的)?|值得关注的)?(?:事情|事件|大事|事|活动)?'
    patterns=[prefix+year+r'(?:都|主要|到底|究竟)?(?:发生(?:了|过)?|有(?:过|了)?)'+what+noun+suffix,
              prefix+year+r'(?:的)?(?:重要(?:的)?|重大(?:的)?)?(?:事件|大事记|大事|事情|活动)'+suffix,
              r'(?:回顾|总结|梳理|介绍|说说|讲讲)(?:一下)?'+year+suffix]
    if any(re.fullmatch(p,q) for p in patterns):return True
    # Strip only discourse markers. Residual topic terms prevent a generic annual overview.
    rest=re.sub(year,'',q)
    for word in sorted(('请问','请你','帮我','麻烦','能否','可以','回顾','总结','梳理','介绍','说说','讲讲','列举','盘点','值得关注','值得一提','值得记住','重要进展','大事记','发生','重要','重大','事情','事件','活动','大事','纪事','哪些','什么','哪几件','哪几项','一下','究竟','到底','主要','过去','都','的','了','过','有','事','是','吗','呢','啊','吧','呀','请','年'),key=len,reverse=True):rest=rest.replace(word,'')
    return not re.sub(r'[\s？?。！!，,、：:]','',rest)

def normalize_request(req):
    b=dict(req);tf=dict(b.get('time_filter') or {});y=event_year(b['question'])
    if y and not (tf.get('start') or tf.get('end')):
        b['time_filter']={'field':'event','start':y,'end':y,'match':'overlap','inferred':True}
    return b

def needs(q):
    labels=[]
    for k,aliases in WORDS.items():
        if any(a in q for a in aliases) and k not in labels:labels.append(k)
    if '总学时' in labels and '课程学时' in labels:labels.remove('课程学时')
    if '实践占比' in labels:
        labels.remove('实践占比');labels=[x for x in labels if x not in ['总学时','实践学时']]+['总学时','实践学时']
    labels=labels[:5] or [q]
    years=list(dict.fromkeys(re.findall(r'(?<!\d)(20\d{2})年',q)))
    if len(years)>1 and any(x in q for x in ('对比','比较','分别','和','与','差异','不同')):
        labels=[f'{y}年｜{n}' for y in years[:3] for n in labels][:8]
    return labels

STOP_TERMS=set('什么 哪些 如何 怎么 怎样 为何 为什么 多少 有没有 有哪些 请问 请你 帮我 介绍 说明 讲讲 一下 详细 简单 事情 事件 发生 主要 内容 资料 根据 问题 相关 是否 这个 那个 可以 能否 以及 其中 关于 所谓 进行 举例 列举 总结 回顾 梳理 解释 知识 常识 意义 作用 价值 时间 日期 年份'.split())
def content_terms(q):
    return {t for t in tokens(q) if len(t)>1 and not t.isdigit() and t not in STOP_TERMS}

def plausible_candidate(q,d):
    # Candidate eligibility only, not proof or calibrated confidence. Require a meaningful lexical anchor or semantic match.
    query=content_terms(q); title=set(tokens(d['title']+' '+d['section'])); text=set(tokens(d['text']))
    shared=query & (title|text); title_hits=query & title
    # A single generic bigram or isolated year is not enough.
    dense=d.get('semantic')
    return bool((len(shared)>=2 and (len(shared)/max(1,len(query))>=.12 or len(title_hits)>=2)) or (dense is not None and dense>=.46))

def support(n,d,q):
    if '年｜' in n:
        year,n=n.split('年｜',1)
        if not d.get('start') or d['start'][:4]!=year:return False
    txt=d['title']+' '+d['section']+' '+d['text']; aliases=WORDS.get(n)
    if n in ('总学时','实践学时'):return bool(re.search(n+r'\s*(?:为|是|：|:)?\s*\d+(?:\.\d+)?\s*(?:学时|课时)',txt))
    if aliases:return any(a in txt for a in aliases) and (n!='课程学时' or bool(re.search(r'\d+\s*(?:学时|课时)',txt)))
    # Conservative lexical heuristic; never represented as entailment.
    qset=content_terms(n)-{'国防','教育','课程'}
    return (bool(qset) and len(qset & set(tokens(txt)))/len(qset)>=.28) or (d.get('semantic') is not None and d['semantic']>=.58)

def plan(req):
    began=time.perf_counter();req=normalize_request(req);rq=req.get('_retrieval_question') or req['question'];v,rows=scope_rows(dict(req,question=rq),shortlist=True);q=rq; prior=req.get('prior_question',''); q=(prior+'；追问：'+q) if prior and not req.get('_retrieval_question') else q; ns=needs(q);strategy=req.get('strategy','ea');mode=req.get('retrieval','hybrid');rounds=[];used_rerank=False
    y=event_year(rq); tf=req.get('time_filter') or {}
    # Broad event questions do not require phrase overlap such as “发生了什么事情”.
    # Use dated candidate records with one source per document; do not imply exhaustive coverage.
    broad=broad_event_question(rq,y)
    topical=bool(y and any(x in rq for x in ('哪些','什么','列举','有哪些')) and any(x in rq for x in ('活动','事件','事情','大事')) and any(x in rq for x in ('国防教育','国家安全教育')))
    if broad or topical:
        rows=[d for d in rows if d.get('event_start') and d.get('event_end') and d['event_start']<=y+'-12-31' and d['event_end']>=y+'-01-01']
        chosen=[];seen=set();spent=0
        # Only annotated event dates; user scope was already applied by SQL.
        if topical:
            topic='国家安全教育' if '国家安全教育' in rq else '国防教育'
            rows=[d for d in rows if topic in d['title']+' '+d['text']]
        unique={}
        for d in sorted(rows,key=lambda d:(d['event_start'],d['title'],d['ordinal'])):unique.setdefault(d['doc'],d)
        buckets=collections.defaultdict(list)
        for d in unique.values():buckets[d['event_start'][:7]].append(d)
        # Take a representative selection across the year, then restore chronological order.
        for i in range(max((len(x) for x in buckets.values()),default=0)):
            for month in sorted(buckets):
                if i>=len(buckets[month]) or len(chosen)>=10:continue
                d=buckets[month][i];cost=len(d['text'])+len(d['title'])+40
                if spent+cost>2400:continue
                spent+=cost;chosen.append(d)
        chosen=[dict(d,vec=None,eid=f'E{i+1}',supports=[y+'年事件候选'],score=0,semantic=None) for i,d in enumerate(sorted(chosen,key=lambda d:(d['event_start'],d['title'])))]
        return {'version':v,'requirements':[{'label':y+'年事件候选（非完整年度清单）','status':'candidate_supported' if chosen else 'missing','evidence_ids':[d['eid'] for d in chosen]}],'missing':[] if chosen else [y+'年事件'],'evidence':chosen,'route':'ENHANCED' if chosen else 'NO_EVIDENCE','rounds':[],'reranker':False,'semantic_used':False,'retrieval_ms':round((time.perf_counter()-began)*1000),'candidate_count':len(rows),'scope_count':len(rows),'estimated_chars':spent,'coverage':int(bool(chosen)),'strategy':strategy,'time_filter':tf,'doc_ids':req.get('doc_ids') or [],'annual_overview':True,'event_candidates':len(unique),'event_sampled':len(chosen)}
    pool=rank(q,rows,mode,20)
    def covered(pool):return [n for n in ns if any(support(n,d,q) for d in pool)]
    initial=covered(pool); missing=[n for n in ns if n not in initial];enhanced=bool(missing or len(ns)>1 or req.get('mode')=='deep'); adaptive=strategy not in ('baseline','no_m3')
    if adaptive and enhanced and rows:
        for _ in range(2):
            if not missing or time.perf_counter()-began>8:break
            old=set(d['id'] for d in pool);before=len(covered(pool))
            for n in missing:
                if time.perf_counter()-began>8:break
                # Re-query the original SQL scope, not merely the initial truncated shortlist.
                focus=n.replace('｜',' ')
                if len(rows)>=1200:
                    _,extra=scope_rows(dict(req,question=focus),shortlist=True)
                    candidates=list({d['id']:d for d in rows+extra}.values())
                else:candidates=rows
                for d in rank(focus+' '+q,candidates,mode,12):
                    if d['id'] not in old:pool.append(d);old.add(d['id'])
            pool=pool[:40];after=covered(pool);rounds.append({'added':len(after)-before,'covered':len(after),'candidates':len(pool)})
            missing=[n for n in ns if n not in after]
            if len(after)==before:break
    if (enhanced or not adaptive) and pool and time.perf_counter()-began<8:
        top=pool[:12];rr=SEM.rerank(q,top)
        if rr is not None:
            top=[dict(d,rerank_score=float(score)) for score,d in sorted(zip(rr,top),key=lambda x:float(x[0]),reverse=True)];pool=top+pool[12:];used_rerank=True
    if req.get('document_task') and req.get('doc_ids'):
        # Summarization is based on excerpts, not an assertion of full-document coverage.
        order={d['id']:i for i,d in enumerate(pool)}; groups=[]
        for did in req['doc_ids']:
            g=[d for d in rows if d['doc']==did];g.sort(key=lambda d:(order.get(d['id'],10000),d['ordinal']))
            if g:groups.append(g[:4])
        selected=[];spent=0
        for i in range(4):
            for g in groups:
                if i>=len(g):continue
                d=g[i];cost=len(d['text'])+len(d['title'])+40
                if spent+cost>2200:continue
                selected.append(dict(d,vec=None,eid=f'E{len(selected)+1}',supports=['选定资料片段'],score=0,semantic=None));spent+=cost
        if selected:
            return {'version':v,'requirements':[{'label':'选定资料片段（非全文）','status':'candidate_supported','evidence_ids':[d['eid'] for d in selected]}],'missing':[],'evidence':selected,'route':'ENHANCED','rounds':[],'reranker':used_rerank,'semantic_used':any(d.get('semantic') is not None for d in pool),'retrieval_ms':round((time.perf_counter()-began)*1000),'candidate_count':len(pool),'scope_count':len(rows),'estimated_chars':spent,'coverage':1,'strategy':strategy,'time_filter':req.get('time_filter') or {},'doc_ids':req.get('doc_ids') or []}
    selected=[];covered_set=set();budget=2200 if enhanced or not adaptive else 1200;max_k=8 if enhanced or not adaptive else 3;spent=0
    remaining=pool[:]
    while remaining and len(selected)<max_k:
        if strategy in ('baseline','no_m1'):d=remaining.pop(0)
        else:
            def gain(x):
                new=sum(support(n,x,q) and n not in covered_set for n in ns)
                xt=set(tokens(x['text'])); overlap=0
                for y in selected:
                    if y['doc']==x['doc']:
                        yt=set(tokens(y['text'])); overlap=max(overlap,len(xt & yt)/max(1,len(xt | yt)))
                # Preserve the cross-encoder ordering as a bounded relevance contribution.
                rr_bonus=.28/(1+remaining.index(x)) if used_rerank and 'rerank_score' in x else 0
                return (3*new+x['score']*30+rr_bonus-.65*overlap)/(max(1,len(x['text'])/500))
            d=max(remaining,key=gain);remaining.remove(d)
        cost=len(d['text'])+len(d['title'])+40 # conservative character budget, tokenizer checked before generation
        if spent+cost>budget:continue
        hits=[n for n in ns if support(n,d,q)]
        if not hits and strategy not in ('baseline','no_m1'):continue
        d=dict(d,eid=f'E{len(selected)+1}',supports=hits);selected.append(d);spent+=cost;covered_set.update(hits)
        if covered_set==set(ns) and strategy not in ('baseline','no_m1'):
            if ns==[q] and len(selected)<3 and any(x['doc'] not in {y['doc'] for y in selected} and support(q,x,q) for x in remaining):
                continue
            # Keep alternative sources when their explicit facts disagree or the user requests a comparison.
            fact_pattern=r'(总学时|实践学时|理论学时)\s*(?:为|是|：|:)?\s*(\d+(?:\.\d+)?)\s*(学时|课时)'
            existing={(m[0],m[1],m[2]) for x in selected for m in re.findall(fact_pattern,x['text'])}
            for x in remaining:
                if len(selected)>=max_k:break
                alt=set(re.findall(fact_pattern,x['text']));cost=len(x['text'])+len(x['title'])+40
                relevant=[n for n in ns if support(n,x,q)]
                if relevant and existing and alt-existing and any(a[0]==b[0] and a[1]!=b[1] for a in alt for b in existing) and spent+cost<=budget and x['doc'] not in {y['doc'] for y in selected}:
                    selected.append(dict(x,eid=f'E{len(selected)+1}',supports=relevant));spent+=cost;existing|=alt
            break
    # Do not let a heuristic coverage gate discard potentially useful retrieved passages.
    # Unconfirmed candidates never increase coverage; the generator must judge their usefulness.
    candidate_ids=[]
    if strategy not in ('baseline','no_m1') and set(ns)-covered_set:
        for d in pool:
            if len(selected)>=max_k or len(candidate_ids)>=3:break
            if d['id'] in {x['id'] for x in selected} or not plausible_candidate(q,d):continue
            if any(d['doc']==x['doc'] for x in selected):continue
            cost=len(d['text'])+len(d['title'])+40
            if spent+cost>budget:continue
            eid=f'E{len(selected)+1}';selected.append(dict(d,eid=eid,supports=[],candidate_only=True));candidate_ids.append(eid);spent+=cost
    missing=[n for n in ns if n not in covered_set];route='CANDIDATE' if selected and not covered_set and candidate_ids else 'NO_EVIDENCE' if not selected or not covered_set else 'PARTIAL' if missing else 'ENHANCED' if enhanced else 'FAST' 
    return {'version':v,'requirements':[{'label':n,'status':'candidate_supported' if n in covered_set else 'needs_model_review' if candidate_ids else 'missing','evidence_ids':[d['eid'] for d in selected if n in d['supports']], 'review_candidates':candidate_ids if n not in covered_set else []} for n in ns],'missing':missing,'evidence':selected,'route':route,'rounds':rounds,'reranker':used_rerank,'semantic_used':any(d.get('semantic') is not None for d in pool),'retrieval_ms':round((time.perf_counter()-began)*1000),'candidate_count':len(pool),'scope_count':len(rows),'estimated_chars':spent,'coverage':len(covered_set),'strategy':strategy,'time_filter':req.get('time_filter') or {},'doc_ids':req.get('doc_ids') or []}

def facts(pack):
    out=[]
    for d in pack['evidence']:
        for m in re.finditer(r'(总学时|实践学时|理论学时)\s*(?:为|是|：|:)?\s*(\d+(?:\.\d+)?)\s*(学时|课时)',d['text']):
            prefix=d['text'][max(0,m.start()-12):m.start()]
            if any(x in prefix for x in ('不超过','至少','不少于','约','不是','不为','最多')):continue
            out.append({'attribute':m[1],'value':float(m[2]),'unit':m[3],'source':d['eid'],'doc':d['doc'],'date':d['start'],'raw':m[0],'offset':m.start()})
    calculations=[]
    for doc in set(f['doc'] for f in out):
        a=[f for f in out if f['doc']==doc and f['attribute']=='总学时'];b=[f for f in out if f['doc']==doc and f['attribute']=='实践学时']
        # Repeated facts from overlapping chunks are not contradictory values.
        av={(f['value'],f['unit']) for f in a};bv={(f['value'],f['unit']) for f in b}
        if len(av)==len(bv)==1 and a[0]['value']>0 and 0<=b[0]['value']<=a[0]['value'] and a[0]['unit']==b[0]['unit']:
            seen_pairs=set()
            for fa in a:
                for fb in b:
                    sources=tuple(dict.fromkeys([fa['source'],fb['source']]))
                    if sources in seen_pairs:continue
                    seen_pairs.add(sources)
                    calculations.append({'expression':f"{fb['value']:g} / {fa['value']:g} × 100%",'result':round(fb['value']/fa['value']*100,4),'sources':list(sources)})
    return out,calculations

def validate(answer,pack,fs,calcs,enhanced=True):
    ids={d['eid']:d for d in pack['evidence']};issues=[];cites=re.findall(r'\[(E\d+)\]',answer)
    if not cites:issues.append('回答未包含可定位的证据引用')
    if any(x not in ids for x in cites):issues.append('存在无效证据编号')
    if enhanced:
        for line in re.split(r'\n|(?<=。)',answer):
            refs=re.findall(r'\[(E\d+)\]',line)
            years=re.findall(r'(?<!\d)(20\d{2})年(?:版|发布)',line)
            if len(set(years))==1 and refs and not any(ids[x].get('start','').startswith(years[0]) for x in refs if x in ids):issues.append('明确版本年份与本句引用的发布日期不匹配')
            for m in re.finditer(r'(总学时|实践学时|理论学时)\s*(?:为|是|：|:)?\s*(\d+(?:\.\d+)?)\s*(学时|课时)',line):
                relevant=[f for f in fs if f['attribute']==m[1] and f['source'] in refs]
                if not relevant:issues.append('学时主张无法由同句引用的结构化事实核验：'+m[0])
                elif not any(f['value']==float(m[2]) and f['unit']==m[3] for f in relevant):issues.append('学时与引用事实不一致：'+m[0])
            for m in re.finditer(r'(\d+(?:\.\d+)?)\s*%',line):
                direct=any(abs(float(x)-float(m[1]))<.00001 for ref in refs if ref in ids for x in re.findall(r'(\d+(?:\.\d+)?)\s*[%％]',ids[ref]['text']))
                derived=any(abs(c['result']-float(m[1]))<.05 and set(c['sources']).issubset(refs) for c in calcs)
                if not direct and not derived:issues.append('百分比未匹配同句引用的原文或确定性计算：'+m[0])
    return {'citation_structure':'passed' if cites and all(x in ids for x in cites) else 'warning','fact_checks':'warning' if issues else 'no_detected_issue','semantic_support':'not_automatically_verified','issues':list(dict.fromkeys(issues))}


def trim_evidence(pack):
    """Drop a redundant evidence item first, retaining IDs and recomputing coverage.
    Only called after runtime tokenizer reports overflow; no hidden use of omitted data.
    """
    evidence=pack['evidence']; counts=collections.Counter(x for d in evidence for x in d.get('supports',[]))
    if len(evidence)<=1:return pack
    index=min(range(len(evidence)),key=lambda i:(sum(counts[x]==1 for x in evidence[i].get('supports',[])), -i))
    removed=evidence[index]; kept=[d for i,d in enumerate(evidence) if i!=index]; ids={d['eid'] for d in kept};reqs=[]
    for old in pack['requirements']:
        r=dict(old);r['evidence_ids']=[x for x in r.get('evidence_ids',[]) if x in ids]
        r['review_candidates']=[x for x in r.get('review_candidates',[]) if x in ids]
        r['status']='candidate_supported' if r['evidence_ids'] else 'needs_model_review' if r['review_candidates'] else 'missing';reqs.append(r)
    missing=[r['label'] for r in reqs if r['status']!='candidate_supported'];coverage=len(reqs)-len(missing)
    return dict(pack,evidence=kept,requirements=reqs,missing=missing,coverage=coverage,estimated_chars=sum(len(d['text'])+len(d['title'])+40 for d in kept),prompt_omitted=pack.get('prompt_omitted',[])+[removed['eid']],route='PARTIAL' if missing and coverage else 'CANDIDATE' if missing else pack['route'])
