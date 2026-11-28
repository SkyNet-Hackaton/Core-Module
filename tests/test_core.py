import unittest,itertools
from fastapi.testclient import TestClient
from core.api import create_app
from core.adapters import MockAI
from core.models import Analysis

class CoreTests(unittest.TestCase):
    def setUp(self):
        self.client=self.open_client();self.seq=itertools.count();self.start()
    def open_client(self,ai=None):
        client=TestClient(create_app(':memory:',ai));client.__enter__();self.addCleanup(client.__exit__,None,None,None);return client
    def start(self,call='c1'): return self.event('call.started',call=call)
    def event(self,kind,text=None,call='c1',eid=None):
        r=self.client.post('/v1/voice/events',json={'event_id':eid or str(next(self.seq)), 'call_id':call,'type':kind,'text':text});self.assertEqual(r.status_code,200,r.text);return r.json()
    def say(self,text,call='c1',eid=None): return self.event('speech.final',text,call,eid)
    def cards(self): return self.client.get('/v1/crm/requests').json()
    def test_payment_technical(self):
        self.assertIn('Платёж',self.say('После оплаты опять нет интернета')['text'])
        r=self.say('Ага, деньги на месте. Но ни телефон, ни ноутбук не грузят');self.assertEqual(r['state'],'confirm');self.assertEqual(self.cards(),[])
        r=self.say('Да, всё верно',eid='confirm');self.assertEqual(r['action'],'handoff_ready');card=self.cards()[0]
        self.assertEqual(card['department'],'support');self.assertEqual(card['facts']['devices']['value'],'телефон, ноутбук');self.assertEqual(card['secondary_needs'][0]['status'],'clarified')
        self.say('Да, всё верно',eid='confirm');self.assertEqual(len(self.cards()),1)
    def test_two_needs(self):
        self.assertEqual(self.say('Маме хочу провести интернет. А у меня дома он со вчерашнего дня пропадает')['state'],'choose_priority')
        self.assertIn('устройства',self.say('С моего, у меня через час встреча')['text'])
        self.say('На телефоне и ноутбуке');self.say('Да');card=self.cards()[0];self.assertEqual(card['department'],'support');self.assertEqual(card['secondary_needs'][0]['category'],'connection');self.assertEqual(len(self.cards()),1)
        self.say('Да');self.say('улица Тестовая, дом 12');self.say('Да');self.assertEqual({c['department'] for c in self.cards()},{'support','sales'})
    def test_correction_and_refusal(self):
        self.say('Хочу подключить интернет');self.say('улица Тестовая, дом 12');self.say('Нет, дом 12А');self.assertEqual(len(self.cards()),0)
        self.say('Да');self.assertEqual('улица Тестовая, дом 12А',self.cards()[0]['facts']['address']['value'])
    def test_disconnect_unconfirmed(self):
        self.say('Хочу подключить интернет');self.say('улица Тестовая, дом 12');self.event('call.ended');self.assertEqual(self.cards(),[]);self.assertEqual(len(self.client.get('/v1/crm/drafts').json()),1)
    def test_barge_in(self):
        self.say('Хочу подключить интернет');self.say('улица Тестовая, дом 12');self.event('speech.interrupted');self.say('Да');self.assertEqual(len(self.cards()),0)
    def test_billing(self):
        self.say('Не прошел платеж');self.say('Да');self.assertEqual(self.cards()[0]['department'],'billing')
    def test_quality_rule(self):
        self.say('Нет интернета на телефоне');self.say('Да');rid=self.cards()[0]['id'];url=f'/v1/crm/requests/{rid}'
        self.assertEqual(self.client.patch(url+'/status',json={'status':'resolved','note':'x'}).status_code,409)
        self.client.patch(url+'/status',json={'status':'in_progress','note':'Взято в работу'});self.client.patch(url+'/status',json={'status':'failed','note':'Нет адреса'});self.assertEqual(self.client.get('/v1/crm/stats').json()['unsuccessful'],1)
        rev=self.client.post(url+'/reviews',json={'target':'ai','comment':'Нужно спрашивать адрес'}).json()
        rule=self.client.post('/v1/rules',json={'category':'technical','required_fact':'address','reason':'Адрес нужен','review_id':rev['id']}).json()
        self.client.post('/v1/rules/'+rule['id']+'/activate',params={'test_evidence':'demo fixture: address required'});self.start('c2');self.assertIn('адресу',self.say('Нет интернета на телефоне','c2')['text'])
    def test_adapter_failure(self):
        class Broken:
            def analyze(self,*a): raise TimeoutError()
        self.client=self.open_client(Broken());self.start('error');self.say('???','error');self.say('???','error');self.assertEqual(self.cards(),[]);self.say('Да','error');self.assertEqual(self.cards()[0]['department'],'general')
    def test_llm_fallback(self):
        class Hybrid(MockAI):
            def analyze(self,text,context,mode,actions):
                if mode=='jev': return Analysis(confidence=.3,action_confidence=.3)
                return super().analyze(text,context,mode,actions)
        self.client=self.open_client(Hybrid());self.start('llm');self.say('Нет интернета на телефоне','llm');s=self.client.get('/v1/calls/llm').json();self.assertEqual([d['mode'] for d in s['decisions']],['jev','llm'])
if __name__=='__main__': unittest.main()
