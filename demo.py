import json,itertools
from fastapi.testclient import TestClient
from core.api import create_app
seq=itertools.count()
def event(call,kind,text=None):
    r=client.post('/v1/voice/events',json={'event_id':f'e{next(seq)}','call_id':call,'type':kind,'text':text});r.raise_for_status();return r.json()
with TestClient(create_app(':memory:')) as client:
    for call,dialogue in [('payment',['После оплаты опять нет интернета','Ага, деньги на месте. Но ни телефон, ни ноутбук не грузят','Да, всё верно']),('two-needs',['Маме хочу провести интернет. А у меня дома он со вчерашнего дня пропадает','С моего, у меня через час встреча','На телефоне и ноутбуке','Да','Нет, спасибо'])]:
        print('\n===',call,'===');print('AI:',event(call,'call.started')['text'])
        for line in dialogue:
            r=event(call,'speech.final',line); print('Клиент:',line);print('AI:',r['text'],'|',r['state'],r['action'])
        event(call,'call.ended')
    print('\n=== Карточки CRM ===');print(json.dumps(client.get('/v1/crm/requests').json(),ensure_ascii=False,indent=2))
    print('\n=== Неподтвержденные черновики ===');print(json.dumps(client.get('/v1/crm/drafts').json(),ensure_ascii=False,indent=2))
