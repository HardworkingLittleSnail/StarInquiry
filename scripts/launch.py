import os,sys,subprocess,time,webbrowser,urllib.request,json,signal,threading
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];os.chdir(ROOT)
URL='http://127.0.0.1:8765'
LOCAL_OPENER=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def health():
    try:
        with LOCAL_OPENER.open(URL+'/api/health',timeout=2) as r:return json.load(r)
    except Exception:return None
existing=health()
if existing:
    if existing.get('app_id')!='star-inquiry-v5' or existing.get('release')!='5.7.0':sys.exit('Port 8765 is occupied by another or older release. Close its console/server, then run start.bat again. Do not stop unrelated services automatically.')
    webbrowser.open(URL);sys.exit(0)
proc=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8765'],cwd=ROOT)
try:
    for _ in range(160):
        if proc.poll() is not None:raise RuntimeError('Backend exited. See console output.')
        h=health()
        if h:break
        time.sleep(.5)
    else:raise RuntimeError('Backend startup timed out')
    webbrowser.open(URL)
    if h['model_files'] and not h['model_ready']:
        try:
            import psutil
            try:profile=json.loads((ROOT/'data'/'install-profile.json').read_text(encoding='utf-8'))
            except (OSError,ValueError):profile={}
            name=profile.get('model_file') or ('stable-4b.gguf' if 'stable-4b.gguf' in h['model_files'] else h['model_files'][0])
            if name not in h['model_files']:raise RuntimeError('Selected model missing; run setup.bat')
            body=json.dumps({'model':name,'threads':profile.get('threads',max(1,min(6,(psutil.cpu_count(logical=False) or 4)-1)))}).encode()
            with LOCAL_OPENER.open(urllib.request.Request(URL+'/api/models/switch',data=body,headers={'Content-Type':'application/json'}),timeout=15) as r:print('Local model process started.')
        except Exception as e:print('Model load not started:',e,'Use System Center.')
    print('StarInquiry running:',URL,'; Ctrl+C to stop.')
    proc.wait()
except KeyboardInterrupt:pass
finally:
    if proc.poll() is None:
        if os.name=='nt':
            # Terminate only children belonging to this process tree.
            import psutil
            for c in psutil.Process(proc.pid).children(recursive=True):
                try:c.terminate()
                except psutil.Error:pass
            proc.terminate()
        else:proc.send_signal(signal.SIGTERM)
        try:proc.wait(timeout=12)
        except subprocess.TimeoutExpired:proc.kill()
