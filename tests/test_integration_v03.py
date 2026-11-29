import unittest,itertools
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient
from core.api import create_app
from core.adapters import MockAI
from core.models import Analysis, Fact

class IntegrationTests(unittest.TestCase):
    def setup_client(self,token='demo-test-token',ai=None):
        self.client=TestClient(create_app(':memory:',ai or MockAI(),identity_token=token))
        self.client.__enter__();self.addCleanup(self.client.__exit__,None,None,None)
        self.seq=itertools.count()
    def event(self,kind,text=None,phone=None,call='c1',expected=200):
        body={'event_id':str(next(self.seq)),'call_id':call,'type':kind,'text':text}
        if phone: body['caller_phone']=phone
        r=self.client.post('/v1/voice/events',json=body);self.assertEqual(r.status_code,expected,r.text);return r.json()
    def start(self,phone=None,call='c1'):return self.event('call.started',phone=phone,call=call)
    def say(self,text,call='c1'):return self.event('speech.final',text,call=call)
    def session(self,call='c1'):return self.client.get('/v1/calls/'+call).json()
    def verify(self,cid='DEMO-1001',token='demo-test-token',call='c1',status=200):
        r=self.client.post(f'/v1/demo/calls/{call}/verify',json={'contract_id':cid},headers={'X-Demo-Identity-Token':token});self.assertEqual(r.status_code,status,r.text);return r.json()
    def card(self):return self.client.get('/v1/crm/requests').json()[0]
    def ready(self):self.say('Нет интернета на телефоне');self.say('Да');return self.card()
    def test_match_is_not_verification(self):
        self.setup_client();r=self.start('+70000000001');self.assertNotIn('Анна',r['text']);s=self.session();self.assertEqual(s['identity']['lookup_status'],'matched');self.assertEqual(s['identity_status'],'unverified');self.assertNotIn('candidate_contract_ids',s);self.assertNotIn('verified_snapshot',s)
        card=self.ready();self.assertIsNone(card['customer']);self.assertIsNone(card['contract']);self.assertEqual(card['internal_facts'],{})
    def test_verified_context_separate_from_customer_report(self):
        self.setup_client();self.start('+70000000001');self.verify();self.say('После оплаты опять нет интернета');self.say('Ага, деньги на месте. Но ни телефон, ни ноутбук не грузят');self.say('Да');c=self.card();self.assertEqual(c['customer']['id'],'demo-customer-01');self.assertEqual(c['contract']['id'],'DEMO-1001');self.assertEqual(c['internal_facts']['latest_payment_status']['source'],'demo_internal_api');self.assertEqual(c['secondary_needs'][0]['facts']['payment_status']['source'],'client_report');self.assertEqual(c['identity_status'],'verified')
    def test_ambiguous_contract_and_wrong_scope(self):
        self.setup_client();self.start('+70000000002');self.assertEqual(self.session()['identity']['candidate_count'],2);self.verify(status=403);self.verify('DEMO-2002');self.assertEqual(self.ready()['contract']['id'],'DEMO-2002')
    def test_unknown_caller_can_still_submit(self):
        self.setup_client();self.start('+70000000099');self.assertEqual(self.session()['identity']['lookup_status'],'not_found');self.verify(status=403);self.assertEqual(self.ready()['identity_status'],'unverified')
    def test_invalid_token_and_late_verification(self):
        self.setup_client();self.start('+70000000001');self.verify(token='wrong',status=403);self.say('Нет интернета на телефоне');self.verify(status=409);self.say('Да');self.verify(status=409)
    def test_verifier_disabled_by_default(self):
        self.setup_client(token='');self.start('+70000000001');self.verify(status=503)
    def test_connection_not_linked_to_caller_contract(self):
        self.setup_client();self.start('+70000000001');self.verify();self.say('Хочу подключить интернет');self.say('улица Тестовая, дом 12');self.say('Нет, дом 12А');self.say('Да');c=self.card();self.assertIsNone(c['contract']);self.assertEqual(c['address_check']['max_speed_mbps'],100);self.assertEqual(c['address_check']['source'],'demo_internal_api')
    def test_unrecognized_address_unknown(self):
        self.setup_client();r=self.client.get('/v1/demo/availability',params={'address':'неизвестный адрес'}).json();self.assertEqual(r['availability'],'unknown');self.assertIsNone(r['max_speed_mbps']);self.assertTrue(r['synthetic'])
    def test_rag_reference_allowlist(self):
        class AI(MockAI):
            def analyze(self,*args):
                a=super().analyze(*args);a.source_ids=['payment_methods','connection_info','https://evil.invalid','payment_methods'];a.suggested_reply='Компенсация 5000 рублей';return a
        self.setup_client(ai=AI());self.start();self.say('Не прошел платеж');self.assertNotIn('5000',self.say('Да')['text']);c=self.card();self.assertEqual(c['knowledge_refs'],['payment_methods']);self.assertNotIn('evil',str(c));self.assertEqual(len(self.client.get('/v1/knowledge/catalog').json()),11)
    def test_callback_and_employee_quality_lifecycle(self):
        self.setup_client();self.start();c=self.ready();url='/v1/crm/requests/'+c['id'];body={'scheduled_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),'note':'Перезвонить'}
        self.assertEqual(self.client.post(url+'/callback',json={'scheduled_at':'2025-01-01T10:00:00Z','note':'x'}).status_code,422)
        self.assertEqual(self.client.post(url+'/callback',json={'scheduled_at':'2099-01-01T10:00:00','note':'x'}).status_code,422)
        r=self.client.post(url+'/callback',json=body);self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['status'],'waiting_callback')
        turn={'event_id':'emp-1','speaker':'employee','text':'Проверяю состояние линии'}
        self.assertEqual(self.client.post(url+'/employee-turns',json=turn).status_code,409)
        self.assertEqual(self.client.patch(url+'/status',json={'status':'in_progress','note':'Взято в работу'}).status_code,200)
        t=self.client.post(url+'/employee-turns',json=turn).json();self.assertEqual(t,self.client.post(url+'/employee-turns',json=turn).json());self.assertEqual(self.client.post(url+'/employee-turns',json={**turn,'text':'другая реплика'}).status_code,409)
        self.assertEqual(self.client.post(url+'/employee-turns',json={'event_id':'emp-2','speaker':'client','text':'Интернет работает'}).status_code,200)
        self.assertEqual(self.client.patch(url+'/status',json={'status':'resolved','note':'Проверено клиентом'}).status_code,200)
        self.assertEqual(self.client.post(url+'/reviews',json={'target':'employee','comment':'Проверено','turn_id':t['turn_id']}).status_code,200)
        final=self.client.get(url).json();self.assertEqual(len(final['employee_transcript']),2);self.assertEqual(final['callback']['status'],'closed');self.assertEqual(self.client.get('/v1/crm/stats').json()['successful'],1);self.assertEqual(self.client.post(url+'/callback',json=body).status_code,409)
    def test_caller_phone_only_on_start(self):
        self.setup_client();self.start();self.event('speech.final','Нет интернета',phone='+70000000001',expected=422)
    def test_ai_context_has_no_identity_values(self):
        class AI(MockAI):
            captured=[]
            def analyze(self,text,context,mode,actions):
                self.captured.append(context);return super().analyze(text,context,mode,actions)
        ai=AI();self.setup_client(ai=ai);self.start('+70000000001');self.verify();self.say('Нет интернета');self.say('На телефоне');ctx=ai.captured[-1];self.assertIn('verified_context',ctx);self.assertNotIn('Анна',str(ctx));self.assertNotIn('DEMO-1001',str(ctx));self.assertNotIn('+70000000001',str(ctx))
    def test_verified_caller_different_address_not_linked(self):
        self.setup_client();rule=self.client.post('/v1/rules',json={'category':'technical','required_fact':'address','reason':'test'}).json();self.client.post('/v1/rules/'+rule['id']+'/activate',params={'test_evidence':'test'})
        self.start('+70000000001');self.verify();self.say('Нет интернета на телефоне');self.say('улица Тестовая, дом 12А');self.say('Да');c=self.card();self.assertIsNone(c['contract']);self.assertEqual(c['internal_scope'],'reported_scope_mismatch');self.assertEqual(c['internal_facts'],{})

if __name__=='__main__': unittest.main()
