import os,json,sqlite3,threading,hashlib
from contextlib import contextmanager, asynccontextmanager
from fastapi import FastAPI,HTTPException
from .models import VoiceEvent,StatusUpdate,Review,RuleDraft
from .engine import Engine,uid,now
from .policy import redact
from .adapters import build_ai
from .config import QUESTIONS,DEPARTMENTS,HIGH,LOW

class Store:
    def __init__(self,path):
        self.db=sqlite3.connect(path,check_same_thread=False);self.lock=threading.RLock()
        self.db.execute('CREATE TABLE IF NOT EXISTS records (kind TEXT,id TEXT,body TEXT NOT NULL,PRIMARY KEY(kind,id))'); self.db.commit()
    def close(self):
        with self.lock: self.db.close()
    @contextmanager
    def transaction(self):
        with self.lock,self.db: yield self
    def get(self,k,i):
        r=self.db.execute('SELECT body FROM records WHERE kind=? AND id=?',(k,i)).fetchone();return json.loads(r[0]) if r else None
    def put(self,k,i,v):
        self.db.execute('INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body',(k,i,json.dumps(v,ensure_ascii=False)))
    def all(self,k): return [json.loads(r[0]) for r in self.db.execute('SELECT body FROM records WHERE kind=? ORDER BY rowid',(k,))]

def create_app(path=None,ai=None):
    engine=Engine(ai or build_ai())
    store=None
    @asynccontextmanager
    async def lifespan(app):
        nonlocal store
        store=Store(path or os.getenv('CORE_DB','core.sqlite3'))
        try: yield
        finally:
            store.close();store=None
    app=FastAPI(title='SkyNet Core Module',version='0.2.0',lifespan=lifespan)
    def required(k,i):
        v=store.get(k,i)
        if v is None: raise HTTPException(404,f'{k} not found')
        return v
    @app.get('/health')
    def health(): return {'status':'ok','ai_adapter':type(engine.ai).__name__,'thresholds':{'high':HIGH,'low':LOW},'data':'synthetic_demo'}
    @app.post('/v1/voice/events')
    def events(event:VoiceEvent):
        if event.type=='speech.final' and not (event.text and event.text.strip()): raise HTTPException(422,'speech.final requires text')
        with store.transaction():
            existing=store.get('event',event.event_id)
            payload=event.model_dump(exclude_none=True)
            fingerprint=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            if 'text' in payload: payload['text']=redact(payload['text'])
            if existing:
                if (existing.get('fingerprint') != fingerprint if 'fingerprint' in existing else {k:v for k,v in existing['payload'].items() if v is not None}!=payload): raise HTTPException(409,'event_id reused with different payload')
                return existing['response']
            s=store.get('session',event.call_id)
            if event.type=='call.started':
                if s: raise HTTPException(409,'call already exists')
                rules=[r for r in store.all('rule') if r['status']=='active'];s,response=engine.start(event,rules);card=None
            else:
                if not s: raise HTTPException(404,'call not found')
                if s['state']=='ended' and event.type!='call.ended': raise HTTPException(409,'call ended')
                if event.type.startswith('handoff.'):
                    if s['state'] not in ('handoff_ready','handoff_failed') or event.request_id!=s.get('handoff_target'): raise HTTPException(409,'handoff not requested for this card')
                if s['state']=='handoff_connected' and event.type!='call.ended': raise HTTPException(409,'call already transferred')
                response,card=engine.process(s,event)
            if card: store.put('request',card['id'],card)
            # Keep full call transcript in every card without changing confirmed facts.
            for rid in s['request_ids']:
                row=store.get('request',rid)
                if row:
                    row['transcript']=list(s['history']); row['call_state']=s['state']; row['call_ended_at']=s['ended_at']
                    row['handoff']=s.get('handoff',{}).get(rid,{'status':'ready'})
                    store.put('request',rid,row)
            store.put('session',event.call_id,s)
            store.put('event',event.event_id,{'payload':payload,'fingerprint':fingerprint,'response':response,'at':now()})
            return response
    @app.get('/v1/calls/{call_id}')
    def session(call_id:str):
        with store.transaction(): return required('session',call_id)
    @app.get('/v1/crm/requests')
    def requests(department:str|None=None,status:str|None=None):
        with store.transaction(): return [r for r in store.all('request') if (not department or r['department']==department) and (not status or r['status']==status)]
    @app.get('/v1/crm/requests/{request_id}')
    def request(request_id:str):
        with store.transaction(): return required('request',request_id)
    @app.get('/v1/crm/drafts')
    def drafts():
        with store.transaction(): return [{'call_id':s['call_id'],'category':c,'facts':v['facts'],'confirmation_status':'unconfirmed'} for s in store.all('session') for c,v in s['issues'].items() if v['status']=='pending' and s['state'] in ('ended','handoff_ready')]
    @app.patch('/v1/crm/requests/{request_id}/status')
    def change_status(request_id:str,update:StatusUpdate):
        transitions={'waiting_employee':{'in_progress','waiting_callback','cancelled'},'in_progress':{'waiting_callback','waiting_resolution','resolved','failed','cancelled'},'waiting_callback':{'in_progress','waiting_resolution','cancelled'},'waiting_resolution':{'in_progress','resolved','failed','cancelled'}}
        with store.transaction():
            r=required('request',request_id)
            if update.status not in transitions.get(r['status'],set()): raise HTTPException(409,'invalid status transition')
            r['status_history'].append({'from':r['status'],'to':update.status,'note':update.note,'at':now()});r['status']=update.status;store.put('request',request_id,r);return r
    @app.post('/v1/crm/requests/{request_id}/reviews')
    def review(request_id:str,body:Review):
        with store.transaction():
            r=required('request',request_id)
            if body.turn_id and body.turn_id not in [t['turn_id'] for t in r['transcript']]: raise HTTPException(422,'unknown turn')
            v={'id':uid(),'request_id':request_id,**body.model_dump(),'at':now()};r['reviews'].append(v);store.put('request',request_id,r);store.put('review',v['id'],v);return v
    @app.get('/v1/crm/stats')
    def stats():
        with store.transaction():
            rows=store.all('request');counts={};depts={}
            for r in rows:
                counts[r['status']]=counts.get(r['status'],0)+1;depts[r['department']]=depts.get(r['department'],0)+1
            return {'total':len(rows),'by_status':counts,'by_department':depts,'successful':counts.get('resolved',0),'unsuccessful':counts.get('failed',0),'pending_or_cancelled':len(rows)-counts.get('resolved',0)-counts.get('failed',0)}
    @app.get('/v1/policies')
    def policies():
        from .policy import BASE_POLICIES
        return BASE_POLICIES
    @app.get('/v1/rules')
    def rules():
        with store.transaction(): return store.all('rule')
    @app.post('/v1/rules')
    def propose_rule(body:RuleDraft):
        if body.required_fact not in QUESTIONS[body.category]: raise HTTPException(422,'unsupported field')
        with store.transaction():
            if body.review_id and required('review',body.review_id)['target']!='ai': raise HTTPException(422,'AI review required')
            r={'id':uid(),**body.model_dump(),'status':'draft','created_at':now(),'test_evidence':None};store.put('rule',r['id'],r);return r
    @app.post('/v1/rules/{rule_id}/activate')
    def activate(rule_id:str,test_evidence:str):
        if not test_evidence.strip(): raise HTTPException(422,'test evidence required')
        with store.transaction():
            r=required('rule',rule_id)
            if r['status']!='draft': raise HTTPException(409,'rule is not draft')
            r.update(status='active',activated_at=now(),test_evidence=test_evidence);store.put('rule',rule_id,r);return r
    @app.post('/v1/rules/{rule_id}/retire')
    def retire(rule_id:str,reason:str):
        if not reason.strip(): raise HTTPException(422,'reason required')
        with store.transaction():
            r=required('rule',rule_id)
            if r['status']!='active': raise HTTPException(409,'rule is not active')
            r.update(status='retired',retired_at=now(),retire_reason=reason);store.put('rule',rule_id,r);return r
    return app
