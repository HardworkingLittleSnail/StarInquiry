"""Local setup wizard; stdlib HTTP + isolated worker, no framework installation required."""
import json, os, secrets, subprocess, sys, threading, time, urllib.parse, webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
import setup_profiles as p
import setup_models as sm
ROOT=p.ROOT; STATUS=ROOT/'data'/'wizard-status.json'; LOG=ROOT/'data'/'wizard-install.log'; TOKEN=secrets.token_urlsafe(24)
STATE={'phase':'idle','step':'','message':'请选择安装配置','warnings':[]}; LOCK=threading.Lock(); SERVER=None; LAUNCH=False; H=None

def update(**kw):
    with LOCK:STATE.update(kw);sm.atomic_json(STATUS,STATE)

def status():
    with LOCK:r=dict(STATE)
    try:
        with LOG.open('rb') as f:f.seek(max(0,LOG.stat().st_size-20000));r['log']=f.read().decode('utf-8',errors='replace').splitlines()[-55:]
    except OSError:r['log']=[]
    return r

def install_worker(choice):
    warnings=[];config=dict(choice);manifest=sm.load_json(sm.MAN);model=None;exe=None;components=sm.load_json(sm.STATUS).get('components',{})
    # Individual phases are recoverable; every successful download is retained.
    def step(name,message):update(step=name,message=message,warnings=list(warnings))
    def dependencies(mode):
        rc=subprocess.call([sys.executable,'-u',str(ROOT/'scripts'/'install_dependencies.py'),mode],cwd=ROOT)
        if rc:raise sm.SetupError('dependencies',f'{mode} 依赖安装失败；查看 setup-dependencies.log')
    try:
        step('dependencies','安装并验证 Python 基础依赖');dependencies('core')
        step('model','下载所选模型并校验 SHA256');model=p.install_model(choice['model'],manifest);components['generator']={'state':'ready','model':model.name}
        threads=max(1,min(8,(H['threads'] or 4)-1))
        backend=choice['backend'];attempts=[backend]
        if backend=='cuda' and choice['fallback']:attempts.append('vulkan')
        if backend!='cpu' and choice['fallback']:attempts.append('cpu')
        last=None;chosen=None;vc_attempted=False
        for candidate in attempts:
            try:
                step('runtime','安装 / 检测 '+candidate.upper()+' 推理运行时')
                try:exe=p.install_runtime(candidate,manifest)
                except Exception:
                    if choice.get('vc_repair') and not vc_attempted and p.vc_runtime_missing():
                        vc_attempted=True;step('runtime','修复缺失的 Microsoft VC++ 运行库');p.repair_vc_runtime();exe=p.install_runtime(candidate,manifest)
                    else:raise
                for layers in ([0] if candidate=='cpu' else [99,16,8]):
                    try:
                        step('verify',f'实际加载模型并试推理 · {candidate.upper()} · GPU 层 {layers}');p.smoke(exe,model,candidate,threads,layers);chosen=(candidate,layers);break
                    except Exception as ex:
                        last=ex;sm.log(f'Probe {candidate}/{layers}: {ex}')
                        if candidate!='cpu':warnings.append(f'{candidate.upper()} {layers} 层试运行失败，尝试降低显存负载')
                if not chosen and candidate=='cpu' and not str(exe).startswith(str(ROOT/'runtime'/('cpu-'+p.TAG))):
                    # A previously installed runtime may run --version yet lack model architecture support.
                    step('runtime','旧 CPU 运行时试推理失败，尝试已校验的新运行时')
                    exe=p.install_runtime('cpu',manifest,force_fresh=True)
                    step('verify','验证更新后的 CPU 运行时');p.smoke(exe,model,'cpu',threads,0);chosen=('cpu',0)
                if chosen:break
            except Exception as ex:last=ex;sm.log(f'Runtime {candidate}: {ex}')
            warnings.append(candidate.upper()+' 未通过验证'+('，尝试备选环境' if choice['fallback'] else ''))
        if not chosen:raise last or sm.SetupError('runtime','没有通过试推理的运行时')
        actual,layers=chosen;components['runtime']={'state':'ready','backend':actual}
        if actual!=backend:warnings.append(f'请求 {backend.upper()}，实际使用 {actual.upper()}（已允许回退）')
        if choice['semantic']:
            step('semantic','安装可选语义检索依赖和模型')
            try:dependencies('all')
            except Exception as ex:warnings.append(str(ex)+'；暂用关键词检索')
            else:
                for name,repo in [('embedding','Xenova/bge-small-zh-v1.5'),('reranker','Xenova/bge-reranker-base')]:
                    try:
                        sm.hf(repo,'tokenizer.json',ROOT/'models'/name/'tokenizer.json',manifest,'json');sm.hf(repo,'onnx/model_quantized.onnx',ROOT/'models'/name/'model.onnx',manifest,'onnx');components[name]={'state':'ready'}
                    except Exception as ex:components[name]={'state':'failed','kind':sm.classify(ex),'message':str(ex)[:300]};warnings.append(f'{name} 安装失败：{ex}；保留可用检索功能')
        manifest['runtime_exe']=exe.relative_to(ROOT).as_posix();manifest['runtime_backend']=actual;sm.atomic_json(sm.MAN,manifest)
        config.update(actual_backend=actual,layers=layers,threads=threads,model_file=model.name,runtime_exe=manifest['runtime_exe'],verified=True,release='5.7.0',warnings=warnings)
        sm.atomic_json(p.PROFILE,config);sm.atomic_json(sm.STATUS,{'state':'ready' if all(components.get(k,{}).get('state')=='ready' for k in ('runtime','generator','embedding','reranker')) else 'partial','components':components})
        update(phase='ready',step='complete',message='安装完成，真实模型试推理已通过',profile=config,warnings=warnings)
    except Exception as ex:
        kind=sm.classify(ex);sm.log(f'Wizard failure [{kind}]: {ex}');update(phase='failed',message=str(ex),kind=kind,warnings=warnings)

def begin(choice):
    global H
    # Server-side validation of every choice; never accept arbitrary file paths or shell commands.
    with LOCK:
        if STATE['phase']=='running':raise ValueError('已有安装任务正在进行')
        H=p.hardware()
        config=p.validate(choice,H)
        STATE.update(phase='running',step='dependencies',message='正在准备安装',warnings=[])
        sm.atomic_json(STATUS,STATE)
    LOG.parent.mkdir(exist_ok=True)
    # Run install in child, so stdout from all downloads & pip is visible in GUI and retained.
    def job():
        try:
            with LOG.open('a',encoding='utf-8') as f:
                f.write('\n--- New installation attempt ---\n');f.flush()
                rc=subprocess.call([sys.executable,'-u',__file__,'--worker',json.dumps(config,ensure_ascii=False),json.dumps(H,ensure_ascii=False)],cwd=ROOT,stdout=f,stderr=f)
        except Exception as ex:
            update(phase='failed',message=f'无法启动安装进程：{ex}');return
        result=sm.load_json(STATUS)
        with LOCK:
            if rc or result.get('phase') not in ('ready','failed'):STATE.update(phase='failed',message='安装进程异常退出；请查看日志后重试')
            else:STATE.update(result)
    threading.Thread(target=job,daemon=True).start()

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def send(self,data,ctype='application/json; charset=utf-8',code=200):
        if isinstance(data,dict):data=json.dumps(data,ensure_ascii=False).encode()
        if isinstance(data,str):data=data.encode()
        self.send_response(code);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.end_headers();self.wfile.write(data)
    def valid(self):return self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}'
    def do_GET(self):
        if not self.valid():return self.send({'error':'local only'},code=403)
        u=urllib.parse.urlsplit(self.path)
        if u.path=='/':return self.send((ROOT/'static'/'setup.html').read_text(encoding='utf-8').replace('__SETUP_TOKEN__',TOKEN),'text/html; charset=utf-8')
        if u.path=='/logo.svg':return self.send((ROOT/'static'/'logo.svg').read_bytes(),'image/svg+xml')
        if self.headers.get('X-Setup-Token')!=TOKEN:return self.send({'error':'invalid token'},code=403)
        if u.path=='/api/options':
            return self.send(dict(hardware=H,models=[dict(id=k,**{a:v for a,v in m.items() if a not in ('sha','repo','file','local')},installed=p.model_present(m)) for k,m in p.MODELS.items()],profile=sm.load_json(p.PROFILE),requirements=(ROOT/'requirements.txt').read_text(encoding='utf-8')+(ROOT/'requirements-semantic.txt').read_text(encoding='utf-8')))
        if u.path=='/api/status':
            r=status();disk=sm.load_json(STATUS)
            if r['phase']=='running' and disk.get('phase') in ('running','ready','failed'):r.update({k:v for k,v in disk.items() if k not in ('log','phase')})
            return self.send(r)
        return self.send({'error':'not found'},code=404)
    def do_POST(self):
        global LAUNCH,H
        if not self.valid() or self.headers.get('X-Setup-Token')!=TOKEN or self.headers.get('Origin')!=f'http://127.0.0.1:{self.server.server_port}':return self.send({'error':'invalid request'},code=403)
        try:
            if int(self.headers.get('Content-Length',0))>16384:raise ValueError('请求过大')
            body=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or b'{}')
            if self.path=='/api/rescan':
                if status()['phase']=='running':raise ValueError('安装期间不能重新检测')
                H=p.hardware();return self.send(H)
            if self.path=='/api/install':begin(body);return self.send({'ok':True})
            if self.path=='/api/launch':
                if status()['phase']!='ready':raise ValueError('请先完成安装验证')
                LAUNCH=True;self.send({'ok':True});threading.Thread(target=self.server.shutdown,daemon=True).start();return
            if self.path=='/api/exit':
                if status()['phase']=='running':raise ValueError('安装正在进行，请等待当前步骤结束或关闭启动窗口后重试')
                self.send({'ok':True});threading.Thread(target=self.server.shutdown,daemon=True).start();return
            raise ValueError('未知操作')
        except Exception as ex:self.send({'error':str(ex)},code=400)

def main():
    global H,SERVER
    if '--worker' in sys.argv:
        i=sys.argv.index('--worker');H=json.loads(sys.argv[i+2]);STATE['phase']='running';install_worker(json.loads(sys.argv[i+1]));return 0
    H=p.hardware();SERVER=ThreadingHTTPServer(('127.0.0.1',0),Handler);url=f'http://127.0.0.1:{SERVER.server_port}/';print('Setup wizard:',url,flush=True)
    lock_path=ROOT/'data'/'wizard.lock';lock_path.parent.mkdir(exist_ok=True)
    with lock_path.open('a+b') as lock:
        lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
        try:
            if os.name=='nt':
                import msvcrt;msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl;fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            print('Another installation wizard is active. Close it first.');SERVER.server_close();return 1
        webbrowser.open(url)
        try:SERVER.serve_forever()
        except KeyboardInterrupt:pass
        finally:SERVER.server_close()
    if LAUNCH:return subprocess.call([sys.executable,str(ROOT/'scripts'/'launch.py')],cwd=ROOT)
    return 0
if __name__=='__main__':sys.exit(main())
