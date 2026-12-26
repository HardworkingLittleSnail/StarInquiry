"""Resolve compatible Python dependencies, recover from bad proxy/index settings.
No global configuration changes, no TLS verification bypass, no forced upgrades.
"""
import argparse, importlib.metadata as md, os, subprocess, sys, re
LAST_ERROR=""
def classify_pip(text):
    t=text.lower()
    for key,words in [("disk",("no space left","not enough space","winerror 112")),("permission",("permission denied","access is denied","winerror 5")),("locked",("winerror 32","being used by another process")),("proxy",("proxyerror","cannot connect to proxy","407 proxy")),("tls",("certificate_verify_failed","sslerror")),("network",("timed out","connection broken","temporary failure","getaddrinfo","connection reset")),("resolver",("resolutionimpossible","no matching distribution","could not find a version")),("corrupt",("hashes","badzipfile","invalid wheel","wheel is invalid"))]:
        if any(w in t for w in words):return key
    return "other"
from pathlib import Path
from pip._vendor.packaging.requirements import Requirement
ROOT=Path(__file__).resolve().parents[1]
WHEELS=ROOT/'wheelhouse-py312'
SOURCES=[('PyPI direct','https://pypi.org/simple'),('Tsinghua direct','https://pypi.tuna.tsinghua.edu.cn/simple'),('Aliyun direct','https://mirrors.aliyun.com/pypi/simple/')]

def clean_env(direct=False):
    env=os.environ.copy()
    # Preserve certificates and other non-pip environment settings.
    for key in list(env):
        if key.upper().startswith('PIP_') and key.upper() not in ('PIP_CERT','PIP_CLIENT_CERT'):
            env.pop(key)
        elif direct and key.lower() in ('http_proxy','https_proxy','all_proxy','ftp_proxy','no_proxy'):
            env.pop(key)
    env['PIP_CONFIG_FILE']=os.devnull
    if direct:env['NO_PROXY']='*';env['no_proxy']='*'
    return env

def pip(args,env=None):
    global LAST_ERROR
    captured=[]
    log=ROOT/'data'/'setup-dependencies.log';log.parent.mkdir(exist_ok=True)
    with log.open('a',encoding='utf-8') as f:
        f.write('\n>>> pip '+str(args[0])+'\n');f.flush()
        proc=subprocess.Popen([sys.executable,'-m','pip','--disable-pip-version-check','--no-input',*args],cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace')
        for line in proc.stdout:
            line=re.sub(r'(https?://)[^/\s@]+@',r'\1[redacted]@',line);print(line,end='',flush=True);f.write(line);f.flush();captured.append(line)
        code=proc.wait();LAST_ERROR=classify_pip(''.join(captured)) if code else '';return code

def satisfied(files):
    for path in files:
        for line in path.read_text(encoding='utf-8').splitlines():
            line=line.strip()
            if not line or line.startswith('#'):continue
            r=Requirement(line)
            try:version=md.version(r.name)
            except md.PackageNotFoundError:return False
            if not r.specifier.contains(version):return False
    return True

def check_imports(semantic):
    imports='fastapi, uvicorn, httpx, multipart, pypdf, docx, psutil, numpy'
    if semantic:imports+=', onnxruntime, tokenizers'
    return subprocess.call([sys.executable,'-c','import '+imports],cwd=ROOT)==0

def resolve(files,download=False):
    semantic=any(p.name=='requirements-semantic.txt' for p in files)
    if not download and satisfied(files) and pip(['check'],clean_env())==0 and check_imports(semantic):
        print('Dependencies already installed and compatible.',flush=True);return True
    flags=[flag for p in files for flag in ('-r',str(p))]
    if download:
        WHEELS.mkdir(exist_ok=True);(WHEELS/'.ready').unlink(missing_ok=True)
        args=['download','--only-binary=:all:','--dest',str(WHEELS),*flags]
    else:args=['install','--only-binary=:all:',*flags]
    attempts=[]
    if not download and WHEELS.exists():
        attempts.append(('local wheelhouse',args+['--no-index','--find-links',str(WHEELS)],clean_env()))
    if not download and (WHEELS/'.ready').exists():
        print('Offline wheelhouse marked ready; no network fallback in offline mode.',flush=True)
    else:
        attempts.append(('configured network',args+['--retries','1','--timeout','12'],None))
        for label,url in SOURCES:
            if os.getenv('STAR_KEEP_PROXY')!='1':attempts.append((label,args+['--index-url',url,'--retries','1','--timeout','12'],clean_env(True)))
            attempts.append((label.replace('direct','configured proxy'),args+['--index-url',url,'--retries','1','--timeout','12'],clean_env(False)))
    for label,cmd,env in attempts:
        print('\nDependency setup: '+label,flush=True)
        if pip(cmd,env)!=0:
            print('Failure category: '+LAST_ERROR,flush=True)
            if LAST_ERROR in ('disk','permission','locked'):
                print('Free disk space / unlock files / use a writable folder, then retry. No more network retries.',flush=True);return False
            if LAST_ERROR=='corrupt' and pip(cmd+['--no-cache-dir'],env)==0:pass
            else:continue
        if download:
            (WHEELS/'.ready').write_text('ready\n');return True
        valid=satisfied(files) and pip(['check'],clean_env())==0 and check_imports(semantic)
        if not valid and satisfied(files):
            print('Installed files failed import/consistency check; attempting one clean reinstall.',flush=True)
            if pip(cmd+['--force-reinstall','--no-cache-dir'],env)==0:valid=satisfied(files) and pip(['check'],clean_env())==0 and check_imports(semantic)
        if valid:
            lock=ROOT/'data'/'installed-dependencies.txt';lock.parent.mkdir(exist_ok=True)
            with lock.open('w',encoding='utf-8') as f:
                subprocess.run([sys.executable,'-m','pip','--disable-pip-version-check','freeze'],stdout=f,cwd=ROOT,check=True)
            return True
    print('Dependency setup failed. Check network/proxy or prepare an offline wheelhouse.\nNo global proxy or pip settings were changed.',flush=True);return False

def main():
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['core','all','download']);a=p.parse_args()
    files=[ROOT/'requirements.txt']
    if a.mode!='core':files.append(ROOT/'requirements-semantic.txt')
    return 0 if resolve(files,a.mode=='download') else 1
if __name__=='__main__':sys.exit(main())
