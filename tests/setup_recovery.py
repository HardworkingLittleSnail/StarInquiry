"""Deterministic fault injection against real downloader, no remote network or model weights."""
import sys,tempfile,unittest,hashlib,threading,os,json,urllib.error
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import setup_models as m
import install_dependencies as dep
DATA=(b'abcdefgh12345678'*(196608)) # 3 MiB
DIG=hashlib.sha256(DATA).hexdigest()
class Handler(BaseHTTPRequestHandler):
    hits=[]
    def log_message(self,*a):pass
    def do_GET(self):
        self.hits.append((self.path,self.headers.get('Range')))
        if self.path=='/404':self.send_error(404);return
        if self.path=='/html':
            self.send_response(200);self.send_header('Content-Type','text/html');self.end_headers();self.wfile.write(b'<html>bad</html>');return
        data=DATA if self.path!='/corrupt' else b'x'*len(DATA);n=0;ran=self.headers.get('Range')
        if ran and self.path!='/ignore':n=int(ran.split('=')[1].split('-')[0]);self.send_response(206);self.send_header('Content-Range',f'bytes {n}-{len(data)-1}/{len(data)}')
        else:self.send_response(200)
        self.send_header('Content-Length',str(len(data)-n));self.end_headers()
        if self.path=='/break' and not ran:self.wfile.write(data[:2*1024*1024]);self.wfile.flush();self.close_connection=True;return
        self.wfile.write(data[n:])
class Recovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=cls.server.serve_forever,daemon=True).start();cls.url='http://127.0.0.1:'+str(cls.server.server_port)
    @classmethod
    def tearDownClass(cls):cls.server.shutdown();cls.server.server_close()
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.path=self.root/'file.bin';Handler.hits.clear()
        self.patches=[patch.object(m,'LOG',self.root/'setup.log'),patch.object(m,'routes',lambda u:[(u,True)]),patch.object(m.time,'sleep',lambda n:None)]
        for p in self.patches:p.start()
    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        self.tmp.cleanup()
    def download(self,*suffix):return m.download([self.url+s for s in suffix],self.path,DIG,len(DATA),'bin')
    def partial(self):
        p=self.path.with_suffix('.bin.part');p.write_bytes(DATA[:1024*1024]);m.atomic_json(p.with_suffix('.part.json'),{'sha256':DIG,'size':len(DATA),'urls':[]})
    def test_resume_after_disconnect(self):
        self.assertEqual(self.download('/break'),DIG);self.assertTrue(any(r for _,r in Handler.hits));self.assertEqual(self.path.read_bytes(),DATA)
    def test_existing_partial(self):
        self.partial();self.download('/ok');self.assertEqual(Handler.hits[0][1],'bytes=1048576-')
    def test_range_ignored(self):
        self.partial();self.download('/ignore');self.assertEqual(self.path.read_bytes(),DATA)
    def test_404_fallback(self):
        self.download('/404','/ok');self.assertIn(('/404',None),Handler.hits)
    def test_html_fallback(self):self.download('/html','/ok');self.assertEqual(self.path.read_bytes(),DATA)
    def test_checksum_retry(self):self.download('/corrupt','/ok');self.assertEqual(self.path.read_bytes(),DATA)
    def test_existing_corrupt_quarantine(self):
        self.path.write_bytes(b'corrupt');self.download('/ok');self.assertEqual(len(list(self.root.glob('*.invalid-*'))),1)
    def test_verified_reuse(self):
        self.path.write_bytes(DATA);self.download('/ok');self.assertEqual(Handler.hits,[])
    def test_disk_shortage(self):
        self.partial();with_patch=patch.object(m.shutil,'disk_usage',return_value=type('Disk',(),{'free':0})())
        with with_patch:
            with self.assertRaises(m.SetupError) as cm:self.download('/ok')
        self.assertEqual(cm.exception.kind,'disk');self.assertTrue(self.path.with_suffix('.bin.part').exists())
    def test_http_categories(self):
        for status,category in [(403,'forbidden'),(404,'missing'),(416,'range'),(429,'rate_limit'),(503,'server'),(407,'proxy')]:self.assertEqual(m.classify(urllib.error.HTTPError('http://test',status,'',{},None)),category)
    def test_pip_categories(self):
        for message,category in [('ProxyError No matching distribution','proxy'),('No matching distribution','resolver'),('No space left on device','disk'),('CERTIFICATE_VERIFY_FAILED','tls'),('WinError 32','locked'),('invalid wheel','corrupt')]:self.assertEqual(dep.classify_pip(message),category)
    def test_pip_local_network_paths(self):
        with patch.dict(os.environ,{'HTTP_PROXY':'http://localhost:1234','PIP_INDEX_URL':'https://example.invalid'}):
            self.assertNotIn('HTTP_PROXY',dep.clean_env(True));self.assertNotIn('PIP_INDEX_URL',dep.clean_env(True));self.assertIn('HTTP_PROXY',dep.clean_env(False))
if __name__=='__main__':unittest.main(verbosity=2)
