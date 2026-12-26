"""Versioned source-summary starter and reviewed knowledge packs. No automatic unreviewed crawling."""
import json, re, hashlib, datetime
from pathlib import Path
from . import engine as e
CATEGORIES=['基础理论','中国国防历史','世界国防历史','法律法规','国防教育','科技科普','国家安全教育','国际安全知识','国防文化','年度公开事件','公共安全教育','教学研究']
STARTER=e.ROOT/'knowledge'/'starter.json'

def category_id(name):return 'public-'+hashlib.sha256(name.encode()).hexdigest()[:12]

def import_pack(payload, *, builtin=False):
    if not isinstance(payload,dict) or payload.get('schema')!=1 or not isinstance(payload.get('records'),list):raise ValueError('知识包必须使用 schema=1 与 records 数组')
    if len(payload['records'])>1000:raise ValueError('每包最多1000条，请分批导入')
    if not builtin and payload.get('rights_reviewed') is not True:raise ValueError('须先确认所有内容的使用许可，设置 rights_reviewed=true')
    results=[]
    for r in payload['records']:
        try:
            if not isinstance(r,dict):raise ValueError('记录格式不正确')
            title=str(r.get('title','')).strip(); text=str(r.get('text','')).strip(); cat=r.get('category');source=str(r.get('source','')).strip();license=str(r.get('license','')).strip(); kind=r.get('kind','factual_summary')
            if cat not in CATEGORIES or not title or len(title)>180 or not text or len(text)>100000 or not source or not license or kind not in ('factual_summary','authorized_text'):raise ValueError('检查标题、内容、分类、来源、许可及资料类型')
            if not re.match(r'^https?://[^\s]+$',source) and not source.startswith('授权文件:'):raise ValueError('来源须为网页链接或授权文件标识')
            if kind=='factual_summary':title='[来源摘要] '+title; text='资料类型：独立事实摘要（非网页原文）。\n'+text
            kb=category_id(cat)
            with e.connect() as c:c.execute('INSERT OR IGNORE INTO kbs VALUES(?,?)',(kb,cat))
            # Preserve revised versions; exact duplicates skipped. Never replace user originals.
            name=re.sub(r'[\\/<>:"|?*]','_',title)+'.txt'
            result=e.add_doc(name,text.encode(),kb=kb,source=source,license=license,synthetic=False,date=r.get('publication',''),event=r.get('event',''),valid_from=r.get('valid_from',''),valid_to=r.get('valid_to',''))
            results.append(result)
        except Exception as ex:results.append({'title':str(r.get('title','')) if isinstance(r,dict) else '', 'error':str(ex)})
    return {'records':len(results),'added':sum(not x.get('duplicate') and 'error' not in x for x in results),'duplicate':sum(bool(x.get('duplicate')) for x in results),'failed':sum('error' in x for x in results),'results':results}

def seed_starter():
    raw=STARTER.read_bytes();digest=hashlib.sha256(raw).hexdigest();key='starter_'+digest
    with e.connect() as c:
        if c.execute('SELECT 1 FROM meta WHERE key=?',(key,)).fetchone():return
    # First launch is usable without model downloads: seed keyword index first, then explicit reindex.
    report=import_pack(json.loads(raw),builtin=True)
    if not report['failed']:
        with e.connect() as c:c.execute('INSERT OR IGNORE INTO meta VALUES(?,1)',(key,))
    return report

def coverage():
    with e.connect() as c:
        docs=[dict(x) for x in c.execute('SELECT kb,title,start,event_start,event_end,source,created FROM docs WHERE synthetic=0')]
    counts={cat:sum(d['kb']==category_id(cat) for d in docs) for cat in CATEGORIES};years={}
    for d in docs:
        y=(d['event_start'] or '')[:4]
        if y:years[y]=years.get(y,0)+1
    return {'formal_documents':len(docs),'categories':counts,'event_years':dict(sorted(years.items())),'latest_known_publication':max((d['start'] for d in docs),default=''),'starter_reviewed_on':json.loads(STARTER.read_text(encoding='utf-8'))['reviewed_on'],'note':'数量和时间覆盖并不代表知识完整。来源摘要不是原文；未自动联网抓取。'}
