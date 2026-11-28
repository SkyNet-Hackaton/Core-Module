"""Run against a fresh, disposable Core DB. Creates synthetic cards/rules.
Voice and employee are simulated HTTP clients; no actual voice/CRM UI.
"""
import os,uuid
from datetime import datetime,timedelta,timezone
import httpx

base=os.getenv('CORE_URL','http://127.0.0.1:8000'); token=os.getenv('DEMO_IDENTITY_TOKEN','')
if not token: raise SystemExit('Set DEMO_IDENTITY_TOKEN to the same test-only value as Core.')
with httpx.Client(base_url=base,timeout=15) as c:
    def request(method,path,body=None,**kw):
        r=c.request(method,path,json=body,**kw);r.raise_for_status();return r.json()
    def event(cid,kind,text=None,**extra):
        payload={'event_id':str(uuid.uuid4()),'call_id':cid,'type':kind,**extra}
        if text is not None:payload['text']=text
        return request('POST','/v1/voice/events',payload)
    def start(phone=None):
        cid='smoke-'+str(uuid.uuid4());event(cid,'call.started',**({'caller_phone':phone} if phone else {}));return cid
    print('health:',request('GET','/health'))
    cid=start('+70000000001')
    request('POST',f'/v1/demo/calls/{cid}/verify',{'contract_id':'DEMO-1001'},headers={'X-Demo-Identity-Token':token})
    r=event(cid,'speech.final','После оплаты опять нет интернета');assert r['state']=='collect'
    r=event(cid,'speech.final','Ага, деньги на месте. Но ни телефон, ни ноутбук не грузят');assert r['state']=='confirm'
    r=event(cid,'speech.final','Да, всё верно');assert r['action']=='handoff_ready' and r['department']=='support';rid=r['request_id']
    url=f'/v1/crm/requests/{rid}';card=request('GET',url);assert card['contract']['id']=='DEMO-1001' and card['confirmation_status']=='confirmed'
    print('PASS confirmed support card, verified synthetic contract, payment vs technical')
    event(cid,'handoff.connected',request_id=rid);event(cid,'call.ended') # simulated Voice adapter only
    request('POST',url+'/callback',{'scheduled_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),'note':'Демонстрационный обратный звонок'})
    request('PATCH',url+'/status',{'status':'in_progress','note':'Сотрудник принял обращение'})
    emp=request('POST',url+'/employee-turns',{'event_id':'1','speaker':'employee','text':'Проверяю состояние линии.'})
    request('POST',url+'/employee-turns',{'event_id':'2','speaker':'client','text':'Связь восстановилась.'})
    request('PATCH',url+'/status',{'status':'resolved','note':'Клиент подтвердил восстановление связи'})
    request('POST',url+'/reviews',{'target':'employee','comment':'Учебная проверка результата','turn_id':emp['turn_id']})
    print('PASS simulated handoff, callback appointment, employee transcript, resolution, review')
    # Second official scenario before introducing a new required field.
    cid2=start();r=event(cid2,'speech.final','Маме хочу провести интернет. А у меня дома он со вчерашнего дня пропадает');assert r['state']=='choose_priority'
    event(cid2,'speech.final','С моего, у меня через час встреча');event(cid2,'speech.final','На телефоне и ноутбуке');r=event(cid2,'speech.final','Да');rid2=r['request_id'];event(cid2,'speech.final','Нет, спасибо');event(cid2,'call.ended')
    card2=request('GET',f'/v1/crm/requests/{rid2}');assert card2['priority']=='high' and card2['department']=='support'
    assert any(x['call_id']==cid2 and x['category']=='connection' for x in request('GET','/v1/crm/drafts'))
    print('PASS two needs separated, high priority, unconfirmed draft')
    # Demonstrate quality feedback with an actual before/after assertion, not an automatic evaluation.
    rev=request('POST',f'/v1/crm/requests/{rid2}/reviews',{'target':'ai','comment':'В учебном регламенте требуется адрес сбоя'})
    rule=request('POST','/v1/rules',{'category':'technical','required_fact':'address','reason':'Уточнять адрес для диагностики','review_id':rev['id']})
    request('POST',f"/v1/rules/{rule['id']}/activate",params={'test_evidence':'test_rule_retirement_snapshot + manually approved synthetic smoke'})
    cid3=start();r=event(cid3,'speech.final','Нет интернета на телефоне');assert r['state']=='collect' and 'адресу' in r['text'];event(cid3,'call.ended')
    request('POST',f"/v1/rules/{rule['id']}/retire",params={'reason':'Smoke cleanup: retire synthetic rule'})
    print('PASS quality feedback: new conversation requests address; rule retired after smoke')
    print('PASS HTTP integration smoke (synthetic clients, no real voice or AI)')
