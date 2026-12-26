"""Trusted, selectable Windows model/runtime profiles. Standard library only."""
import ctypes, json, os, platform, shutil, socket, subprocess, sys, tempfile, time, urllib.request, zipfile
from pathlib import Path
import setup_models as sm
ROOT=sm.ROOT; PROFILE=ROOT/'data'/'install-profile.json'; GIB=2**30
MODELS={
 '1.7b-q4':dict(title='Qwen3-1.7B',quant='Q4_K_M',repo='bartowski/Qwen_Qwen3-1.7B-GGUF',file='Qwen_Qwen3-1.7B-Q4_K_M.gguf',size=1282439584,sha='72c5c3cb38fa32d5256e2fe30d03e7a64c6c79e668ad84057e3bd66e250b24fb',local='qwen3-1.7b-q4.gguf',ram=8,vram=3,disk=5,description='轻量 · 基础问答、低内存设备'),
 '4b-q4':dict(title='Qwen3-4B-Instruct-2507',quant='Q4_K_M',repo=sm.REPO,file=sm.GENERATOR_FILES['q4'][0],size=sm.GENERATOR_FILES['q4'][1],sha=sm.GENERATOR_FILES['q4'][2],local=sm.GENERATOR_FILES['q4'][3],ram=8,vram=5,disk=7,description='均衡 · 中文知识问答，16GB CPU 推荐'),
 '4b-q5':dict(title='Qwen3-4B-Instruct-2507',quant='Q5_K_M',repo=sm.REPO,file=sm.GENERATOR_FILES['q5'][0],size=sm.GENERATOR_FILES['q5'][1],sha=sm.GENERATOR_FILES['q5'][2],local=sm.GENERATOR_FILES['q5'][3],ram=12,vram=6,disk=8,description='质量优先 · 更高精度量化'),
 '8b-q4':dict(title='Qwen3-8B',quant='Q4_K_M',repo='bartowski/Qwen_Qwen3-8B-GGUF',file='Qwen_Qwen3-8B-Q4_K_M.gguf',size=5027784224,sha='54fffa050078e984116639c83dfb64b5aa6d4cd474e018b076777c632bbccccd',local='qwen3-8b-q4.gguf',ram=16,vram=8,disk=11,description='增强 · 复杂问答；CPU 速度需实测'),
}
TAG='b13264'; ASSETS={
 'cpu':[(f'llama-{TAG}-bin-win-cpu-x64.zip','6ffd02e331a9b7fee5d62b7159daeffd1952c350b569a7c9c53c904cf9c5ec1f')],
 'cuda':[(f'llama-{TAG}-bin-win-cuda-12.4-x64.zip','10d9e431426858dac8627093728d3a253a41a923ffa3b5af2c6e11d6d4b1b7dd'),('cudart-llama-bin-win-cuda-12.4-x64.zip','8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6')],
 'vulkan':[(f'llama-{TAG}-bin-win-vulkan-x64.zip','1057c149eb4be4b97ccedc4c8d9363caec76e6482e910376f54fac66c2854b05')],
}
def run_capture(args,timeout=8):
    try:return subprocess.run(args,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except (OSError,subprocess.TimeoutExpired):return None

def hardware():
    total=avail=0
    try:
        if os.name=='nt':
            class Mem(ctypes.Structure):_fields_=[('length',ctypes.c_ulong),('load',ctypes.c_ulong)]+[(x,ctypes.c_ulonglong) for x in ('total','avail','totalpage','availpage','totalvirtual','availvirtual','extended')]
            m=Mem();m.length=ctypes.sizeof(m)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):total,avail=m.total,m.avail
        else:total=os.sysconf('SC_PHYS_PAGES')*os.sysconf('SC_PAGE_SIZE');avail=os.sysconf('SC_AVPHYS_PAGES')*os.sysconf('SC_PAGE_SIZE')
    except Exception:pass
    gpus=[];r=run_capture(['nvidia-smi','--query-gpu=name,memory.total,memory.free,driver_version','--format=csv,noheader,nounits'])
    if r and r.returncode==0:
        for line in r.stdout.splitlines():
            try:n,t,f,d=[x.strip() for x in line.split(',')];gpus.append(dict(name=n,vram=round(int(t)/1024,1),free=round(int(f)/1024,1),driver=d))
            except ValueError:pass
    adapters=[]
    if os.name=='nt':
        r=run_capture(['powershell.exe','-NoProfile','-NonInteractive','-Command','Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name'])
        if r and r.returncode==0:adapters=[x.strip() for x in r.stdout.splitlines() if x.strip()]
    return dict(os=platform.system(),arch=platform.machine(),python=platform.python_version(),ram=round(total/GIB,1),available=round(avail/GIB,1),disk=round(shutil.disk_usage(ROOT).free/GIB,1),threads=os.cpu_count() or 2,gpus=gpus,adapters=adapters)

def model_present(m):
    p=ROOT/'models'/m['local'];return p.is_file() and p.stat().st_size==m['size']

def validate(choice,h):
    model=choice.get('model');mode=choice.get('backend')
    if model not in MODELS or mode not in ASSETS:raise ValueError('请选择有效的模型和计算环境')
    m=MODELS[model];fallback=choice.get('fallback') is True
    if h['os']!='Windows' or h['arch'].lower() not in ('amd64','x86_64'):raise ValueError('自动部署目前仅支持 Windows x64')
    # Allow small hardware reservation on advertised capacities, not arbitrary undersizing.
    if h['ram'] and h['ram']<m['ram']-.6:raise ValueError('系统内存不足，请选择更小的模型')
    if mode=='cuda' and not h['gpus']:raise ValueError('未检测到可用的 NVIDIA 驱动，请选择 CPU 或 Vulkan')
    if mode=='cuda' and max(x['vram'] for x in h['gpus'])<m['vram']-.1:raise ValueError('独立显存不足，请选择更小的模型或 CPU')
    if mode=='vulkan' and not h['adapters']:raise ValueError('未检测到显示适配器；请选择 CPU')
    # Existing assets reduce new disk needs; GPU runtime may require a large DLL bundle.
    needed=(0 if model_present(m) else m['size']/GIB)+ (3 if mode=='cpu' else 6)
    if h['disk']<needed:raise ValueError(f'可用磁盘不足（至少预留约 {needed:.1f} GiB）')
    return dict(model=model,backend=mode,fallback=fallback,semantic=choice.get('semantic') is True,vc_repair=choice.get('vc_repair') is True)

def install_model(key,manifest):
    m=MODELS[key];p=ROOT/'models'/m['local'];urls=[f'{host}/{m["repo"]}/resolve/main/{m["file"]}' for host in (sm.HF,sm.MIRROR)]+[f'https://modelscope.cn/models/{m["repo"]}/resolve/master/{m["file"]}']
    manual=ROOT/'models'/m['file']
    if not p.exists() and sm.verify(manual,m['sha'],m['size'],'gguf'):manual.replace(p)
    sm.download(urls,p,m['sha'],m['size'],'gguf')
    manifest['models/'+p.name]={'repo':m['repo'],'filename':m['file'],'sha256':m['sha'],'size':m['size'],'url':urls[0]};sm.atomic_json(sm.MAN,manifest);return p

def safe_extract(archive,stage):
    with zipfile.ZipFile(archive) as z:
        if sum(x.file_size for x in z.infolist())+128*2**20>shutil.disk_usage(stage).free:raise sm.SetupError('disk','运行时解压空间不足')
        for x in z.infolist():
            if not (stage/x.filename).resolve().is_relative_to(stage.resolve()):raise sm.SetupError('integrity','不安全的压缩包路径')
        z.extractall(stage)

def runtime_ok(exe,backend):
    if not sm.check_runtime(exe):return False
    if backend=='cpu':return True
    r=run_capture([str(exe),'--list-devices'],20)
    if not r or r.returncode:return False
    import re
    return bool(re.search(r'(?im)^\s*(CUDA\d+|Vulkan\d+)\s*:',r.stdout+'\n'+r.stderr))

def install_runtime(backend,manifest,force_fresh=False):
    base=ROOT/'runtime';base.mkdir(exist_ok=True);dest=base/(backend+'-'+TAG)
    # Only reuse CPU binaries whose manifest did not designate GPU runtime, or matching pinned GPU path.
    candidates=list(dest.rglob('llama-server.exe'))
    if backend=='cpu' and not force_fresh:
        old=(ROOT/manifest.get('runtime_exe','')).resolve()
        if old.is_file() and old.is_relative_to(base.resolve()) and manifest.get('runtime_backend','cpu')=='cpu':candidates.append(old)
    for exe in candidates:
        if runtime_ok(exe,backend):return exe
    with tempfile.TemporaryDirectory(dir=base) as td:
        stage=Path(td)
        for name,digest in ASSETS[backend]:
            archive=base/name;url=f'https://github.com/ggml-org/llama.cpp/releases/download/{TAG}/{name}'
            sm.download([url],archive,digest,None,'zip');safe_extract(archive,stage)
        exe=next(stage.rglob('llama-server.exe'),None)
        if not exe:raise sm.SetupError('runtime','官方运行时未包含 llama-server.exe')
        # cudart archive may unpack into a sibling folder; ensure DLLs are beside executable.
        if backend=='cuda':
            for dll in stage.rglob('*.dll'):
                if dll.parent!=exe.parent and not (exe.parent/dll.name).exists():shutil.copy2(dll,exe.parent/dll.name)
        if not runtime_ok(exe,backend):raise sm.SetupError('runtime','运行时或设备检测失败；检查显卡驱动、VC++ x64 运行库及 CPU 指令集')
        dest.mkdir(exist_ok=True);shutil.copytree(stage,dest,dirs_exist_ok=True);result=dest/exe.relative_to(stage)
    return result

def vc_runtime_missing():
    if os.name!='nt':return False
    system=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32'
    return any(not (system/name).is_file() for name in ('vcruntime140.dll','vcruntime140_1.dll','msvcp140.dll'))

def repair_vc_runtime():
    if not shutil.which('winget'):raise sm.SetupError('runtime','缺失 VC++ 运行库且 Windows Package Manager 不可用')
    args=['winget','install','--id','Microsoft.VCRedist.2015+.x64','--exact','--source','winget','--accept-package-agreements','--accept-source-agreements','--silent','--disable-interactivity']
    sm.log('Repair missing Microsoft VC++ x64 runtime through Windows Package Manager (may require UAC).')
    try:rc=subprocess.call(args,cwd=ROOT,timeout=300)
    except (OSError,subprocess.TimeoutExpired) as e:raise sm.SetupError('runtime',f'VC++ 运行库安装未完成：{e}') from e
    if rc and vc_runtime_missing():raise sm.SetupError('runtime',f'VC++ 安装失败，返回码 {rc}；请检查系统权限或重启')

def command(exe,model,backend,threads,port=8081,layers=None):
    return [str(exe),'-m',str(model),'--host','127.0.0.1','--port',str(port),'-ngl',str(0 if backend=='cpu' else (99 if layers is None else layers)),'-c','4096','-np','1','-t',str(threads),'-tb',str(threads),'-b','256','-ub','128','--jinja']

def smoke(exe,model,backend,threads,layers):
    # Probe real model loading and completion on a temporary local port, not just --version.
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));url=f'http://127.0.0.1:{port}'
    log=ROOT/'data'/'setup-inference.log';log.parent.mkdir(exist_ok=True)
    with log.open('w',encoding='utf-8') as f:
        proc=subprocess.Popen(command(exe,model,backend,threads,port,layers),cwd=exe.parent,stdout=f,stderr=f,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            end=time.monotonic()+180
            while time.monotonic()<end:
                if proc.poll() is not None:raise sm.SetupError('runtime','模型进程提前退出；查看 setup-inference.log')
                try:
                    with opener.open(url+'/health',timeout=2) as r:
                        if r.status==200:break
                except Exception:pass
                time.sleep(.6)
            else:raise sm.SetupError('timeout','模型加载超时')
            body=json.dumps({'messages':[{'role':'user','content':'Reply with OK.'}],'max_tokens':12,'temperature':0,'chat_template_kwargs':{'enable_thinking':False}}).encode()
            with opener.open(urllib.request.Request(url+'/v1/chat/completions',data=body,headers={'Content-Type':'application/json'}),timeout=120) as r:
                data=json.load(r)
                if not data.get('choices') or not data['choices'][0].get('message',{}).get('content'):raise sm.SetupError('runtime','试推理没有返回正文')
            if backend!='cpu':
                f.flush();text=log.read_text(encoding='utf-8',errors='replace')
                import re
                if not re.search(r'offloaded\s+[1-9]\d*\s*/\s*\d+\s+layers|offloaded\s+[1-9]\d*\s+layers',text,re.I):raise sm.SetupError('runtime','未确认实际 GPU 层卸载，避免将 CPU 误报为 GPU')
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:proc.wait(10)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()

