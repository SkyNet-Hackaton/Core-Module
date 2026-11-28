"""Small concurrency/latency benchmark. Synthetic workload; never run on a working CRM DB."""
import argparse,concurrent.futures as cf,json,math,statistics,time,uuid
from pathlib import Path
import httpx
from fastapi.testclient import TestClient
from core.api import create_app
from core.adapters import MockAI

class DelayedAI(MockAI):
    def __init__(self,delay_ms): self.delay=delay_ms/1000
    def analyze(self,*args,**kwargs):
        time.sleep(self.delay)
        return super().analyze(*args,**kwargs)

def percentile(samples,p):
    return sorted(samples)[max(0,math.ceil(len(samples)*p)-1)] if samples else None

def latency(samples):
    if not samples: return {}
    return {k:round(v,2) for k,v in {'mean':statistics.mean(samples),'p50':percentile(samples,.5),'p95':percentile(samples,.95),'max':max(samples)}.items()}

def run(client,calls,workers):
    prefix='bench-'+uuid.uuid4().hex+'-'
    def one(i):
        cid=prefix+str(i); samples=[]; speech=[]
        def event(kind,expected,**kw):
            start=time.perf_counter();r=client.post('/v1/voice/events',json=dict(call_id=cid,event_id=uuid.uuid4().hex,type=kind,**kw));elapsed=(time.perf_counter()-start)*1000;samples.append(elapsed)
            if kind=='speech.final' and kw.get('text')!='Да':speech.append(elapsed)
            if r.status_code!=200 or r.json().get('state')!=expected: raise RuntimeError(f'{kind}: {r.status_code} {r.text[:250]}')
            return r.json()
        try:
            event('call.started','identify_intent');event('speech.final','confirm',text='Нет интернета на телефоне' if i%2 else 'Не прошел платеж');event('speech.final','handoff_ready',text='Да');event('call.ended','ended');return samples,speech,None
        except Exception as e: return samples,speech,str(e)
    t=time.perf_counter()
    with cf.ThreadPoolExecutor(max_workers=workers) as pool: results=list(pool.map(one,range(calls)))
    wall=time.perf_counter()-t
    errors=[e for _,_,e in results if e]; samples=[x for a,_,_ in results for x in a];speech=[x for _,a,_ in results for x in a]
    r=client.get('/v1/crm/requests');r.raise_for_status();cards=[c for c in r.json() if c['call_id'].startswith(prefix)]; unique={c['call_id'] for c in cards}
    if len(cards)!=calls or len(unique)!=calls:errors.append(f'Expected {calls} distinct cards, got {len(cards)} / {len(unique)}')
    for c in cards:
        expected='support' if int(c['call_id'].rsplit('-',1)[1])%2 else 'billing'
        if c['department']!=expected or c['confirmation_status']!='confirmed' or c['call_state']!='ended':errors.append('Card invariant failed: '+c['call_id'])
    return {'workers':workers,'calls':calls,'completed':sum(e is None for _,_,e in results),'events':len(samples),'cards':len(cards),'seconds':round(wall,3),'calls_per_second':round(sum(e is None for _,_,e in results)/wall,2),'all_events_ms':latency(samples),'first_speech_ms':latency(speech),'errors':errors}

def main():
    p=argparse.ArgumentParser();p.add_argument('--calls',type=int,default=24);p.add_argument('--workers',type=int,nargs='+',default=[1,5,10,20]);p.add_argument('--delay-ms',type=int,default=0);p.add_argument('--url');p.add_argument('--allow-write',action='store_true');p.add_argument('--output',default='qa-benchmark.json');args=p.parse_args()
    if not 1<=args.calls<=200 or any(not 1<=w<=40 for w in args.workers) or not 0<=args.delay_ms<=2000:p.error('calls 1..200, workers 1..40, delay 0..2000 ms')
    if args.url and (not args.allow_write or args.delay_ms):p.error('--url requires --allow-write and cannot be combined with --delay-ms')
    results=[]
    # Fresh memory DB for each concurrency level; HTTP server should be disposable.
    for w in args.workers:
        with (httpx.Client(base_url=args.url,timeout=60,trust_env=False,limits=httpx.Limits(max_connections=40)) if args.url else TestClient(create_app(':memory:',DelayedAI(args.delay_ms)))) as c:
            health=c.get('/health').json();r=run(c,args.calls,w);results.append(r)
        print(f"workers={w:2} calls={r['completed']}/{r['calls']} cards={r['cards']} wall={r['seconds']:.3f}s p95(speech)={r['first_speech_ms'].get('p95')}ms errors={len(r['errors'])}")
    report={'mode':'external_http' if args.url else 'in_process_mock','health':health,'delay_ms_per_analysis':None if args.url else args.delay_ms,'runs':results}
    Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n');return int(any(r['errors'] for r in results))
if __name__=='__main__':raise SystemExit(main())
