"""Run from project root: python tests/smoke.py. No weights required; no fake model."""
import os,sys,tempfile,json,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
TMP=tempfile.TemporaryDirectory();os.environ['STAR_DATA']=TMP.name
from fastapi.testclient import TestClient
from app.main import app
from app import engine as e
class Smoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.client=TestClient(app);cls.client.__enter__()
    @classmethod
    def tearDownClass(cls):cls.client.__exit__(None,None,None);TMP.cleanup()
    def test_01_home_and_status(self):
        self.assertEqual(self.client.get('/').status_code,200);self.assertEqual(self.client.get('/api/health').json()['documents'],4+len(json.loads((e.ROOT/'knowledge'/'starter.json').read_text(encoding='utf-8'))['records']))
    def test_02_date_filter(self):
        b={'question':'课程学时','kb_ids':['demo'],'time_filter':{'start':'2025-01-01','end':'2025-12-31'}};r=self.client.post('/api/search',json=b).json();self.assertTrue(r['results']);self.assertTrue(all(x['start']=='2025-01-01' for x in r['results']))
    def test_03_needs_facts(self):
        p=e.plan({'question':'课程总学时、实践学时、实践占比和考核方式是什么？','kb_ids':['demo'],'time_filter':{'start':'2025','end':'2025'}});f,c=e.facts(p);self.assertEqual(p['coverage'],3);self.assertEqual(c[0]['result'],37.5);self.assertEqual(p['route'],'ENHANCED')
    def test_04_invalid_claim(self):
        p=e.plan({'question':'课程总学时','kb_ids':['demo'],'time_filter':{'start':'2025','end':'2025'}});f,c=e.facts(p);self.assertTrue(e.validate('总学时为24学时 [E1]。',p,f,c)['issues']);self.assertTrue(e.validate('总学时为32学时 [E99]。',p,f,c)['issues'])
    def test_05_import_duplicate_delete(self):
        params={'kb':'main','date':'2025-08-01','synthetic':'true'};files={'files':('new.txt','新增合成课程：总学时为48学时。'.encode(),'text/plain')};r=self.client.post('/api/documents/import',data=params,files=files).json()['results'][0];self.assertNotIn('error',r);did=r['id'];self.assertTrue(self.client.post('/api/documents/import',data=params,files=files).json()['results'][0]['duplicate']);b={'question':'总学时','kb_ids':['main'],'time_filter':{'start':'2025-01-01','end':'2025-12-31'}};self.assertTrue(self.client.post('/api/search',json=b).json()['results']);self.assertEqual(self.client.delete('/api/documents/'+did).status_code,200);self.assertFalse(self.client.post('/api/search',json=b).json()['results'])
    def test_06_invalid_upload(self):
        r=self.client.post('/api/documents/import',data={'kb':'main'},files={'files':('x.txt',b'abc','text/plain')}).json()['results'][0];self.assertIn('error',r)
    def test_07_no_evidence_stream(self):
        r=self.client.post('/api/chat',json={'question':'课程总学时','kb_ids':['demo'],'time_filter':{'start':'2010','end':'2010'}});events=[json.loads(x[6:]) for x in r.text.splitlines() if x.startswith('data: ')];self.assertEqual(events[-1]['event'],'done');self.assertEqual(events[-1]['pack']['route'],'NO_EVIDENCE');self.assertIsNone(events[-1]['model'])
    def test_08_model_unavailable(self):
        if self.client.get('/api/health').json()['model_ready']:self.skipTest('Local model service available; use actual model benchmark instead')
        r=self.client.post('/api/chat',json={'question':'2025年课程总学时','kb_ids':['demo'],'time_filter':{'start':'2025','end':'2025'}});events=[json.loads(x[6:]) for x in r.text.splitlines() if x.startswith('data: ')];self.assertEqual(events[-1]['event'],'done');self.assertTrue(any(n['code']=='excerpt' and '未调用大模型' in n['detail'] for n in events[-1]['answer_notices']));self.assertIsNone(events[-1]['model']);self.assertFalse(any(x['event']=='delta' for x in events))
    def test_09_snapshot_and_preview(self):
        d=self.client.get('/api/documents').json()[0];self.assertTrue(self.client.get('/api/documents/'+d['id']+'/preview').json());self.assertEqual(self.client.get('/api/backup').status_code,200)
    def test_10_scope_unknown_date(self):
        d=e.add_doc('unknown.txt','合成教学目标为辨析资料。'.encode(),synthetic=True);_,rows=e.scope_rows({'kb_ids':['main'],'time_filter':{'start':'2025','end':'2025'}});self.assertFalse(any(x['doc']==d['id'] for x in rows))
    def test_11_reject_reversed_dates(self):
        r=self.client.post('/api/search',json={'question':'课程','time_filter':{'start':'2026','end':'2025'}});self.assertEqual(r.status_code,400)
    def test_12_document_task(self):
        ds=self.client.get('/api/documents').json()[:2];p=e.plan({'question':'总结资料','doc_ids':[d['id'] for d in ds],'document_task':True});self.assertEqual(len(set(d['doc'] for d in p['evidence'])),2)
    def test_13_origin_guard(self):self.assertEqual(self.client.get('/api/health',headers={'origin':'https://example.com'}).status_code,403)
    def test_14_cross_year(self):
        p=e.plan({'question':'对比2022年和2025年课程总学时和考核方式','kb_ids':['demo']});self.assertEqual(p['coverage'],4);self.assertEqual({d['start'][:4] for d in p['evidence']},{'2022','2025'})
    def test_15_metadata_update(self):
        d=e.add_doc('metadata.txt','课程教学目标为资料核验。'.encode(),synthetic=True);r=self.client.patch('/api/documents/'+d['id']+'/metadata',json={'date':'2024','synthetic':True,'source':'合成','license':'演示'});self.assertEqual(r.status_code,200);_,rows=e.scope_rows({'kb_ids':['main'],'time_filter':{'start':'2024','end':'2024'}});self.assertTrue(any(x['doc']==d['id'] for x in rows))
    def test_16_explicit_scope_conflict(self):
        r=self.client.post('/api/search',json={'question':'2025年课程总学时','time_filter':{'start':'2022','end':'2022'}});self.assertEqual(r.status_code,400)
if __name__=='__main__':unittest.main(verbosity=2)
