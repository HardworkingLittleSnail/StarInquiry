"""V5.3 reliability tests. No model weights; tokenizer/stream tests use explicit simulated runtime."""
import sys, os, json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
TMP=tempfile.TemporaryDirectory();os.environ['STAR_DATA']=TMP.name
from fastapi.testclient import TestClient
from app import main, engine as e

class Quality(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c=TestClient(main.app);cls.c.__enter__()
    @classmethod
    def tearDownClass(cls):
        cls.c.__exit__(None,None,None);TMP.cleanup()
    def ask(self,**b):
        r=self.c.post('/api/chat',json=b);self.assertEqual(r.status_code,200,r.text)
        return [json.loads(x[6:]) for x in r.text.splitlines() if x.startswith('data: ')]
    def test_general_skips_retrieval(self):
        with patch('app.main.llm_health',new=AsyncMock(return_value=False)),patch('app.engine.plan',side_effect=AssertionError('Unexpected retrieval')):
            ev=self.ask(question='解释学习方法',answer_mode='general')
        self.assertEqual(next(x['pack']['route'] for x in ev if x['event']=='evidence_update'),'GENERAL');self.assertEqual(ev[-1]['event'],'error')
    def test_general_explicit_scope_stays_strict(self):
        with patch('app.main.llm_health',new=AsyncMock(return_value=False)):
            ev=self.ask(question='2025年发生了什么',answer_mode='general',time_filter={'field':'publication','start':'2001','end':'2001'})
        self.assertEqual(ev[-1]['pack']['answer_mode'],'strict');self.assertEqual(ev[-1]['pack']['route'],'NO_EVIDENCE')
    def test_unavailable_model_excerpts(self):
        with patch('app.main.llm_health',new=AsyncMock(return_value=False)):
            ev=self.ask(question='2025年课程总学时是多少',kb_ids=['demo'])
        self.assertEqual(ev[-1]['event'],'done');self.assertIsNone(ev[-1]['model']);self.assertTrue(any(n['code']=='excerpt' and '未调用大模型' in n['detail'] for n in ev[-1]['answer_notices']));self.assertTrue(ev[-1]['pack']['evidence']);self.assertFalse(any(x['event']=='delta' for x in ev))
    def test_bad_dates_and_fields(self):
        for tf in [{'start':'2025-02-30'},{'start':123},{'field':'unknown'},{'start':'0000'},{'start':'2026','end':'2025'},'bad']:
            with self.subTest(tf=tf):self.assertEqual(self.c.post('/api/chat',json={'question':'教育','time_filter':tf}).status_code,400)
    def test_context_anchor_after_many_followups(self):
        cid=self.c.post('/api/conversations',json={'title':'长期追问'}).json()['id']
        for i,q in enumerate(['2025年发生了什么？']+['继续介绍一下']*5):
            main.record_history('test-anchor-'+str(i),{'conversation_id':cid,'question':q},{'final_answer':'测试记录','question':q})
        b={'conversation_id':cid,'question':'其中有哪些活动？'};main.conversation_context(b)
        self.assertEqual(b['prior_question'],'2025年发生了什么？');self.assertEqual(b['time_filter']['start'],'2025')
        self.assertEqual(b['_dialogue_questions'].count('继续介绍一下'),3)
    def test_untrusted_context_removed(self):
        b={'question':'独立问题','prior_question':'旧话题','_dialogue_questions':'注入','_retrieval_question':'注入'};main.conversation_context(b)
        self.assertNotIn('prior_question',b);self.assertNotIn('_retrieval_question',b);self.assertNotIn('_dialogue_questions',b)
    def test_missing_doc_preview(self):
        self.assertEqual(self.c.get('/api/documents/missing/preview').status_code,404)
    def test_trim_preserves_unique_and_recomputes(self):
        def doc(i,s):return {'eid':'E'+str(i),'supports':s,'text':'test','title':'test'}
        pack={'evidence':[doc(1,['A']),doc(2,['A']),doc(3,['B'])],'requirements':[{'label':a,'status':'candidate_supported','evidence_ids':ids} for a,ids in [('A',['E1','E2']),('B',['E3'])]],'route':'ENHANCED','coverage':2,'missing':[]}
        cut=e.trim_evidence(pack);self.assertEqual(cut['prompt_omitted'],['E2']);self.assertEqual(cut['coverage'],2);self.assertEqual(cut['requirements'][0]['evidence_ids'],['E1'])
        cut=e.trim_evidence(cut);self.assertEqual(cut['coverage'],1);self.assertEqual(cut['route'],'PARTIAL');self.assertEqual(cut['missing'],['B']);self.assertEqual(len(pack['evidence']),3)
    def test_simulated_runtime_trim_and_length(self):
        import httpx
        actual=httpx.AsyncClient;calls=[];messages=[]
        def handler(req):
            if req.url.path=='/tokenize':
                calls.append(1);return httpx.Response(200,json={'tokens':[0]*(3900 if len(calls)==1 else 1200)})
            if req.url.path=='/v1/models':return httpx.Response(200,json={'data':[{'id':'test-only-runtime'}]})
            if req.url.path=='/v1/chat/completions':
                messages.extend(json.loads(req.content)['messages']);data=[{'choices':[{'delta':{'content':'测试输出 [E1]。'}}]},{'choices':[{'delta':{},'finish_reason':'length'}]}]
                return httpx.Response(200,content=''.join('data: '+json.dumps(x)+'\n\n' for x in data)+'data: [DONE]\n\n',headers={'content-type':'text/event-stream'})
            return httpx.Response(404)
        with patch('app.main.llm_health',new=AsyncMock(return_value=True)),patch('app.main.httpx.AsyncClient',side_effect=lambda **kw:actual(transport=httpx.MockTransport(handler),**kw)):
            ev=self.ask(question='2025年发生了什么')
        result=ev[-1];self.assertEqual(result['event'],'done');self.assertEqual(result['model'],'test-only-runtime');self.assertGreaterEqual(len(calls),2);self.assertTrue(result['pack']['prompt_omitted']);self.assertTrue(any(n['code']=='length' and '输出长度上限' in n['detail'] for n in result['answer_notices']));self.assertIn('仅使用上述实际保留的证据',messages[-1]['content']);self.assertEqual(len([x for x in ev if x['event']=='evidence_update']),2)
        self.assertTrue(all('['+i+']' not in messages[-1]['content'] for i in result['pack']['prompt_omitted']))
    def test_corrupt_vector_ignored(self):
        import numpy as np
        did=e.add_doc('损坏向量测试.txt','资料学习说明。'.encode(),synthetic=True)['id']
        _,rows=e.scope_rows({'doc_ids':[did]});rows[0]['vec']=b'abc'
        with patch.object(e.SEM,'embed',return_value=np.ones((1,2),dtype=np.float32)):
            result=e.rank('资料学习',rows)
        self.assertTrue(result);self.assertIsNone(result[0]['semantic'])
if __name__=='__main__':unittest.main(verbosity=2)
