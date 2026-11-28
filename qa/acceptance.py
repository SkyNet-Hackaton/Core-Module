"""Acceptance runner: fresh in-memory Core by default; optional disposable HTTP server.
No voice, real CRM UI or model accuracy claim. All fixtures are synthetic.
"""
import argparse,json,time,uuid,os
from pathlib import Path
from contextlib import nullcontext
import httpx
from fastapi.testclient import TestClient
from core.api import create_app
from core.adapters import MockAI

CASES=Path(__file__).with_name('dialogues.json')
def check(condition,message):
    if not condition: raise AssertionError(message)

def request(client,method,path,**kw):
    r=client.request(method,path,**kw)
    check(r.status_code==200,f'{method} {path}: {r.status_code} {r.text[:400]}')
    return r.json()

def run_case(client,case):
    call_id='qa-'+uuid.uuid4().hex
    def event(kind,**kw):
        return request(client,'POST','/v1/voice/events',json=dict(event_id=uuid.uuid4().hex,call_id=call_id,type=kind,**kw))
    def cards(): return [c for c in request(client,'GET','/v1/crm/requests') if c['call_id']==call_id]
    started=time.perf_counter();trace=[]
    try:
        event('call.started')
        for n,step in enumerate(case['turns'],1):
            if 'text' in step: r=event('speech.final',text=step['text'])
            else: r=event(step['event'])
            trace.append({'input':step.get('text',step.get('event')),'state':r['state'],'action':r['action'],'text':r['text']})
            check(r['state']==step['state'],f'step {n}: expected {step["state"]}, got {r["state"]}: {r["text"]}')
            if 'contains' in step: check(step['contains'].casefold() in r['text'].casefold(),f'step {n}: missing {step["contains"]!r}: {r["text"]}')
            if 'action' in step: check(r['action']==step['action'],f'step {n}: action {r["action"]}')
            if r['state']=='confirm':
                # Existing confirmed cards allowed, but current confirmation cannot already exist.
                check(all(c['confirmation_id']!=r.get('confirmation_id') for c in cards()),f'step {n}: premature card')
        actual=cards(); expected=case['cards']
        check(len(actual)==len(expected),f'expected {len(expected)} cards, got {len(actual)}')
        for a,b in zip(actual,expected):
            for k in ('category','department','priority'):
                if k in b: check(a[k]==b[k],f'{k}: expected {b[k]}, got {a[k]}')
            check(a['confirmation_status']=='confirmed','unconfirmed CRM card')
            for k,v in b['facts'].items(): check(a['facts'].get(k,{}).get('value')==v,f'fact {k}: expected {v!r}, got {a["facts"].get(k)}')
            for k in ('max_speed_mbps','availability'):
                if k in b: check(a.get('address_check',{}).get(k)==b[k],f'address {k}: {a.get("address_check")}')
        drafts=[d['category'] for d in request(client,'GET','/v1/crm/drafts') if d['call_id']==call_id]
        check(sorted(drafts)==sorted(case['drafts']),f'drafts: expected {case["drafts"]}, got {drafts}')
        return {'id':case['id'],'title':case['title'],'pass':True,'trace':trace,'cards':actual,'drafts':drafts,'ms':round((time.perf_counter()-started)*1000,2)}
    except (AssertionError,httpx.HTTPError,KeyError) as exc:
        return {'id':case['id'],'title':case['title'],'pass':False,'error':str(exc),'trace':trace,'ms':round((time.perf_counter()-started)*1000,2)}

def main():
    p=argparse.ArgumentParser();p.add_argument('--url',help='Disposable Core endpoint (writes synthetic records)');p.add_argument('--allow-write',action='store_true');p.add_argument('--output',default='qa-acceptance.json');args=p.parse_args()
    if args.url and not args.allow_write: p.error('--url requires --allow-write; use only a fresh disposable database')
    cases=json.loads(CASES.read_text());results=[]
    with (httpx.Client(base_url=args.url,timeout=20,trust_env=False) if args.url else TestClient(create_app(':memory:',MockAI()))) as client:
        health=request(client,'GET','/health')
        for case in cases:
            r=run_case(client,case);results.append(r); print(('PASS' if r['pass'] else 'FAIL'),r['id'],r['title'],r.get('error',''))
    total=sum(r['pass'] for r in results);report={'mode':'external_http' if args.url else 'in_process_mock','health':health,'passed':total,'total':len(results),'results':results}
    Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n');print(f'{total}/{len(results)} acceptance cases; report: {args.output}');return int(total!=len(results))
if __name__=='__main__':raise SystemExit(main())
