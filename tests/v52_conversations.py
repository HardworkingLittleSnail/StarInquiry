"""API integration without generator; real DB and retrieval, no fabricated model outputs."""
import os, tempfile, unittest, json, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
tmp=tempfile.TemporaryDirectory();os.environ['STAR_DATA']=tmp.name
from fastapi.testclient import TestClient
from app.main import app,conversation_context
from app import engine as e
class Conversations(unittest.TestCase):
 def test_persist_isolate_and_delete(self):
  with TestClient(app) as c:
   self.assertEqual(c.get('/api/health').json()['release'],'5.7.0')
   a=c.post('/api/conversations',json={'title':'年度问题'}).json()['id'];b=c.post('/api/conversations',json={'title':'独立会话'}).json()['id']
   def ask(q,id):
    r=c.post('/api/chat',json={'question':q,'conversation_id':id,'answer_mode':'strict'});self.assertEqual(r.status_code,200,r.text)
    events=[json.loads(x[6:]) for x in r.text.splitlines() if x.startswith('data: ')];self.assertTrue(any(x['event']=='done' for x in events),events[-1]);return events[-1]
   first=ask('2025年发生了什么？',a);second=ask('2026年发生了什么？',a);self.assertTrue(first['pack']['evidence']);self.assertTrue(second['pack']['evidence']);self.assertEqual(len(c.get('/api/conversations/'+a).json()['turns']),2);self.assertEqual(c.get('/api/conversations/'+b).json()['turns'],[])
   q={'conversation_id':a,'question':'其中有哪些活动？'};conversation_context(q);self.assertIn('2026年',q['prior_question']);self.assertIn('2025年',q['_dialogue_questions']); third=ask('其中有哪些国防教育活动？',a); self.assertTrue(third['pack']['evidence']);self.assertEqual(third['pack']['time_filter']['start'],'2026');self.assertTrue(all(x['event_start'].startswith('2026') for x in third['pack']['evidence']));self.assertEqual(len(c.get('/api/conversations/'+a).json()['turns']),3)
   q={'conversation_id':a,'question':'2024年发生了什么？'};conversation_context(q);self.assertNotIn('prior_question',q)
   q={'conversation_id':b,'question':'其中有哪些？'};conversation_context(q);self.assertNotIn('prior_question',q)
   self.assertEqual(c.patch('/api/conversations/'+a,json={'title':'改名'}).status_code,200);self.assertEqual(c.get('/api/conversations/'+a).json()['title'],'改名');self.assertEqual(c.delete('/api/conversations/'+a).status_code,200);self.assertEqual(c.get('/api/conversations/'+a).status_code,404);self.assertEqual(c.get('/api/history').json(),[]);self.assertEqual(c.get('/api/conversations/'+b).status_code,200)
   self.assertEqual(c.post('/api/chat',json={'question':'测试','conversation_id':'bad'}).status_code,400)
if __name__=='__main__':unittest.main(verbosity=2)
