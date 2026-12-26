"""V5.1 regression: actual retrieval, local API, and mocked embedding recall. No LLM quality claims."""
import os,sys,tempfile,json,unittest,uuid
from pathlib import Path
from unittest.mock import patch
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
TMP=tempfile.TemporaryDirectory();os.environ['STAR_DATA']=TMP.name
from app import engine as e, knowledge as k
from app.main import app
from fastapi.testclient import TestClient
class OpenQuestions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mock=patch('app.main.llm_health',return_value=False);cls.mock.start();cls.c=TestClient(app);cls.c.__enter__()
    @classmethod
    def tearDownClass(cls):cls.c.__exit__(None,None,None);cls.mock.stop();TMP.cleanup()
    def ask(self,**kw):
        r=self.c.post('/api/chat',json=kw);self.assertEqual(r.status_code,200);return [json.loads(x[6:]) for x in r.text.splitlines() if x.startswith('data: ')]
    def test_01_annual_variants(self):
        for q in ['盘点2025年','2025年有哪些值得关注的事情','2025年有哪些重要进展','回顾2025年','2025年发生了什么']:
            with self.subTest(q=q):
                p=e.plan({'question':q,'formal_only':True});self.assertTrue(p['annual_overview']);self.assertEqual(p['event_candidates'],15);self.assertEqual(len(p['evidence']),10)
                self.assertTrue(all(x['event_start'].startswith('2025') for x in p['evidence']))
    def test_02_event_vs_publication(self):
        p=e.plan({'question':'2025年有哪些国家安全教育活动','formal_only':True});self.assertTrue(any(x['start']=='2026-04-15' for x in p['evidence']))
        p=e.plan({'question':'2025年有哪些国家安全教育活动','formal_only':True,'time_filter':{'field':'publication','start':'2025','end':'2025'}});self.assertTrue(all(x['start'].startswith('2025') for x in p['evidence']))
    def test_03_candidate_not_false_coverage(self):
        d=e.add_doc('蓝色海洋课程.txt','蓝色海洋课程包含观察自然、阅读档案的课堂活动。'.encode(),synthetic=True)
        q='蓝色海洋课程与星辰档案之间的内在关联、前因后果、演进脉络及相互影响如何理解'
        r=self.ask(question=q,doc_ids=[d['id']]);p=r[-1]['pack'];self.assertEqual(p['route'],'CANDIDATE');self.assertEqual(p['coverage'],0);self.assertEqual(p['requirements'][0]['status'],'needs_model_review');self.assertTrue(p['evidence'][0]['candidate_only']);self.assertTrue(any(n['code']=='excerpt' and '尚未经模型判断' in n['detail'] for n in r[-1]['answer_notices']))
    def test_04_unrelated(self):
        p=e.plan({'question':'火星上有多少居民','formal_only':True});self.assertEqual(p['route'],'NO_EVIDENCE')
    def test_05_no_scope_escape(self):
        r=self.ask(question='2025年发生了什么',answer_mode='general',time_filter={'start':'2001','end':'2001'});self.assertEqual(r[-1]['pack']['route'],'NO_EVIDENCE');self.assertEqual(r[-1]['pack']['answer_mode'],'strict')
    def test_06_open_questions(self):
        for q,anchor in [('国防教育法是哪一年修订的','国防教育法'),('高校学生怎样学习国家安全知识','国家安全'),('联合国第80届大会什么时候开始','第八十届'),('新时代全民国防教育大纲','大纲')]:
            p=e.plan({'question':q,'formal_only':True});self.assertTrue(any(anchor in d['title']+d['text'] for d in p['evidence']),q)
    def test_07_full_scope_dense_recall(self):
        # Synthetic stress data, mocked query embedding, actual SQL and vector scan.
        did=uuid.uuid4().hex;target=uuid.uuid4().hex
        with e.connect() as c:
            c.execute('INSERT INTO docs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(did,'demo','检索压力','stress-v51','合成','测试',1,'2025-01-01','2025-12-31','','','','','none','2025'))
            rows=[(uuid.uuid4().hex,did,i,'正文',None,'星辰档案',np.array([0.,1.],np.float32).tobytes()) for i in range(2001)]
            rows.append((target,did,2001,'正文',None,'完全不同的同义候选',np.array([1.,0.],np.float32).tobytes()));c.executemany('INSERT INTO chunks VALUES(?,?,?,?,?,?,?)',rows)
            c.executemany('INSERT INTO chunk_fts(rowid,content) VALUES(?,?)',[(r[0],' '.join(e.tokens(r[1]))) for r in c.execute('SELECT rowid,text FROM chunks WHERE doc=?',(did,))])
        try:
            with patch.object(e.SEM,'embed',return_value=np.array([[1.,0.]],np.float32)):
                _,lex=e.scope_rows({'question':'星辰档案','doc_ids':[did],'retrieval':'keyword'},True);self.assertNotIn(target,{d['id'] for d in lex})
                _,hybrid=e.scope_rows({'question':'星辰档案','doc_ids':[did]},True);self.assertIn(target,{d['id'] for d in hybrid});self.assertLessEqual(len(hybrid),1240)
        finally:
            with e.connect() as c:c.execute('DELETE FROM docs WHERE id=?',(did,))
    def test_08_incremental_index(self):
        with patch.object(e.SEM,'available',return_value=True),patch.object(e.SEM,'embed',side_effect=lambda items,**kw:np.ones((len(items),2),dtype=np.float32)):
            a=self.c.post('/api/reindex?missing_only=true');self.assertEqual(a.status_code,200);self.assertGreater(a.json()['indexed'],0)
            self.assertEqual(self.c.post('/api/reindex?missing_only=true').json()['indexed'],0)
    def test_09_seed_preserves_existing(self):
        before=k.coverage()['formal_documents'];k.seed_starter();self.assertEqual(k.coverage()['formal_documents'],before)
if __name__=='__main__':unittest.main(verbosity=2)
