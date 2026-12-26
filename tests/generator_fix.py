import sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import setup_models as m
class Fix(unittest.TestCase):
    def test_verified_remote_names_and_metadata_independence(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with patch.object(m,'ROOT',root),patch.object(m,'MAN',root/'models'/'manifest.json'),patch.object(m,'download',side_effect=lambda urls,path,digest,size,kind:digest) as dl,patch.object(m,'remote_json',side_effect=AssertionError('metadata API must not be called')):
                for q in ('q4','q5'):
                    manifest={};m.install_generator(q,manifest)
                    urls,path,digest,size,kind=dl.call_args.args
                    name,expected_size,expected_hash,local=m.GENERATOR_FILES[q]
                    self.assertTrue(all(u.endswith('/'+name) for u in urls));self.assertTrue(name.startswith('Qwen_Qwen3-'))
                    self.assertEqual((digest,size,kind),(expected_hash,expected_size,'gguf'));self.assertEqual(path.name,local)
                    self.assertEqual(manifest['models/'+local]['sha256'],digest)
    def test_q4_pointer(self):
        self.assertEqual(m.GENERATOR_FILES['q4'][1:3],(2497280736,'2fde00ce69dd4899c70d020845e2638353015bba0fdf161b3eb965f2bca4464e'))
if __name__=='__main__':unittest.main(verbosity=2)
