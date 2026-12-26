"""Resumable, integrity-checked component installer. No TLS bypass or global proxy edits."""
import argparse, hashlib, json, os, platform, re, shutil, socket, ssl, subprocess, sys, time, urllib.error, urllib.parse, urllib.request, zipfile, tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; MAN=ROOT/'models'/'manifest.json'; LOG=ROOT/'data'/'setup-models.log'; STATUS=ROOT/'data'/'setup-status.json'
HF='https://huggingface.co'; MIRROR='https://hf-mirror.com'; REPO='bartowski/Qwen_Qwen3-4B-Instruct-2507-GGUF'
# Verified Hugging Face raw LFS pointers (2026-12-17). The SHA256, not a mirror's
# response, determines the accepted bytes; independent of API availability.
GENERATOR_FILES={
 'q4':('Qwen_Qwen3-4B-Instruct-2507-Q4_K_M.gguf',2497280736,'2fde00ce69dd4899c70d020845e2638353015bba0fdf161b3eb965f2bca4464e','stable-4b-q4.gguf'),
 'q5':('Qwen_Qwen3-4B-Instruct-2507-Q5_K_M.gguf',2889513696,'66713ce35a58a82fe87642d4ec13425bf9b9a46800fff5c49a665ef5701439dc','stable-4b.gguf'),
}

def install_generator(q,manifest):
    filename,size,digest,local=GENERATOR_FILES[q];dest=ROOT/'models'/local
    urls=[f'{host}/{REPO}/resolve/main/{filename}' for host in (HF,MIRROR)]
    urls.append(f'https://modelscope.cn/models/{REPO}/resolve/master/{filename}')
    # A browser-downloaded model is accepted only if it matches the known hash.
    manual=ROOT/'models'/filename
    if not verify(dest,digest,size,'gguf') and verify(manual,digest,size,'gguf'):
        if dest.exists():dest.replace(dest.with_name(dest.name+'.invalid-'+str(time.time_ns())))
        manual.replace(dest)
    actual=download(urls,dest,digest,size,'gguf')
    manifest[dest.relative_to(ROOT).as_posix()]={'repo':REPO,'filename':filename,'sha256':actual,'size':size,'upstream_sha256':digest,'url':urls[0]}
    atomic_json(MAN,manifest)

class SetupError(Exception):
    def __init__(self,kind,message):super().__init__(message);self.kind=kind

def log(msg):
    msg=str(msg);print(msg,flush=True);LOG.parent.mkdir(parents=True,exist_ok=True)
    with LOG.open('a',encoding='utf-8') as f:f.write(time.strftime('%Y-%m-%d %H:%M:%S')+' '+msg+'\n')
def atomic_json(path,data):
    path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding='utf-8');tmp.replace(path)
def load_json(p):
    try:return json.loads(p.read_text(encoding='utf-8'))
    except (OSError,ValueError):return {}
def classify(e):
    if isinstance(e,SetupError):return e.kind
    if isinstance(e,urllib.error.HTTPError):return {401:'authentication',403:'forbidden',404:'missing',416:'range',429:'rate_limit',407:'proxy'}.get(e.code,'server' if e.code>=500 else 'http')
    if isinstance(e,urllib.error.URLError):return classify(e.reason)
    if isinstance(e,(ssl.SSLError,ssl.CertificateError)):return 'tls'
    if isinstance(e,socket.gaierror):return 'dns'
    if isinstance(e,(TimeoutError,socket.timeout)):return 'timeout'
    if isinstance(e,PermissionError):return 'permission'
    if isinstance(e,OSError) and getattr(e,'errno',None)==28:return 'disk'
    if isinstance(e,(ConnectionError,OSError)):return 'network'
    return 'invalid_response'
def opener(direct=False):return urllib.request.build_opener(urllib.request.ProxyHandler({})) if direct else urllib.request.build_opener()
def routes(url):
    if os.getenv('STAR_KEEP_PROXY')=='1':return [(url,False)]
    return [(url,False),(url,True)]
def request(url,direct=False,headers=None,method='GET'):
    h={'User-Agent':'StarInquiry-Setup/4.0','Accept-Encoding':'identity'};h.update(headers or {})
    return opener(direct).open(urllib.request.Request(url,headers=h,method=method),timeout=25)
def remote_json(urls):
    errors=[]
    for url in urls:
        for u,direct in routes(url):
            try:
                with request(u,direct) as r:return json.load(r)
            except Exception as e:
                kind=classify(e);errors.append(kind);log(f'Metadata {kind}: {urllib.parse.urlsplit(u).netloc} ({"direct" if direct else "configured"})')
                if kind=='rate_limit':time.sleep(2)
    raise SetupError('metadata','Metadata unavailable: '+','.join(errors))
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        while b:=f.read(4*1024**2):h.update(b)
    return h.hexdigest()
def verify(p,expected,size,kind):
    if not p.is_file() or p.stat().st_size==0:return False
    if size and p.stat().st_size!=size:return False
    if expected and sha(p)!=expected:return False
    if kind=='gguf':
        with p.open('rb') as f:return f.read(4)==b'GGUF' and p.stat().st_size>100*1024**2
    if kind=='zip':return zipfile.is_zipfile(p)
    if kind=='json':
        try:return isinstance(json.loads(p.read_text(encoding='utf-8')),dict)
        except (OSError,ValueError):return False
    if kind=='onnx':return p.stat().st_size>100000 and bool(expected)
    return True

def download(urls,path,expected,size,kind):
    path.parent.mkdir(parents=True,exist_ok=True);part=path.with_suffix(path.suffix+'.part');meta=part.with_suffix(part.suffix+'.json');identity={'sha256':expected,'size':size,'urls':urls if not expected else []}
    if verify(path,expected,size,kind):log('Reuse '+path.name);return sha(path)
    if path.exists():
        bad=path.with_name(path.name+'.invalid-'+str(time.time_ns()));path.replace(bad);log('Invalid file quarantined: '+bad.name)
    if part.exists() and load_json(meta)!=identity:part.unlink();log('Reset partial: upstream identity changed')
    atomic_json(meta,identity)
    errors=[]
    for url in urls:
        for u,direct in routes(url):
            for attempt in range(2):
                try:
                    if size and part.exists() and part.stat().st_size>size:part.unlink()
                    n=part.stat().st_size if part.exists() else 0
                    if size and n==size:
                        if verify(part,expected,size,kind):part.replace(path);meta.unlink(missing_ok=True);return sha(path)
                        part.unlink();n=0
                    required=(size-n if size else 256*1024**2)+128*1024**2
                    if shutil.disk_usage(path.parent).free<required:raise SetupError('disk','Not enough free disk; free space and retry. Partial retained.')
                    log(f'Download {path.name} via {urllib.parse.urlsplit(u).netloc} / {"direct" if direct else "configured"}, resume {n//2**20} MiB')
                    with request(u,direct,{'Range':f'bytes={n}-'} if n else {}) as r:
                        status=getattr(r,'status',200);length=int(r.headers.get('Content-Length') or 0)
                        if n and status==206:
                            cr=r.headers.get('Content-Range','');match=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+|\*)',cr)
                            if not match or int(match[1])!=n or (size and match[3]!='*' and int(match[3])!=size):raise SetupError('range','Invalid Content-Range')
                            mode='ab'
                        elif status==200:mode='wb';n=0
                        elif status==206 and not n and r.headers.get('Content-Range','').startswith('bytes 0-'):mode='wb'
                        else:raise SetupError('range','Unexpected response status')
                        if 'text/html' in r.headers.get('Content-Type','').lower():raise SetupError('invalid_response','HTML returned instead of model')
                        start=n;mark=n//(64*2**20);last=time.monotonic()
                        with part.open(mode) as f:
                            while chunk:=r.read(1024*1024):
                                f.write(chunk);n+=len(chunk)
                                if n//(64*2**20)>mark and shutil.disk_usage(path.parent).free<128*2**20:raise SetupError('disk','Disk running low; partial retained')
                                if size and n>size:raise SetupError('integrity','Downloaded more bytes than expected')
                                if n//(64*2**20)>mark or time.monotonic()-last>12:
                                    log(f'  {n/2**20:.0f} MiB'+(f' / {size/2**20:.0f} MiB' if size else ''));mark=n//(64*2**20);last=time.monotonic()
                        if length and n-start!=length:raise SetupError('network','Response interrupted; resume next attempt')
                    if size and n<size:raise SetupError('network','Incomplete file; resume next attempt')
                    if not verify(part,expected,size,kind):part.unlink(missing_ok=True);raise SetupError('integrity','Checksum or file format mismatch; restarting from clean file')
                    digest=sha(part);part.replace(path);meta.unlink(missing_ok=True);log('Verified '+path.name);return digest
                except Exception as e:
                    code=classify(e);errors.append(code);log(f'{path.name}: {code}: {str(e)[:160].split("?")[0]}')
                    if code in ('disk','permission'):raise
                    if code in ('range','integrity'):part.unlink(missing_ok=True)
                    if code=='rate_limit':time.sleep(3)
                    if code in ('authentication','forbidden','missing','tls','dns','invalid_response'):break
                    time.sleep(1+attempt)
    raise SetupError('download',path.name+' failed: '+', '.join(errors)+'; partial retained when safe')

def hf(repo,filename,dest,manifest,kind):
    key=dest.relative_to(ROOT).as_posix();old=manifest.get(key,{})
    if old.get('repo')==repo and old.get('filename')==filename and verify(dest,old.get('sha256'),old.get('size'),kind):log('Reuse '+dest.name);return
    cache=ROOT/'models'/'metadata'/ (hashlib.sha256(repo.encode()).hexdigest()+'.json')
    meta=load_json(cache)
    def entry(m):return next((s for s in m.get('siblings',[]) if s.get('rfilename')==filename),None)
    if not entry(meta):
        meta=remote_json([f'{HF}/api/models/{repo}?blobs=true',f'{MIRROR}/api/models/{repo}?blobs=true']);atomic_json(cache,meta)
    e=entry(meta)
    if not e:raise SetupError('missing',repo+'/'+filename)
    rev=meta.get('sha');expected=(e.get('lfs') or {}).get('sha256');size=e.get('size') or (e.get('lfs') or {}).get('size')
    if not rev or not size:raise SetupError('metadata','Missing revision or size for '+filename)
    if kind in ('gguf','onnx') and not expected:raise SetupError('metadata','Missing upstream SHA256 for '+filename)
    urls=[f'{host}/{repo}/resolve/{rev}/{filename}' for host in (HF,MIRROR)]
    # ModelScope mirror may not carry every repository; only accept exact upstream SHA256.
    if expected:urls.append(f'https://modelscope.cn/models/{repo}/resolve/master/{filename}')
    # Small Git blobs do not expose LFS SHA256. Use upstream Git blob hash before accepting.
    digest=download(urls,dest,expected,size,kind)
    if not expected and e.get('blobId'):
        h=hashlib.sha1();h.update(f'blob {size}\0'.encode());h.update(dest.read_bytes())
        if h.hexdigest()!=e['blobId']:dest.unlink();raise SetupError('integrity','Git blob mismatch')
    manifest[key]={'repo':repo,'filename':filename,'revision':rev,'sha256':digest,'size':size,'upstream_sha256':expected,'url':urls[0]};atomic_json(MAN,manifest)

def check_runtime(exe):
    try:
        r=subprocess.run([str(exe),'--version'],cwd=exe.parent,capture_output=True,timeout=15);return r.returncode==0
    except (OSError,subprocess.TimeoutExpired):return False

def runtime(manifest):
    base=ROOT/'runtime';base.mkdir(exist_ok=True)
    name='llama-server.exe' if os.name=='nt' else 'llama-server'
    for exe in base.rglob(name):
        if check_runtime(exe):
            manifest['runtime_exe']=exe.relative_to(ROOT).as_posix();atomic_json(MAN,manifest);log('Runtime executable ready');return
    if os.name!='nt' or platform.machine().lower() not in ('amd64','x86_64'):raise SetupError('platform','Install llama-server manually for this OS/architecture')
    # Official release metadata only; never execute unsigned third-party mirror binaries.
    try:rel=remote_json(['https://api.github.com/repos/ggml-org/llama.cpp/releases/latest'])
    except SetupError:
        # Verified official release asset path; no third-party executable mirrors.
        tag='b13360';namezip=f'llama-{tag}-bin-win-cpu-x64.zip'
        rel={'tag_name':tag,'assets':[{'name':namezip,'browser_download_url':f'https://github.com/ggml-org/llama.cpp/releases/download/{tag}/{namezip}'}]}
        log('GitHub API unavailable; trying official pinned release b13360 (ZIP validation, no upstream SHA256 available).')
    assets=[a for a in rel.get('assets',[]) if a['name'].endswith('.zip') and ('win-cpu-x64' in a['name'] or 'win-avx2-x64' in a['name'])]
    if not assets:raise SetupError('missing','No official Windows CPU x64 asset found')
    for a in assets:
        p=base/a['name'];digest=a.get('digest') or '';expected=digest.split(':',1)[1] if digest.startswith('sha256:') else None
        try:
            actual=download([a['browser_download_url']],p,expected,a.get('size'),'zip')
            with tempfile.TemporaryDirectory(dir=base) as td:
                stage=Path(td)
                with zipfile.ZipFile(p) as z:
                    if sum(i.file_size for i in z.infolist())+128*2**20>shutil.disk_usage(base).free:raise SetupError('disk','Insufficient space to extract runtime')
                    for m in z.infolist():
                        if not (stage/m.filename).resolve().is_relative_to(stage.resolve()):raise SetupError('integrity','Unsafe archive path')
                    z.extractall(stage)
                exe=next(stage.rglob(name),None)
                if not exe or not check_runtime(exe):raise SetupError('runtime','Runtime cannot execute; CPU instruction set or missing VC++ runtime. Install Microsoft VC++ x64 redistributable or compatible official build.')
                dest=base/('cpu-'+rel['tag_name']);dest.mkdir(exist_ok=True);shutil.copytree(stage,dest,dirs_exist_ok=True)
            manifest['runtime']={'release':rel['tag_name'],'sha256':actual,'url':a['browser_download_url']};manifest['runtime_exe']=next(dest.rglob(name)).relative_to(ROOT).as_posix();atomic_json(MAN,manifest);p.unlink(missing_ok=True);return
        except SetupError as e:
            if e.kind in ('disk','permission'):raise
            log(str(e))
    raise SetupError('runtime','No usable official CPU runtime. See docs/INSTALL.md.')

def valid_manual_model(p):
    return verify(p,None,None,'gguf')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--semantic-only',action='store_true');parser.add_argument('--quality',choices=['q5','q4'],default='q5');parser.add_argument('--runtime-only',action='store_true');parser.add_argument('--generator-only',action='store_true');args=parser.parse_args()
    if sum((args.semantic_only,args.runtime_only,args.generator_only))>1:parser.error('Choose only one component mode')
    manifest=load_json(MAN);status=load_json(STATUS).get('components',{});atomic_json(STATUS,{'state':'running','components':status});attempted=[]
    def component(name,fn):
        attempted.append(name)
        try:fn();status[name]={'state':'ready'}
        except Exception as e:status[name]={'state':'failed','kind':classify(e),'message':str(e)[:300]};log(name+': '+str(e)[:300])
        atomic_json(STATUS,{'state':'running','components':status})
    if not args.semantic_only and not args.generator_only:component('runtime',lambda:runtime(manifest))
    if not args.runtime_only and not args.semantic_only:
        def generator():
            for q in ([args.quality] if args.quality=='q4' else ['q5','q4']):
                try:install_generator(q,manifest);return
                except Exception as ex:
                    log('Generation model '+q+' failed: '+str(ex)[:180]);last=ex
                    # Disk shortage can be resolved by smaller quantization, otherwise avoid
                    # repeatedly downloading GBs on a fully unavailable network.
                    if classify(ex) in ('metadata','permission'):break
            raise last
        # Preserve already installed verified Q4/Q5, avoid needless multi-GB download on retry.
        def generation():
            for name in ('stable-4b.gguf','stable-4b-q4.gguf'):
                p=ROOT/'models'/name;record=manifest.get('models/'+name,{})
                if record and verify(p,record.get('sha256'),record.get('size'),'gguf'):log('Verified existing generator: '+name);return
            generator()
        component('generator',generation)
    if not args.runtime_only and not args.generator_only:
        for name,repo in [('embedding','Xenova/bge-small-zh-v1.5'),('reranker','Xenova/bge-reranker-base')]:
            def semantic(name=name,repo=repo):
                hf(repo,'tokenizer.json',ROOT/'models'/name/'tokenizer.json',manifest,'json');hf(repo,'onnx/model_quantized.onnx',ROOT/'models'/name/'model.onnx',manifest,'onnx')
            component(name,semantic)
    ok=all(status.get(k,{}).get('state')=='ready' for k in attempted);full=all(status.get(k,{}).get('state')=='ready' for k in ('runtime','generator','embedding','reranker'));atomic_json(STATUS,{'state':'ready' if full else 'partial','components':status});log('Requested components ready' if ok else 'Partial setup. Retry via install-models.bat; see data/setup-models.log.');return 0 if ok else 1
if __name__=='__main__':
    try:sys.exit(main())
    except KeyboardInterrupt:log('Cancelled; resumable partials retained.');sys.exit(130)
