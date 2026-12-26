"""Regression for short natural-language annual queries; no real LLM weights required."""
import json, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
TMP=tempfile.TemporaryDirectory();os.environ['STAR_DATA']=TMP.name
from fastapi.testclient import TestClient
from app import engine as e
from app.main import app

class Annual(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.health=patch('app.main.llm_health',return_value=False);cls.health.start()
        cls.c=TestClient(app);cls.c.__enter__()
    @classmethod
    def tearDownClass(cls):
        cls.c.__exit__(None,None,None);cls.health.stop();TMP.cleanup()
    def ask(self,**body):
        r=self.c.post('/api/chat',json=body);self.assertEqual(r.status_code,200)
        return [json.loads(x[6:]) for x in r.text.splitlines() if x.startswith('data: ')][-1]
    def test_short_and_paraphrase(self):
        for q in ['2025年发生了什么','2025年发生了什么？','2025年发生了哪些','2025年发生了什么事','2025年都发生了什么','2025年发生什么','2025年有什么重要的事情','请问2025年发生了什么呢','2025年大事记','回顾2025年','2025年发生了什么事情','2025年有什么大事']:
            with self.subTest(q=q):
                r=self.ask(question=q);p=r['pack'];self.assertEqual(r['event'],'done');self.assertTrue(p['annual_overview']);self.assertEqual(p['route'],'ENHANCED');self.assertEqual(len(p['evidence']),10);self.assertTrue(any(n['code']=='excerpt' and '未调用大模型' in n['detail'] for n in r['answer_notices']));self.assertTrue(any(n['code']=='annual' and '不是完整年度清单' in n['detail'] for n in r['answer_notices']));print(q, len(p['evidence']))
    def test_no_annual_false_positive(self):
        for q in ['2025年版课程总学时是多少','2025年发生了什么法律修订','2025年有哪些国防教育活动']:
            self.assertFalse(e.broad_event_question(q,e.event_year(q)))
    def test_explicit_scope(self):
        r=self.ask(question='2025年发生了什么',kb_ids=['main']);self.assertEqual(r['pack']['route'],'NO_EVIDENCE');self.assertIn('所选资料中未找到',r['final_answer']);self.assertFalse(r['pack']['evidence'])
        r=self.ask(question='2025年发生了什么',answer_mode='enhanced',time_filter={'field':'publication','start':'2022','end':'2022'});self.assertEqual(r['pack']['route'],'NO_EVIDENCE');self.assertEqual(r['pack']['answer_mode'],'strict')
    def test_missing_year(self):
        r=self.ask(question='2037年发生了什么',answer_mode='enhanced');self.assertEqual(r['pack']['route'],'NO_EVIDENCE');self.assertIn('资料不足',r['final_answer'])
    def test_release(self):
        self.assertEqual(self.c.get('/api/health').json()['release'],'5.7.0')
if __name__=='__main__':unittest.main(verbosity=2)
