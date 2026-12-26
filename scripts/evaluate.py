"""Run real local QA for a JSONL dataset; records raw outputs, no automatic score claims.
Usage: python scripts/evaluate.py tests/example-questions.jsonl --strategies ea baseline no_m1 no_m2 no_m3
"""
import argparse,json,time,sys
from pathlib import Path
import httpx,psutil
p=argparse.ArgumentParser();p.add_argument('dataset');p.add_argument('--strategies',nargs='+',default=['ea','baseline']);p.add_argument('--output',default='evaluation-results.jsonl');args=p.parse_args()
with httpx.Client(base_url='http://127.0.0.1:8765/api',timeout=180,trust_env=False) as c:
    health=c.get('/health').json()
    if not health.get('model_ready'):sys.exit('Load a real local model first. No evaluation results generated.')
    dataset=[json.loads(l) for l in Path(args.dataset).read_text(encoding='utf-8').splitlines() if l.strip()]
    with open(args.output,'x',encoding='utf-8') as f:
        for case in dataset:
            for strategy in args.strategies:
                payload=dict(case['request'],strategy=strategy);start=time.perf_counter();terminal=None
                with c.stream('POST','/chat',json=payload) as r:
                    if r.status_code!=200:terminal={'event':'error','message':r.read().decode(errors='replace')}
                    else:
                        for line in r.iter_lines():
                            if line.startswith('data: '):
                                event=json.loads(line[6:]);
                                if event['event'] in ('done','error','cancelled'):terminal=event
                rec={'case_id':case['id'],'strategy':strategy,'gold':case.get('gold'),'elapsed_ms':round((time.perf_counter()-start)*1000),'available_ram_after_gib':round(psutil.virtual_memory().available/2**30,3),'terminal':terminal,'human_score':None}
                f.write(json.dumps(rec,ensure_ascii=False)+'\n');f.flush();print(case['id'],strategy,terminal and terminal['event'])
print('Raw results saved. Score against independently frozen gold labels; no QA accuracy inferred by this script.')
