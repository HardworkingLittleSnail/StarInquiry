import json, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
TMP=tempfile.TemporaryDirectory();os.environ['STAR_DATA']=TMP.name
from fastapi.testclient import TestClient
from app import main,engine as e
class Workspace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c=TestClient(main.app);cls.c.__enter__();cls.docs=cls.c.get('/api/documents').json();cls.doc=next(x for x in cls.docs if x['synthetic'])
    @classmethod
    def tearDownClass(cls):cls.c.__exit__(None,None,None);TMP.cleanup()
    def test_overview_all_sections(self):
        text='第一节\n'+('这是第一节的教学材料，阐述国防教育的基本概念。\n'*70)+'\n第二节\n'+('这是第二节的教学资料，介绍公开知识的学习方法。\n'*80)
        id=e.add_doc('长篇资料.txt',text.encode(),synthetic=True)['id'];r=self.c.post('/api/workspace/overview',json={'doc_ids':[id],'focus':'学习'});self.assertEqual(r.status_code,200);d=r.json()['documents'][0];self.assertGreater(d['chunks'],1);self.assertEqual(sum(x['count'] for x in d['sections']),d['chunks']);self.assertEqual(d['chunks'],len(self.c.get('/api/documents/'+id+'/preview').json()))
    def test_comparison(self):
        a=e.add_doc('A.txt','此处是一句共有的教学说明文字。此处是第一份独有的教学说明文字。'.encode(),synthetic=True)['id'];b=e.add_doc('B.txt','此处是一句共有的教学说明文字。此处是第二份独有的教学说明文字。'.encode(),synthetic=True)['id'];r=self.c.post('/api/workspace/overview',json={'doc_ids':[a,b]}).json();self.assertEqual(r['comparison']['common'],1);self.assertEqual(r['comparison']['only_a'],1);self.assertEqual(r['comparison']['only_b'],1)
    def test_invalid_overview(self):
        for ids in ([],[self.doc['id']]*2,[1],['missing'],[{}]):self.assertIn(self.c.post('/api/workspace/overview',json={'doc_ids':ids}).status_code,(400,404))
    def test_practice_source(self):
        id=e.add_doc('学习.txt','本课程合成示例教学方案规定总学时为32学时，并采用过程性评价。'.encode(),synthetic=True)['id'];r=self.c.get('/api/workspace/practice/'+id).json();card=r['cards'][0];self.assertEqual(card['answer'],'32学时');self.assertIn('____',card['prompt']);self.assertIn(card['answer'],card['excerpt']);self.assertTrue(card['chunk'])
    def test_review_persistence(self):
        id=e.add_doc('学习记录.txt','本课程示例在2025年开展了公开教学活动。'.encode(),synthetic=True)['id'];card=self.c.get('/api/workspace/practice/'+id).json()['cards'][0];body={'doc':id,'card':card['id'],'status':'again'};self.assertEqual(self.c.post('/api/workspace/review',json=body).status_code,200);body['status']='known';self.assertEqual(self.c.post('/api/workspace/review',json=body).status_code,200);saved=self.c.get('/api/workspace/practice/'+id).json()['cards'][0]['review'];self.assertEqual(saved['attempts'],2);self.assertEqual(saved['status'],'known');self.assertEqual(self.c.delete('/api/documents/'+id).status_code,200);self.assertEqual(self.c.post('/api/workspace/review',json=body).status_code,404)
    def test_review_invalid(self):
        self.assertEqual(self.c.post('/api/workspace/review',json={'doc':self.doc['id'],'card':'invented','status':'known'}).status_code,404);self.assertEqual(self.c.post('/api/workspace/review',json={'doc':self.doc['id'],'card':'x','status':'bad'}).status_code,400)
    def test_search_bounds(self):
        r=self.c.post('/api/search',json={'question':'国防教育','limit':60,'retrieval':'keyword'});self.assertEqual(r.status_code,200);self.assertLessEqual(len(r.json()['results']),60);self.assertTrue(all(not x['synthetic'] for x in r.json()['results']));self.assertEqual(self.c.post('/api/search',json={'question':'教育','limit':61}).status_code,400)
    def test_diagnostics(self):
        r=self.c.get('/api/system/diagnostics').json();self.assertTrue(r['database_ok']);self.assertEqual(r['foreign_key_issues'],0);self.assertEqual(r['missing_originals'],0);self.assertEqual(r['fts_rows'],r['chunks'])
    def test_diagnostics_missing(self):
        id=e.add_doc('缺失检测.txt','合成测试资料的内容用于校验原文件。'.encode(),synthetic=True)['id'];d,_=__import__('app.workspace',fromlist=['document']).document(id);path=e.DATA/'originals'/d['path'];raw=path.read_bytes();path.unlink()
        try:self.assertEqual(self.c.get('/api/system/diagnostics').json()['missing_originals'],1)
        finally:path.write_bytes(raw)
    def test_move_document_duplicate_protected(self):
        raw='合成测试资料，验证知识库移动后的范围筛选与原文保留。'.encode()
        a=e.add_doc('移动.txt',raw,kb='demo',synthetic=True)['id']
        b=e.add_doc('移动.txt',raw,kb='main',synthetic=True)['id']
        payload={'kb':'main','synthetic':True,'date':'2025'}
        self.assertEqual(self.c.patch('/api/documents/'+a+'/metadata',json=payload).status_code,409)
        self.c.delete('/api/documents/'+b)
        self.assertEqual(self.c.patch('/api/documents/'+a+'/metadata',json=payload).status_code,200)
        self.assertTrue(self.c.get('/api/documents/'+a+'/preview').json())
        self.assertEqual(next(d for d in self.c.get('/api/documents').json() if d['id']==a)['kb'],'main')
    def test_backup_contains_database(self):
        import io,zipfile
        r=self.c.get('/api/backup');self.assertEqual(r.status_code,200)
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            self.assertIsNone(z.testzip());self.assertIn('knowledge.sqlite3',z.namelist());self.assertTrue(any(x.startswith('originals/') for x in z.namelist()))
if __name__=='__main__':unittest.main(verbosity=2)
