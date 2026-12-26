"""CPU-only document inspection and source-backed practice; no invented answers."""
import hashlib, re, collections, uuid, datetime, json
from . import engine as e


def document(id):
    with e.connect() as c:
        d=c.execute('SELECT * FROM docs WHERE id=?',(id,)).fetchone()
        if not d:raise KeyError('资料不存在')
        chunks=[dict(x) for x in c.execute('SELECT id,section,page,ordinal,text FROM chunks WHERE doc=? ORDER BY ordinal',(id,))]
    return dict(d),chunks


def excerpt(s, n=230):
    return s[:n]+('…' if len(s)>n else '')


def passages(rows):
    """Recover sentences across overlapping chunks, maintaining source chunk IDs.
    A passage crossing a boundary has both IDs, never a fabricated source offset.
    """
    groups=collections.OrderedDict()
    for r in rows:groups.setdefault((r['section'],r['page']),[]).append(r)
    out=[]
    for (section,page),rs in groups.items():
        text='';spans=[]
        for r in rs:
            t=r['text'].strip();overlap=0
            for n in range(min(65,len(text),len(t)),11,-1):
                if text.endswith(t[:n]):overlap=n;break
            if text and not overlap:text+='\n'
            start=len(text)-overlap;text+=t[overlap:];spans.append((start,len(text),r['id']))
        for m in re.finditer(r'[^。！？；\n]+[。！？；]?',text):
            t=m.group().strip()
            if len(t)<12:continue
            ids=[cid for lo,hi,cid in spans if lo<m.end() and hi>m.start()]
            if ids:out.append({'text':t,'chunk':ids[0],'chunks':ids,'section':section,'page':page})
    return out


def norm(s):return re.sub(r'[\s。！？；，、]+','',s)
def terms(s):return {t for t in e.tokens(s) if len(t)>1 and not t.isdigit() and t not in e.STOP_TERMS}


def compare_passages(a,b):
    # Exact deduplication first, then conservative lexical alignment, not semantic entailment.
    aa={norm(x['text']):x for x in a};bb={norm(x['text']):x for x in b};common=aa.keys() & bb.keys()
    left=[x for k,x in aa.items() if k not in common];right=[x for k,x in bb.items() if k not in common]
    index=collections.defaultdict(list);rt=[terms(x['text']) for x in right]
    for j,ts in enumerate(rt):
        for t in ts:index[t].append(j)
    pairs=[];used=set();matched=set()
    for i,x in enumerate(left):
        ts=terms(x['text']);votes=collections.Counter(j for t in ts if len(index[t])<=100 for j in index[t]);options=[]
        for j,_ in votes.most_common(25):
            if j in used:continue
            score=len(ts&rt[j])/max(1,len(ts|rt[j]))
            if score>=.48 and len(ts&rt[j])>=4:options.append((score,j))
        if not options:continue
        score,j=max(options);used.add(j);matched.add(i)
        pairs.append({'a':x,'b':right[j],'similarity':round(score,3)})
    return {'common':len(common),'only_a':len(left),'only_b':len(right),'aligned_count':len(pairs),'aligned':pairs[:100],
            'unmatched_a_count':len(left)-len(matched),'unmatched_b_count':len(right)-len(used),
            'unmatched_a':[x for i,x in enumerate(left) if i not in matched][:100],
            'unmatched_b':[x for j,x in enumerate(right) if j not in used][:100],
            'note':'先去重并匹配相同句，再对相近句进行词组对齐；相近不代表语义等价。独有内容及对齐句各最多展示100项，统计覆盖全部可解析句。'}


def overview(ids,focus=''):
    if not isinstance(ids,list) or not 1<=len(ids)<=2 or len(set(ids))!=len(ids):raise ValueError('请选择一至两份不同资料')
    result=[];sets=[]
    for id in ids:
        d,rows=document(id);groups=collections.OrderedDict();sentences=passages(rows);sets.append(sentences)
        for r in rows:
            key=(r['section'],r['page']);g=groups.setdefault(key,{'section':r['section'],'page':r['page'],'count':0,'candidates':[]});g['count']+=1;g['candidates'].append(r)
        by_section=collections.defaultdict(list)
        for x in sentences:by_section[(x['section'],x['page'])].append(x)
        sections=[];query=terms(focus)
        for key,g in groups.items():
            candidates=g.pop('candidates');ps=list({norm(x['text']):x for x in by_section[key]}.values())
            if not ps:ps=[{'text':candidates[0]['text'],'chunk':candidates[0]['id'],'chunks':[candidates[0]['id']]}]
            tf=collections.Counter(t for x in ps for t in terms(x['text']));chosen=[];budget=520
            for _ in range(min(3,len(ps))):
                def gain(x):
                    ts=terms(x['text']);overlap=max((len(ts&terms(y['text']))/max(1,len(ts|terms(y['text']))) for y in chosen),default=0)
                    central=sum(tf[t] for t in ts)/max(1,len(ts))/max(1,len(ps));return (4*len(ts&query)/max(1,len(query))+central-.9*overlap)
                pool=[x for x in ps if x not in chosen and len(x['text'])<=budget]
                if not pool:break
                x=max(pool,key=gain);chosen.append(x);budget-=len(x['text'])
            if not chosen:chosen=[ps[0]]
            chosen.sort(key=ps.index);g['passages']=[dict(x,text=excerpt(x['text'],520)) for x in chosen];g['chunk']=chosen[0]['chunk'];g['excerpt']='\n'.join(x['text'] for x in g['passages']);sections.append(g)
        result.append({'id':id,'title':d['title'],'source':d['source'],'publication':d['start'],'synthetic':bool(d['synthetic']),'chunks':len(rows),'sections':sections,'section_count':len(sections)})
    return {'documents':result,'comparison':compare_passages(*sets) if len(sets)==2 else None,'note':'按章节恢复重叠文本，选择与重点相关且互补的原文句，保留定位。是提取式速览，不是模型全文总结。'}


def practice(id,limit=8):
    d,rows=document(id);cards=[];seen=set()
    for r in passages(rows):
        s=r['text']
        if not 15<=len(s)<=280 or s.startswith('资料类型：'):continue
        if norm(s) in seen:continue
        seen.add(norm(s))
        # Prefer an explicit quantity attached to a meaningful noun rather than an arbitrary digit.
        m=re.search(r'(?<!\d)(?:\d{4}年(?:\d{1,2}月(?:\d{1,2}日)?)?|\d+(?:\.\d+)?(?:学时|课时|小时|人|%))',s)
        answer=m.group() if m else ''
        prompt=s[:m.start()]+'____'+s[m.end():] if m else '阅读后复述本段的核心知识。'
        cid=hashlib.sha256((id+'\0'+s).encode()).hexdigest()[:24]
        cards.append({'id':cid,'doc':id,'chunk':r['chunk'],'chunks':r['chunks'],'section':r['section'],'prompt':prompt,'answer':answer or s,'excerpt':s,'kind':'cloze' if m else 'recall'})
    with e.connect() as c:saved={x['card']:dict(x) for x in c.execute('SELECT * FROM study_reviews WHERE doc=?',(id,))}
    now=datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    def due(x):
        r=x.get('review')
        if not r or r['status']=='again':return True
        try:return datetime.datetime.fromisoformat(r['updated'])+datetime.timedelta(days=min(14,2**min(3,max(0,r['attempts']-1))))<=now
        except (TypeError,ValueError):return True
    for x in cards:x['review']=saved.get(x['id']);x['due']=due(x)
    cards.sort(key=lambda c:(not c['due'],c['kind']!='cloze'))
    # Diversify chapters within the due queue, without displacing overdue cards with mastered ones.
    ordered=[]
    for state in (True,False):
        groups=collections.defaultdict(list)
        for x in cards:
            if x['due']==state:groups[x['section']].append(x)
        while any(groups.values()):
            for group in groups.values():
                if group:ordered.append(group.pop(0))
    return {'title':d['title'],'synthetic':bool(d['synthetic']),'cards':ordered[:limit],'available':len(cards),'due':sum(x['due'] for x in cards),'note':'来源原文填空支持确定性判分；复述自评。已掌握卡按复习次数延后复习，尚未到期仍可手动练习。'}


def check_answer(actual,expected):
    # Only exact normalized forms, no fuzzy semantic claims.
    import unicodedata
    def clean(s):return re.sub(r'\s+','',unicodedata.normalize('NFKC',s)).rstrip('。')
    a,b=clean(actual),clean(expected)
    if a==b:return True
    m=re.fullmatch(r'(\d+(?:\.\d+)?)(学时|课时|小时|人|%)',b)
    if m:
        v=re.fullmatch(r'(\d+(?:\.\d+)?)(学时|课时|小时|人|%)?',a)
        return bool(v and float(v[1])==float(m[1]) and (not v[2] or v[2]==m[2]))
    m=re.fullmatch(r'(\d{4})年(?:(\d{1,2})月(?:(\d{1,2})日)?)?',b)
    if m:
        a=a.replace('年','-').replace('月','-').replace('日','').strip('-').replace('/','-')
        try:return [int(v) for v in a.split('-')]==[int(v) for v in m.groups() if v]
        except ValueError:return False
    return False


def review(doc,card,status,answer=None):
    if status not in ('known','again'):raise ValueError('未知复习状态')
    p=practice(doc,limit=1000000);item=next((x for x in p['cards'] if x['id']==card),None)
    if not item:raise KeyError('学习卡片不存在或原文已更新')
    correct=None
    if item['kind']=='cloze' and answer is not None:
        correct=check_answer(str(answer),item['answer'])
        if not correct:status='again'
    with e.connect() as c:
        c.execute('INSERT INTO study_reviews(card,doc,status,attempts,updated) VALUES(?,?,?,1,CURRENT_TIMESTAMP) ON CONFLICT(card) DO UPDATE SET status=excluded.status,attempts=study_reviews.attempts+1,updated=CURRENT_TIMESTAMP',(card,doc,status))
    return {'ok':True,'status':status,'correct':correct}


def diagnostics():
    with e.connect() as c:
        db=c.execute('PRAGMA quick_check').fetchone()[0];orphans=len(c.execute('PRAGMA foreign_key_check').fetchall())
        rows=c.execute('SELECT path FROM docs').fetchall();missing=sum(not (e.DATA/'originals'/r['path']).is_file() for r in rows)
        chunks=c.execute('SELECT count(*) FROM chunks').fetchone()[0];vectors=c.execute('SELECT count(*) FROM chunks WHERE vec IS NOT NULL').fetchone()[0]
        try:fts=c.execute('SELECT count(*) FROM chunk_fts').fetchone()[0]
        except Exception:fts=None
    return {'database_ok':db=='ok','database_message':db,'foreign_key_issues':orphans,'missing_originals':missing,'chunks':chunks,'vectors':vectors,'fts_rows':fts,'checked_at':datetime.datetime.now().astimezone().isoformat(timespec='seconds')}
