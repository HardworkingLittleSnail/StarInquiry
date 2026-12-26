"""Functional quality regression; real document text, explicit synthetic fixtures, no model claims."""
import os,sys,tempfile,unittest,datetime
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
TMP=tempfile.TemporaryDirectory();os.environ['STAR_DATA']=TMP.name
from app import engine as e,workspace as w
from app.main import app
from fastapi.testclient import TestClient
class Depth(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.c=TestClient(app);cls.c.__enter__()
 @classmethod
 def tearDownClass(cls):cls.c.__exit__(None,None,None);TMP.cleanup()
 def add(self,name,text):return e.add_doc(name,text.encode(),synthetic=True)['id']
 def test_pair_actual_changed_content(self):
  a=self.add('旧版.md','# 课程\n本课程规定总学时为24学时，采用期末考试和过程评价相结合的方式。\n本课程仅有传统课堂教学安排。')
  b=self.add('新版.md','# 课程\n本课程规定总学时为32学时，采用期末考试和过程评价相结合的方式。\n新版增加开放教育活动与读书分享。')
  r=self.c.post('/api/workspace/overview',json={'doc_ids':[a,b]}).json()['comparison'];self.assertEqual(r['aligned_count'],1);pair=r['aligned'][0];self.assertIn('24学时',pair['a']['text']);self.assertIn('32学时',pair['b']['text']);self.assertTrue(pair['a']['chunk']);self.assertTrue(pair['b']['chunk']);self.assertEqual(r['unmatched_a_count'],1);self.assertEqual(r['unmatched_b_count'],1)
 def test_recover_overlap_and_source(self):
  s='第一句记录了一些完整的教育资料与章节信息。'*28+'目标事项包括阅读课程材料以及完成指定学习任务。'+'下一句记录另一种不同的课堂学习方法。'*25
  d=self.add('长资料.txt',s);_,rows=w.document(d);self.assertGreater(len(rows),1);ps=w.passages(rows);self.assertEqual(''.join(x['text'] for x in ps),s);self.assertTrue(all(x['chunk'] in {r['id'] for r in rows} for x in ps))
 def test_focused_overview(self):
  d=self.add('重点.txt','这是介绍背景的说明，内容涉及历史与文化。'*30+'课程的实践学时安排明确规定应当参加公开教育活动。')
  r=w.overview([d],'实践学时安排')['documents'][0]['sections'][0];self.assertIn('实践学时',r['excerpt']);self.assertLessEqual(len(r['passages']),3)
 def test_answer_units_and_date(self):
  for a,b in [('３２','32学时'),('32.0学时','32学时'),('2025-05-12','2025年5月12日'),('2025/5/12','2025年5月12日')]:self.assertTrue(w.check_answer(a,b),(a,b))
  for a,b in [('32人','32学时'),('33','32学时'),('2025-05','2025年5月12日'),('','32学时')]:self.assertFalse(w.check_answer(a,b),(a,b))
 def test_wrong_answer_not_mastered(self):
  d=self.add('课程.txt','本教学资料说明课程总学时为32学时，学生应当按规定完成学习。');card=w.practice(d)['cards'][0]
  result=self.c.post('/api/workspace/review',json={'doc':d,'card':card['id'],'status':'known','answer':'31'}).json();self.assertEqual(result['status'],'again');self.assertFalse(result['correct']);self.assertTrue(w.practice(d)['cards'][0]['due'])
  result=self.c.post('/api/workspace/review',json={'doc':d,'card':card['id'],'status':'known','answer':'32'}).json();self.assertEqual(result['status'],'known');self.assertTrue(result['correct']);self.assertFalse(w.practice(d)['cards'][0]['due'])
 def test_due_queue(self):
  d=self.add('复习资料.md','# 第一章\n本教学资料记载2025年开展公开教育课程。\n# 第二章\n本教学课程总学时为32学时，采用课堂教学。');r=w.practice(d);first=r['cards'][0];w.review(d,first['id'],'known');self.assertNotEqual(w.practice(d)['cards'][0]['id'],first['id']);
  with e.connect() as c:c.execute("UPDATE study_reviews SET updated='2000-01-01 00:00:00' WHERE card=?",(first['id'],))
  self.assertTrue(next(x for x in w.practice(d)['cards'] if x['id']==first['id'])['due'])
 def test_reranker_used_in_selection(self):
  from unittest.mock import patch
  import numpy as np
  ids=[self.add(str(i)+'.txt',f'本教学资料说明课程总学时为32学时，并介绍课程内容与公开学习安排。第{i}组。') for i in range(3)]
  req={'question':'课程总学时是多少？','doc_ids':ids,'mode':'deep'}
  with patch.object(e.SEM,'rerank',side_effect=lambda q,docs:np.arange(len(docs),dtype=float)):
   r=e.plan(req);self.assertTrue(r['reranker']);self.assertTrue(r['evidence']);self.assertIn('rerank_score',r['evidence'][0])
 def test_repeated_facts_and_percent(self):
  def ev(id,text):return {'eid':id,'doc':'same','start':'2025-01-01','text':text}
  p={'evidence':[ev('E1','总学时为32学时。实践学时为12学时。'),ev('E2','总学时为32学时。实践学时为12学时。原文另记载比例为20%。')]};f,c=e.facts(p)
  self.assertTrue(any(x['result']==37.5 for x in c));self.assertFalse(e.validate('实践占比37.5% [E2]。',p,f,c)['issues']);self.assertFalse(e.validate('资料记载比例为20% [E2]。',p,f,c)['issues']);self.assertTrue(e.validate('资料记载比例为20% [E1]。',p,f,c)['issues']);self.assertTrue(e.validate('比例为99% [E1]。',p,f,[])['issues'])
 def test_large_scope_supplement_requeries(self):
  # Instrument the actual plan's query interface; the scope result is a simulated shortlist.
  from unittest.mock import patch
  base={'doc':'d','title':'合成课程','section':'正文','vec':None,'start':'2025-01-01','event_start':'','event_end':'','ordinal':0}
  first=[dict(base,id=str(i),text='本课程总学时为32学时。') for i in range(1200)]
  missing=dict(base,id='target',doc='other',text='本课程考核方式采用过程考核和期末考试。')
  calls=[]
  def scope(req,shortlist=False):
   calls.append(req['question']);return 1,[missing] if req['question']=='考核方式' else first
  with patch.object(e,'scope_rows',side_effect=scope):r=e.plan({'question':'课程总学时与考核方式是什么？','retrieval':'keyword'})
  self.assertIn('考核方式',calls);self.assertTrue(any(x['id']=='target' for x in r['evidence']));self.assertEqual(r['coverage'],2)
if __name__=='__main__':unittest.main(verbosity=2)
