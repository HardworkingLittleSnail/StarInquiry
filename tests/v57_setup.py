"""Offline setup orchestration tests. No real GPU or large weights required."""
import os,sys,tempfile,unittest,json,threading,urllib.request,zipfile
from pathlib import Path
from unittest.mock import patch,Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import setup_profiles as p, setup_models as sm, setup_wizard as w
WIN=dict(os='Windows',arch='AMD64',python='3.12.8',ram=16,available=10,disk=50,threads=8,gpus=[dict(name='Test NVIDIA',vram=8,free=7,driver='560.0')],adapters=['Test NVIDIA'])
class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);(self.root/'data').mkdir();(self.root/'models').mkdir();(self.root/'runtime').mkdir();self.patchers=[patch.object(p,'ROOT',self.root),patch.object(p,'PROFILE',self.root/'data/profile.json'),patch.object(sm,'MAN',self.root/'models/manifest.json'),patch.object(sm,'STATUS',self.root/'data/setup-status.json'),patch.object(sm,'LOG',self.root/'data/setup-models.log'),patch.object(w,'ROOT',self.root),patch.object(w,'STATUS',self.root/'data/wizard-status.json'),patch.object(w,'LOG',self.root/'data/wizard-install.log'),patch.object(w,'H',WIN.copy()),patch.object(w,'STATE',dict(phase='running',warnings=[]))];[x.start() for x in self.patchers]
    def tearDown(self):
        for x in reversed(self.patchers):x.stop()
        self.tmp.cleanup()
    def choice(self,b='cpu',fallback=True,semantic=False):return dict(model='4b-q4',backend=b,fallback=fallback,semantic=semantic)
    def test_model_catalog_exact(self):
        self.assertEqual(len(p.MODELS),4);self.assertEqual(p.MODELS['8b-q4']['size'],5027784224);self.assertEqual(p.MODELS['1.7b-q4']['size'],1282439584)
        for m in p.MODELS.values():self.assertEqual(len(m['sha']),64);self.assertTrue(m['file'].startswith('Qwen_'))
    def test_cpu_profile(self):self.assertEqual(p.validate(self.choice(),WIN)['backend'],'cpu')
    def test_unavailable_gpu(self):
        with self.assertRaisesRegex(ValueError,'NVIDIA'):p.validate(self.choice('cuda'),dict(WIN,gpus=[]))
    def test_insufficient_ram(self):
        with self.assertRaisesRegex(ValueError,'内存'):p.validate(dict(self.choice(),model='8b-q4'),dict(WIN,ram=8))
    def test_insufficient_disk(self):
        with self.assertRaisesRegex(ValueError,'磁盘'):p.validate(self.choice(),dict(WIN,disk=1))
    def test_insufficient_vram(self):
        with self.assertRaisesRegex(ValueError,'显存'):p.validate(self.choice('cuda'),dict(WIN,gpus=[dict(vram=2)]))
    def test_bad_choice(self):
        with self.assertRaises(ValueError):p.validate(dict(self.choice(),model='../../bad'),WIN)
    def test_selected_model_download(self):
        m=p.MODELS['8b-q4'];manifest={}
        with patch.object(sm,'download',return_value=m['sha']) as down:p.install_model('8b-q4',manifest)
        self.assertTrue(down.call_args.args[0][0].endswith(m['file']));self.assertEqual(down.call_args.args[2],m['sha']);self.assertIn('models/'+m['local'],manifest)
    def test_cpu_gpu_commands(self):
        for b,n in [('cpu','0'),('cuda','16'),('vulkan','16')]:
            c=p.command(Path('server.exe'),Path('model.gguf'),b,4,layers=16);self.assertEqual(c[c.index('-ngl')+1],n)
    def test_safe_zip(self):
        z=self.root/'bad.zip';stage=self.root/'runtime'
        with zipfile.ZipFile(z,'w') as f:f.writestr('../escaped.txt','bad')
        with self.assertRaises(sm.SetupError):p.safe_extract(z,stage)
    def worker(self,b,fallback,smoke,semantic=False):
        model=self.root/'models/stable-4b-q4.gguf';exe=self.root/'runtime/llama-server.exe';calls=[]
        def run(ex,mo,backend,threads,layers):calls.append((backend,layers));return smoke(backend,layers)
        with patch.object(w.subprocess,'call',return_value=0),patch.object(p,'install_model',return_value=model),patch.object(p,'install_runtime',return_value=exe),patch.object(p,'smoke',side_effect=run),patch.object(sm,'hf',side_effect=sm.SetupError('network','offline')):w.install_worker(self.choice(b,fallback,semantic))
        return calls,sm.load_json(p.PROFILE),sm.load_json(w.STATUS)
    def test_gpu_partial_layers_recover(self):
        def smoke(b,n):
            if n==99:raise sm.SetupError('runtime','out of memory')
        calls,profile,status=self.worker('cuda',True,smoke);self.assertEqual(calls,[('cuda',99),('cuda',16)]);self.assertEqual(profile['layers'],16);self.assertEqual(profile['actual_backend'],'cuda');self.assertEqual(status['phase'],'ready')
    def test_explicit_fallback(self):
        def smoke(b,n):
            if b!='cpu':raise sm.SetupError('runtime','driver')
        calls,profile,status=self.worker('cuda',True,smoke);self.assertEqual(profile['actual_backend'],'cpu');self.assertEqual(profile['model'],'4b-q4');self.assertEqual(calls[-1],('cpu',0));self.assertTrue(status['warnings'])
    def test_fallback_disabled(self):
        def smoke(b,n):raise sm.SetupError('runtime','driver')
        calls,profile,status=self.worker('cuda',False,smoke);self.assertFalse(profile);self.assertEqual(status['phase'],'failed');self.assertTrue(all(x[0]=='cuda' for x in calls))
    def test_optional_semantic_failure(self):
        calls,profile,status=self.worker('cpu',False,lambda b,n:None,True);self.assertEqual(status['phase'],'ready');self.assertTrue(status['warnings']);self.assertEqual(sm.load_json(sm.STATUS)['state'],'partial')
    def test_missing_vc_repair_with_consent(self):
        model=self.root/'models/stable-4b-q4.gguf';exe=self.root/'runtime/llama-server.exe'
        with patch.object(w.subprocess,'call',return_value=0),patch.object(p,'install_model',return_value=model),patch.object(p,'install_runtime',side_effect=[sm.SetupError('runtime','DLL missing'),exe]),patch.object(p,'vc_runtime_missing',return_value=True),patch.object(p,'repair_vc_runtime') as repair,patch.object(p,'smoke',return_value=None):w.install_worker(dict(self.choice(),vc_repair=True))
        repair.assert_called_once();self.assertTrue(sm.load_json(p.PROFILE)['verified'])
    def test_core_failure_no_success(self):
        with patch.object(w.subprocess,'call',return_value=1):w.install_worker(self.choice())
        self.assertFalse(p.PROFILE.exists());self.assertEqual(sm.load_json(w.STATUS)['phase'],'failed')
    def test_failed_probe_preserves_old_profile(self):
        sm.atomic_json(p.PROFILE,{'model':'1.7b-q4','verified':True})
        def smoke(b,n):raise sm.SetupError('runtime','bad')
        _,profile,status=self.worker('cpu',False,smoke);self.assertEqual(profile['model'],'1.7b-q4');self.assertEqual(status['phase'],'failed')
if __name__=='__main__':unittest.main(verbosity=2)
