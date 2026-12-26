"""Fast local startup; first run or damaged configuration opens setup wizard."""
import json, os, subprocess, sys, urllib.request, socket
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];os.chdir(ROOT)

def app_running():
    with socket.socket() as s:
        s.settimeout(.5)
        return s.connect_ex(('127.0.0.1',8765))==0

def profile_ok():
    try:
        p=json.loads((ROOT/'data'/'install-profile.json').read_text(encoding='utf-8'))
        exe=(ROOT/p['runtime_exe']).resolve();model=(ROOT/'models'/p['model_file']).resolve()
        return p.get('verified') is True and exe.is_relative_to((ROOT/'runtime').resolve()) and exe.is_file() and model.is_relative_to((ROOT/'models').resolve()) and model.is_file() and model.stat().st_size>100*2**20
    except (OSError,ValueError,KeyError,TypeError):return False

def main():
    setup='--setup' in sys.argv
    if app_running():
        if setup:print('Close the running StarInquiry console before reconfiguration.');return 1
        import webbrowser
        try:
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));h=json.load(opener.open('http://127.0.0.1:8765/api/health',timeout=4))
            if h.get('app_id')=='star-inquiry-v5' and h.get('release')=='5.7.0':webbrowser.open('http://127.0.0.1:8765');return 0
        except Exception:pass
        print('Port 8765 occupied. Close the older program or unrelated server; no process was stopped.');return 1
    if not setup and profile_ok():
        # No network activity during successful normal startup.
        rc=subprocess.call([sys.executable,'-c','import fastapi, uvicorn, httpx, multipart, pypdf, docx, psutil, numpy'],cwd=ROOT)
        if rc==0:return subprocess.call([sys.executable,str(ROOT/'scripts'/'launch.py')],cwd=ROOT)
        print('Local dependencies damaged; opening repair wizard.')
    return subprocess.call([sys.executable,str(ROOT/'scripts'/'setup_wizard.py')],cwd=ROOT)
if __name__=='__main__':sys.exit(main())
