"""Offline regression: evidence/metadata/pack handling, not actual LLM accuracy."""
import os,sys,tempfile,json,unittest,uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
TMP=tempfile.TemporaryDirectory();os.environ['STAR_DATA']=TMP.name
from fastapi.testclient import TestClient
from app.main import app
from app import engine as e,knowledge as k
class V5(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.c=TestClient(app);cls.c.__enter__()
 @classmethod
 def tearDownClass(cls):cls.c.__exit__(None,None,None);TMP.cleanup()
 def ask(self,**kw):return [json.loads(x[6:]) for x in self.c.post('/api/chat',json=kw).text.splitlines() if x.startswith('data: ')]
 def test_01_corpus(self):
  r=self.c.get('/api/knowledge/coverage').json();self.assertEqual(r['formal_documents'],len(json.loads(k.STARTER.read_text(encoding='utf-8'))['records']));self.assertEqual(len(r['categories']),12);self.assertTrue(all(r['categories'].values()));self.assertEqual(r['latest_known_publication'],'2026-12-14');print('Coverage:',json.dumps(r,ensure_ascii=False))
 def test_02_year_query(self):
  for q in ['2025发生了什么事情','2025年发生了什么事情？','2025年有哪些重要事件？']:
   p=e.plan({'question':q,'formal_only':True});self.assertEqual(p['route'],'ENHANCED');self.assertTrue(p['annual_overview']);self.assertGreaterEqual(len(p['evidence']),3);self.assertTrue(all(not d['synthetic'] and d['event_start'][:4]=='2025' for d in p['evidence']))
 def test_03_year_fallback(self):
  if self.c.get('/api/health').json()['model_ready']:self.skipTest('real model already running')
  r=self.ask(question='2025发生了什么事情');self.assertEqual(r[-1]['event'],'done');self.assertIsNone(r[-1]['model']);self.assertTrue(any(n['code']=='excerpt' and '未调用大模型' in n['detail'] for n in r[-1]['answer_notices']));self.assertIn('国防公开课',r[-1]['final_answer']);self.assertTrue(any(n['code']=='annual' and '不是完整年度清单' in n['detail'] for n in r[-1]['answer_notices']))
 def test_04_latest(self):
  p=e.plan({'question':'新时代全民国防教育大纲','formal_only':True,'time_filter':{'start':'2026-12-14','end':'2026-12-14'}});self.assertTrue(p['evidence']);self.assertTrue(all(d['start']=='2026-12-14' for d in p['evidence']))
 def test_05_event_publication_separation(self):
  # 2026 May document discusses April event; don't mix the two date types.
  _,ev=e.scope_rows({'formal_only':True,'time_filter':{'field':'event','start':'2026-04','end':'2026-04','match':'overlap'}})
  _,pub=e.scope_rows({'formal_only':True,'time_filter':{'field':'publication','start':'2026-04','end':'2026-04'}})
  self.assertTrue(any('高校国家安全教育重点任务' in d['title'] for d in ev));self.assertFalse(any('高校国家安全教育重点任务' in d['title'] for d in pub))
 def test_06_strict_scope(self):
  r=self.ask(question='2025发生了什么事情',answer_mode='enhanced',time_filter={'field':'publication','start':'2022','end':'2022'});self.assertEqual(r[-1]['pack']['route'],'NO_EVIDENCE');self.assertEqual(r[-1]['pack']['answer_mode'],'strict')
 def test_07_general_route(self):
  if self.c.get('/api/health').json()['model_ready']:self.skipTest('real model already running')
  r=self.ask(question='为什么天空是蓝色的',answer_mode='general');p=next(x['pack'] for x in r if x['event']=='evidence_update');self.assertEqual(p['route'],'GENERAL');self.assertFalse(p['evidence']);self.assertEqual(r[-1]['event'],'error')
 def test_08_pack_rights_duplicate(self):
  doc={'title':'授权资料导入测试','category':'教学研究','publication':'2026-12-16','source':'授权文件:测试许可','license':'测试用原创材料','kind':'authorized_text','text':'教学资料的公开阅读测试：此文仅用于导入功能验证。'};p={'schema':1,'records':[doc]}
  self.assertEqual(self.c.post('/api/knowledge/import-pack',json=p).status_code,400);p['rights_reviewed']=True
  self.assertEqual(self.c.post('/api/knowledge/import-pack',json=p).json()['added'],1);self.assertEqual(self.c.post('/api/knowledge/import-pack',json=p).json()['duplicate'],1)
 def test_09_seed_idempotent(self):
  before=k.coverage()['formal_documents'];k.seed_starter();self.assertEqual(k.coverage()['formal_documents'],before)
 def test_10_large_fts_shortlist(self):
  # Synthetic index-only stress fixture; not shipped as knowledge.
  with e.connect() as c:
   if not c.execute("SELECT 1 FROM sqlite_master WHERE name='chunk_fts'").fetchone():self.skipTest('FTS5 unavailable')
   did=uuid.uuid4().hex;c.execute('INSERT INTO docs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(did,'demo','测试规模','unique-test','合成','测试',1,'2026-01-01','2026-12-31','','','','','none','2026'))
   c.executemany('INSERT INTO chunks VALUES(?,?,?,?,?,?,?)',[(uuid.uuid4().hex,did,i,'测试',None,'通用教学测试内容' if i<2300 else '唯一检索标记星辰',None) for i in range(2301)])
   c.executemany('INSERT INTO chunk_fts(rowid,content) VALUES(?,?)',[(r[0],' '.join(e.tokens(r[1]))) for r in c.execute('SELECT rowid,text FROM chunks WHERE doc=?',(did,))]);
  _,rs=e.scope_rows({'question':'唯一检索标记星辰','kb_ids':['demo']},shortlist=True);self.assertLessEqual(len(rs),1200);self.assertTrue(any('唯一检索标记星辰' in d['text'] for d in rs));
  with e.connect() as c:c.execute('DELETE FROM docs WHERE id=?',(did,));self.assertFalse(c.execute("SELECT 1 FROM chunk_fts WHERE chunk_fts MATCH '\"星辰\"'").fetchone())
 def test_12_topic_events(self):
  p=e.plan({'question':'2026年发生了哪些国防教育活动？','formal_only':True});self.assertTrue(p['annual_overview']);self.assertGreaterEqual(len(p['evidence']),3);self.assertTrue(all('国防教育' in d['title']+' '+d['text'] for d in p['evidence']))
 def test_11_missing_year(self):
  p=e.plan({'question':'2037年发生了什么事情','formal_only':True});self.assertEqual(p['route'],'NO_EVIDENCE')
if __name__=='__main__':unittest.main(verbosity=2)
