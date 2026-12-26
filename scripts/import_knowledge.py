"""Import explicitly reviewed local knowledge packages; source data is never silently replaced."""
import sys,json,hashlib,datetime
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from app import engine as e, knowledge as k
inbox=ROOT/'knowledge'/'inbox'; processed=ROOT/'knowledge'/'processed'
inbox.mkdir(exist_ok=True);processed.mkdir(exist_ok=True)
e.init();e.seed();k.seed_starter()
failed=0
for p in sorted(inbox.glob('*.json')):
    try:
        if p.stat().st_size>20*1024*1024:raise ValueError('超过20 MB，请分包')
        raw=p.read_bytes();report=k.import_pack(json.loads(raw));digest=hashlib.sha256(raw).hexdigest()[:16]
        report_path=processed/f'{p.stem}-{digest}.report.json';report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(f'{p.name}: 新增 {report["added"]} / 重复 {report["duplicate"]} / 失败 {report["failed"]}')
        if report['failed']:failed+=1;continue
        dest=processed/f'{p.stem}-{digest}.json'
        if dest.exists():p.unlink()
        else:p.replace(dest)
    except Exception as ex:failed+=1;print(f'{p.name}: {ex}')
print(json.dumps(k.coverage(),ensure_ascii=False,indent=2));sys.exit(bool(failed))
