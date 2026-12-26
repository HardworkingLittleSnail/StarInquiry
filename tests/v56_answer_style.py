"""Prompt/stream contract tests using a mock runtime, not a Qwen quality benchmark."""
import os, sys, tempfile, unittest, json
from pathlib import Path
from unittest.mock import patch, AsyncMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
TMP=tempfile.TemporaryDirectory();os.environ['STAR_DATA']=TMP.name
from app import main, answer_style as s
from fastapi.testclient import TestClient
import httpx

class Style(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.c=TestClient(main.app);cls.c.__enter__()
    @classmethod
    def tearDownClass(cls):cls.c.__exit__(None,None,None);TMP.cleanup()
    def ask(self,**b):
        r=self.c.post('/api/chat',json=b);self.assertEqual(r.status_code,200)
        return [json.loads(x[6:]) for x in r.text.splitlines() if x.startswith('data: ')][-1]
    def simulated(self,text,finish='stop',**b):
        actual=httpx.AsyncClient;captured=[]
        def handler(req):
            if req.url.path=='/tokenize':return httpx.Response(200,json={'tokens':[0]*500})
            if req.url.path=='/v1/models':return httpx.Response(200,json={'data':[{'id':'simulated'}]})
            if req.url.path=='/v1/chat/completions':
                captured.extend(json.loads(req.content)['messages']);events=[{'choices':[{'delta':{'content':text}}]},{'choices':[{'delta':{},'finish_reason':finish}]}]
                return httpx.Response(200,content=''.join('data: '+json.dumps(x)+'\n\n' for x in events)+'data: [DONE]\n\n')
            return httpx.Response(404)
        with patch('app.main.llm_health',new=AsyncMock(return_value=True)),patch('app.main.httpx.AsyncClient',side_effect=lambda **kw:actual(transport=httpx.MockTransport(handler),**kw)):
            result=self.ask(**b)
        self.assertEqual(result['event'],'done',result);return result,captured
    def test_general_body_untouched(self):
        text='国防教育有助于提高国防意识。不等于军事训练。';r,m=self.simulated(text,question='什么是国防教育',answer_mode='general')
        self.assertEqual(r['final_answer'],text);self.assertEqual([x['code'] for x in r['answer_notices']],['general']);self.assertNotIn('证据：',m[-1]['content']);self.assertIn('直接回答',m[0]['content'])
    def test_strict_prompt_no_diagnostics(self):
        text='本课程总学时为32学时 [E1]。';r,m=self.simulated(text,question='2025年课程总学时是多少',kb_ids=['demo'])
        self.assertEqual(r['final_answer'],text);self.assertNotIn('需求：',m[-1]['content']);self.assertNotIn('缺失：',m[-1]['content']);self.assertIn('仅依据本轮证据',m[0]['content']);self.assertIn('[E1]',m[-1]['content']);self.assertIn('合成示例',m[-1]['content'])
    def test_invalid_citation_not_hidden(self):
        text='总学时为99学时 [E999]。';r,_=self.simulated(text,question='2025年课程总学时是多少',kb_ids=['demo']);self.assertEqual(r['final_answer'],text);self.assertTrue(any(n['code']=='validation' and '无效证据编号' in n['detail'] for n in r['answer_notices']))
    def test_output_limit_not_duplicate_warning(self):
        r,_=self.simulated('学习知识需要阅读与练习。',finish='length',question='如何学习',answer_mode='general');self.assertEqual({n['code'] for n in r['answer_notices']},{'general','length'});self.assertNotIn('输出长度上限',r['final_answer'])
    def test_no_evidence_short_and_no_scope_leak(self):
        r=self.ask(question='2025年发生了什么',time_filter={'start':'1900','end':'1900','field':'publication'});self.assertEqual(r['pack']['route'],'NO_EVIDENCE');self.assertFalse(r['pack']['evidence']);self.assertLess(len(r['final_answer']),40);self.assertFalse(r['answer_notices'])
    def test_annual_notice_and_excerpt(self):
        with patch('app.main.llm_health',new=AsyncMock(return_value=False)):r=self.ask(question='2025年发生了什么')
        self.assertEqual({n['code'] for n in r['answer_notices']},{'excerpt','annual'});self.assertNotIn('未调用大模型',r['final_answer']);self.assertNotIn('独立事实摘要（非网页原文）',r['final_answer']);self.assertIn('[E1]',r['final_answer'])
    def test_preserve_real_qualification(self):
        text='该文件没有规定具体学时，因此不能确定总学时。';r,_=self.simulated(text,question='2025年课程总学时是多少',kb_ids=['demo']);self.assertEqual(r['final_answer'],text)
    def test_annual_prompt_source_dates_and_synthetic(self):
        p={'route':'ENHANCED','annual_overview':True,'evidence':[{'eid':'E1','title':'[来源摘要] 示例.txt','section':'正文','start':'2026-01-01','event_start':'2025-12-01','text':'资料类型：独立事实摘要（非网页原文）。\n记录一项教育活动。'}]};q=s.user_prompt({'question':'2025年发生了什么'},p,[],[]);self.assertIn('发布 2026-01-01',q);self.assertIn('事件 2025-12-01',q);self.assertIn('来源摘要',q);self.assertNotIn('非网页原文',q);self.assertIn('区分已发生和计划',s.system_prompt(p))
if __name__=='__main__':unittest.main(verbosity=2)
