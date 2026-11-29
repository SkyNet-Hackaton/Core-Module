import os,json,sqlite3,threading,hashlib,hmac,time
import httpx
from datetime import datetime,timezone
from contextlib import contextmanager, asynccontextmanager
from fastapi import FastAPI,HTTPException,Header,Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from .models import VoiceEvent,StatusUpdate,Review,RuleDraft,DemoVerification,CallbackSchedule,EmployeeTurn
from .internal import DemoInternalSystems
from .knowledge import catalog,with_card_sources
from .engine import Engine,uid,now
from .policy import redact
from .adapters import build_ai
from .config import QUESTIONS,DEPARTMENTS,HIGH,LOW
from .infra import CallLocks, Access, log_http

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

def create_app(path=None,ai=None,identity_token=None,auth_enabled=None,auth_tokens=None):
    access=Access(auth_enabled,auth_tokens)
    call_locks=CallLocks()
    ai_health_url=os.getenv("AI_HEALTH_URL", "")
    internal=DemoInternalSystems()
    engine=Engine(ai or build_ai(),internal)
    token=identity_token if identity_token is not None else os.getenv("DEMO_IDENTITY_TOKEN", "")
    store=None
    @asynccontextmanager
    async def lifespan(app):
        nonlocal store
        store=Store(path or os.getenv('CORE_DB','core.sqlite3'))
        try: yield
        finally:
            store.close();store=None
    app=FastAPI(title='SkyNet Core Module',version='0.4.0',lifespan=lifespan)
    @app.middleware('http')
    async def access_and_log(request:Request,call_next):
        started=time.perf_counter();status=500
        try:
            response=access.reject(request)
            if response is None: response=await call_next(request)
            status=response.status_code
            return response
        finally:
            log_http(request,status,started)
    origins=[x.strip() for x in os.getenv('CORE_CORS_ORIGINS','').split(',') if x.strip()]
    if origins:
        app.add_middleware(CORSMiddleware,allow_origins=origins,allow_methods=['GET','POST','PATCH'],allow_headers=['Content-Type','X-Demo-Identity-Token','Authorization'])
    def required(k,i):
        v=store.get(k,i)
        if v is None: raise HTTPException(404,f'{k} not found')
        return v
    @app.get('/health')
    def health(): return {'status':'ok','ai_adapter':type(engine.ai).__name__,'thresholds':{'high':HIGH,'low':LOW},'data':'synthetic_demo'}
    @app.get('/health/live')
    def live(): return {'status':'ok'}
    @app.get('/health/ready')
    def ready():
        checks={'database':'ok','ai':'not_checked' if ai_health_url=='' else 'ok'}
        try:
            with store.transaction(): store.db.execute('SELECT 1').fetchone()
        except Exception: checks['database']='unavailable'
        if ai_health_url:
            try:
                headers={'Authorization':'Bearer '+os.environ['AI_TOKEN']} if os.getenv('AI_TOKEN') else {}
                r=httpx.get(ai_health_url,headers=headers,timeout=2.0);r.raise_for_status()
                if r.json().get('status')!='ok': checks['ai']='unavailable'
            except Exception: checks['ai']='unavailable'
        ok='unavailable' not in checks.values()
        return JSONResponse({'status':'ok' if ok else 'degraded','checks':checks},status_code=200 if ok else 503)
    @app.post('/v1/voice/events')
    def events(event:VoiceEvent):
        if event.caller_phone is not None and event.type!='call.started': raise HTTPException(422,'caller_phone only accepted on call.started')
        if event.type=='speech.final' and not (event.text and event.text.strip()): raise HTTPException(422,'speech.final requires text')
        payload=event.model_dump(exclude_none=True)
        fingerprint=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        payload.pop('caller_phone',None)
        if 'text' in payload: payload['text']=redact(payload['text'])
        def replay():
            existing=store.get('event',event.event_id)
            if existing:
                if (existing.get('fingerprint') != fingerprint if 'fingerprint' in existing else {k:v for k,v in existing['payload'].items() if v is not None}!=payload): raise HTTPException(409,'event_id reused with different payload')
                return existing['response']
        # All session writers use the same call lock. DB snapshots/commits are short;
        # never hold the store lock or a SQLite transaction during external AI calls.
        with call_locks.hold(event.call_id):
            with store.transaction():
                cached=replay()
                if cached is not None: return cached
                s=store.get('session',event.call_id)
                if event.type=='call.started':
                    if s: raise HTTPException(409,'call already exists')
                    rules=[r for r in store.all('rule') if r['status']=='active']
                else:
                    if not s: raise HTTPException(404,'call not found')
                    if s['state']=='ended' and event.type!='call.ended': raise HTTPException(409,'call ended')
                    if event.type.startswith('handoff.'):
                        if s['state'] not in ('handoff_ready','handoff_failed') or event.request_id!=s.get('handoff_target'): raise HTTPException(409,'handoff not requested for this card')
                    if s['state']=='handoff_connected' and event.type!='call.ended': raise HTTPException(409,'call already transferred')
            if event.type=='call.started':
                s,response=engine.start(event,rules);card=None
            else:
                response,card=engine.process(s,event)
            with store.transaction():
                # Another call might have attempted the same global event ID while AI ran.
                cached=replay()
                if cached is not None: return cached
                if card: store.put('request',card['id'],card)
                # Reload latest CRM rows; never overwrite concurrent employee edits.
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
        with store.transaction():
            s=required('session',call_id);s.pop('candidate_contract_ids',None);return s
    @app.post('/v1/demo/calls/{call_id}/verify')
    def verify(call_id:str,body:DemoVerification,x_demo_identity_token:str|None=Header(default=None)):
        # In production this must be replaced by a trusted identity service.
        if not token: raise HTTPException(503,'demo verifier disabled')
        if not x_demo_identity_token or not hmac.compare_digest(token,x_demo_identity_token): raise HTTPException(403,'demo verifier token required')
        with call_locks.hold(call_id),store.transaction():
            s=required('session',call_id)
            if s['state'] not in ('identify_intent','collect','choose_priority') or s['request_ids'] or s.get('identity_status')=='verified':
                raise HTTPException(409,'verification only before confirmation or handoff')
            if body.contract_id not in s.get('candidate_contract_ids',[]): raise HTTPException(403,'contract outside caller match')
            s['verified_snapshot']=internal.verified_snapshot(body.contract_id)
            s['identity_status']='verified';s['identity'].update(method='trusted_demo_event',verified_at=now(),synthetic=True)
            store.put('session',call_id,s)
            return {'call_id':call_id,'identity_status':'verified','method':'trusted_demo_event','synthetic':True}
    @app.get('/v1/demo/availability')
    def availability(address:str):
        if not address.strip() or len(address)>500: raise HTTPException(422,'invalid address')
        return internal.availability(address)
    @app.get('/v1/knowledge/catalog')
    def knowledge_catalog(): return catalog()
    @app.get('/v1/crm/requests')
    def requests(department:str|None=None,status:str|None=None):
        with store.transaction(): return [with_card_sources(r) for r in store.all('request') if (not department or r['department']==department) and (not status or r['status']==status)]
    @app.get('/v1/crm/requests/{request_id}')
    def request(request_id:str):
        with store.transaction(): return with_card_sources(required('request',request_id))
    @app.get('/v1/crm/drafts')
    def drafts():
        with store.transaction(): return [{'call_id':s['call_id'],'category':c,'facts':v['facts'],'confirmation_status':'unconfirmed'} for s in store.all('session') for c,v in s['issues'].items() if v['status']=='pending' and s['state'] in ('ended','handoff_ready')]
    @app.patch('/v1/crm/requests/{request_id}/status')
    def change_status(request_id:str,update:StatusUpdate):
        transitions={'waiting_employee':{'in_progress','waiting_callback','cancelled'},'in_progress':{'waiting_callback','waiting_resolution','resolved','failed','cancelled'},'waiting_callback':{'in_progress','waiting_resolution','cancelled'},'waiting_resolution':{'in_progress','resolved','failed','cancelled'}}
        with store.transaction():
            r=required('request',request_id)
            if update.status not in transitions.get(r['status'],set()): raise HTTPException(409,'invalid status transition')
            r['status_history'].append({'from':r['status'],'to':update.status,'note':redact(update.note),'at':now()});r['status']=update.status
            if r.get('callback',{} ) and r['callback']['status']=='scheduled' and update.status!='waiting_callback':
                r['callback']['status']='cancelled' if update.status=='cancelled' else 'closed';r['callback']['closed_at']=now()
            store.put('request',request_id,r);return r
    @app.post('/v1/crm/requests/{request_id}/callback')
    def schedule_callback(request_id:str,body:CallbackSchedule):
        dt=body.scheduled_at
        if dt.tzinfo is None or dt.utcoffset() is None or dt<=datetime.now(timezone.utc): raise HTTPException(422,'future timestamp with UTC offset required')
        with store.transaction():
            r=required('request',request_id)
            if r['status'] not in ('waiting_employee','in_progress','waiting_resolution','waiting_callback'): raise HTTPException(409,'request is closed')
            r['status_history'].append({'from':r['status'],'to':'waiting_callback','note':redact(body.note),'at':now()})
            r['status']='waiting_callback';r['callback']={'scheduled_at':dt.astimezone(timezone.utc).isoformat(),'note':redact(body.note),'created_at':now(),'status':'scheduled'}
            store.put('request',request_id,r);return r
    @app.post('/v1/crm/requests/{request_id}/employee-turns')
    def employee_turn(request_id:str,body:EmployeeTurn):
        with store.transaction():
            r=required('request',request_id);turns=r.setdefault('employee_transcript',[])
            fingerprint=hashlib.sha256(json.dumps(body.model_dump(),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            key=f'{request_id}:{body.event_id}';existing=store.get('employee_event',key)
            if existing:
                if existing['fingerprint']!=fingerprint: raise HTTPException(409,'event_id reused with different payload')
                return existing['turn']
            if r['status']!='in_progress': raise HTTPException(409,'take request in progress first')
            if not body.text.strip(): raise HTTPException(422,'empty employee turn')
            turn={'turn_id':uid(),'speaker':body.speaker,'text':redact(body.text),'at':now()}
            turns.append(turn);store.put('request',request_id,r);store.put('employee_event',key,{'fingerprint':fingerprint,'turn':turn});return turn
    @app.post('/v1/crm/requests/{request_id}/reviews')
    def review(request_id:str,body:Review):
        with store.transaction():
            r=required('request',request_id)
            if body.turn_id and body.turn_id not in [t['turn_id'] for t in r['transcript']+r.get('employee_transcript',[])]: raise HTTPException(422,'unknown turn')
            v={'id':uid(),'request_id':request_id,**body.model_dump(),'comment':redact(body.comment),'at':now()};r['reviews'].append(v);store.put('request',request_id,r);store.put('review',v['id'],v);return v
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
