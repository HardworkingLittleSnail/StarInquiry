"""Explicitly restore missing bundled sources; existing files and user records are preserved."""
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from app import engine as e, knowledge as k
e.init();report=k.import_pack(json.loads(k.STARTER.read_text(encoding='utf-8')),builtin=True)
print(json.dumps({x:report[x] for x in ('records','added','duplicate','failed')},ensure_ascii=False,indent=2))
for x in report['results']:
    if 'error' in x:print(x.get('title',''),x['error'])
print(json.dumps(k.coverage(),ensure_ascii=False,indent=2));sys.exit(bool(report['failed']))
