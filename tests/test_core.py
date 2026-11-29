import unittest,itertools
from fastapi.testclient import TestClient
from core.api import create_app
from core.adapters import MockAI
from core.guides import allowed_guide
from core.models import Analysis,Fact


class GuideAI(MockAI):
    """Mock classifier plus one allowlisted synthetic guide."""
    def guide(self,text,context):
        return {'guide_id':'guide_internet_one_device','title':'Диагностика: одно устройство',
                'intro':'Проверим устройство и вай-фай.','synthetic':True,
                'steps':['Выключите и снова включите вай-фай на устройстве.',
                         'Отключитесь от сети и подключитесь заново.',
                         'Перезагрузите устройство.']}

class RouterRegressionAI(MockAI):
    def analyze(self,text,context,mode,allowed_actions):
        t=text.lower()
        if 'кошки' in t:
            return Analysis(intents=['other'],confidence=.95,action_confidence=.95,action='clarify')
        if 'роутер' in t or 'оранжев' in t:
            facts=[]
            if 'роутер' in t and ('горит' in t or 'светит' in t): facts.append(Fact(category='equipment',key='indicator_state',value='on',evidence=text))
            if 'оранжев' in t: facts.append(Fact(category='equipment',key='indicator_color',value='orange',evidence=text))
            if context.get('pending_field')=='goal' and 'провер' in t: facts.append(Fact(category='equipment',key='goal',value=text,evidence=text))
            return Analysis(intents=['equipment'],confidence=.95,action_confidence=.95,action='collect',facts=facts)
        return super().analyze(text,context,mode,allowed_actions)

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

    def test_router_indicator_correction_and_secondary_need(self):
        self.client=self.open_client(RouterRegressionAI());self.start('router')
        self.say('Роутер горит',call='router')
        self.say('Оранжевый',call='router')
        self.say('Нет, неправильно: роутер горит оранжевым',call='router')
        state=self.client.get('/v1/calls/router').json()
        self.assertEqual(state['issues']['equipment']['facts']['indicator_color']['value'],'orange')
        self.assertEqual(state['issues']['equipment']['facts']['indicator_state']['value'],'on')
        r=self.say('А ещё у моей кошки Wi-Fi нужен срочно',call='router')
        self.assertEqual(r['state'],'choose_priority')
        self.assertEqual(self.cards(),[])
    def test_speed_up_request_is_acknowledged_and_asks_devices(self):
        r=self.say('Здравствуйте, я вот хочу интернет сделать более мощным')
        self.assertEqual(r['state'],'collect')
        self.assertIn('более высокая скорость',r['text'])
        self.assertIn('устройств',r['text'])
        s=self.client.get('/v1/calls/c1').json()
        self.assertEqual(s['active_category'],'technical')
        self.assertEqual(s['issues']['technical']['facts']['goal']['value'],'сделать интернет быстрее')
        self.assertEqual(s['issues']['technical']['facts']['symptom']['value'],'низкая скорость')
    def test_correction_and_refusal(self):
        self.say('Хочу подключить интернет');self.say('улица Тестовая, дом 12');self.say('Нет, дом 12А');self.assertEqual(len(self.cards()),0)
        self.say('Да');self.assertEqual('улица Тестовая, дом 12А',self.cards()[0]['facts']['address']['value'])
    def test_disconnect_unconfirmed(self):
        self.say('Хочу подключить интернет');self.say('улица Тестовая, дом 12');self.event('call.ended');self.assertEqual(self.cards(),[]);self.assertEqual(len(self.client.get('/v1/crm/drafts').json()),1)
    def test_barge_in(self):
        self.say('Хочу подключить интернет');self.say('улица Тестовая, дом 12');self.event('speech.interrupted');self.say('Да');self.assertEqual(len(self.cards()),0)
    def test_billing(self):
        self.say('Не прошел платеж');self.say('Да');self.assertEqual(self.cards()[0]['department'],'billing')
    def test_repeated_out_of_scope_does_not_offer_an_empty_card(self):
        class ScopeAI(MockAI):
            def analyze(self,text,context,mode,allowed_actions):
                if text.startswith('Посторонний'):
                    if mode=='llm':
                        return Analysis(intents=['other'],confidence=.75,action_confidence=.75,
                                        action='clarify',suggested_reply='clarify_scope')
                    return Analysis(confidence=.3,action='clarify')
                return super().analyze(text,context,mode,allowed_actions)
        self.client=self.open_client(ScopeAI())
        self.start('scope')
        self.assertIn('услугами SkyNet',self.say('Посторонний вопрос','scope')['text'])
        repeated=self.say('Посторонний вопрос ещё раз','scope')
        self.assertEqual(repeated['state'],'identify_intent')
        self.assertNotIn('confirmation_id',repeated)
        self.assertNotIn('confirmation_id',self.say('Да','scope'))
        self.assertEqual(self.cards(),[])
        self.assertEqual(self.say('Не прошел платеж','scope')['state'],'confirm')
    def test_broad_connection_topic_waits_for_details(self):
        self.say('А что нужно')
        reply=self.say('Думаю больше связь')
        self.assertIn('Интернет пропадает',reply['text'])
        self.assertNotIn('confirmation_id',reply)
        self.assertEqual(self.say('Да')['state'],'identify_intent')
        self.assertEqual(self.cards(),[])
        reply=self.say('Нет интернета на ноутбуке')
        self.assertEqual(reply['state'],'confirm')
        self.say('Да, всё верно')
        self.assertEqual(self.cards()[0]['department'],'support')
    def test_equipment_goal_keeps_expanded_answer(self):
        self.start('router')
        self.say('Хочу взять новый роутер, но не знаю, какой подойдёт','router')
        text='Ну, я хочу, чтобы он был мощнее, потому что мне кажется, что интернет какой-то медленный на моём устройстве'
        r=self.say(text,'router')
        self.assertEqual(r['state'],'confirm');self.assertIn('мощнее',r['text']);self.assertNotIn('Осталось уточнить',r['text'])
        s=self.client.get('/v1/calls/router').json()
        self.assertEqual(list(s['issues']),['equipment'])
        self.assertEqual(s['issues']['equipment']['facts']['goal']['value'],text)
        self.say('Да','router');card=self.cards()[0]
        self.assertEqual(card['category'],'equipment');self.assertEqual(card['facts']['goal']['value'],text)
    def test_equipment_goal_router_and_slow_reason_stays_one_issue(self):
        self.start('router2')
        self.say('Хочу взять новый роутер','router2')
        r=self.say('Мне нужен роутер помощнее, потому что интернет медленный','router2')
        self.assertEqual(r['state'],'confirm');self.assertIn('роутер помощнее',r['text'])
        self.assertEqual(list(self.client.get('/v1/calls/router2').json()['issues']),['equipment'])
    def test_equipment_goal_reasks_differently(self):
        self.start('unk')
        self.say('Хочу взять новый роутер','unk')
        r=self.say('Не знаю, какой роутер мне нужен','unk')
        self.assertEqual(r['state'],'collect')
        self.assertNotIn('Что именно нужно выяснить по оборудованию?',r['text'])
        self.assertIn('что нужно сделать или что должно измениться',r['text'])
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
    def test_troubleshoot_answer_expanded_variants(self):
        from core.engine import troubleshoot_answer,normalized
        cases={'Роутер перезагрузил, интернет появился':'yes',
               'Да, всё хорошо':'yes',
               'Стало лучше, но видео ещё тормозит':'partial',
               'Скорость такая же':'no',
               'Не очень хорошо':'no',
               'Пока не знаю':None}
        for text,want in cases.items(): self.assertEqual(troubleshoot_answer(normalized(text)),want,text)
    def test_diagnostic_resolves_without_card(self):
        self.client=self.open_client(GuideAI());self.start('diag')
        r=self.say('Нет интернета на телефоне','diag');self.assertEqual(r['state'],'troubleshoot');self.assertIn('Шаг 1 из 3',r['text'])
        r=self.say('Секунду, проверяю','diag');self.assertEqual(r['state'],'troubleshoot');self.assertIn('подожду',r['text'])
        self.assertEqual(self.client.get('/v1/calls/diag').json()['issues']['technical']['diagnostics']['answers'],[])
        r=self.say('Помогло, спасибо','diag');self.assertEqual(r['action'],'end');self.assertEqual(self.cards(),[])
        s=self.client.get('/v1/calls/diag').json();self.assertEqual(s['issues']['technical']['diagnostics']['outcome'],'resolved')
    def test_diagnostic_qualified_yes_advances_and_resolves(self):
        self.client=self.open_client(GuideAI());self.start('partial')
        self.say('Нет интернета на телефоне','partial')
        r=self.say('Помогло, но связь снова пропала','partial')
        self.assertEqual(r['state'],'troubleshoot');self.assertIn('Шаг 2 из 3',r['text'])
        self.assertIn('не до конца',r['text'])
        r=self.say('Теперь работает','partial');self.assertEqual(r['action'],'end')
        diag=self.client.get('/v1/calls/partial').json()['issues']['technical']['diagnostics']
        self.assertEqual(diag['outcome'],'resolved');self.assertEqual([a['result'] for a in diag['answers']],['partial','yes'])
    def test_diagnostic_accepts_expanded_yes(self):
        self.client=self.open_client(GuideAI());self.start('expanded')
        self.say('Нет интернета на телефоне','expanded')
        r=self.say('Роутер перезагрузил, интернет появился','expanded')
        self.assertEqual(r['action'],'end');self.assertEqual(self.cards(),[])
        diag=self.client.get('/v1/calls/expanded').json()['issues']['technical']['diagnostics']
        self.assertEqual(diag['outcome'],'resolved');self.assertEqual([a['result'] for a in diag['answers']],['yes'])
    def test_diagnostic_accepts_expanded_no(self):
        self.client=self.open_client(GuideAI());self.start('still')
        self.say('Нет интернета на телефоне','still')
        r=self.say('Скорость такая же, ничего не изменилось','still')
        self.assertEqual(r['state'],'troubleshoot');self.assertIn('Шаг 2 из 3',r['text'])
        diag=self.client.get('/v1/calls/still').json()['issues']['technical']['diagnostics']
        self.assertEqual([a['result'] for a in diag['answers']],['no'])
    def test_diagnostic_partial_answer_advances_with_acknowledgement(self):
        self.client=self.open_client(GuideAI());self.start('better')
        self.say('Нет интернета на телефоне','better')
        r=self.say('Стало лучше, но видео ещё тормозит','better')
        self.assertEqual(r['state'],'troubleshoot');self.assertIn('Шаг 2 из 3',r['text'])
        self.assertIn('стало лучше, но не до конца',r['text'])
    def test_last_step_partial_escalates_with_note(self):
        self.client=self.open_client(GuideAI());self.start('lastpartial')
        self.say('Нет интернета на телефоне','lastpartial')
        self.assertIn('Шаг 2 из 3',self.say('Не помогло','lastpartial')['text'])
        self.assertIn('Шаг 3 из 3',self.say('Не помогло','lastpartial')['text'])
        r=self.say('Стало лучше, но всё ещё тормозит','lastpartial')
        self.assertEqual(r['state'],'confirm');self.assertIn('Диагностика помогла частично',r['text'])
        self.say('Да','lastpartial');self.assertEqual(self.cards()[0]['diagnostics']['outcome'],'unresolved')
        self.assertEqual([a['result'] for a in self.cards()[0]['diagnostics']['answers']],['no','no','partial'])
    def test_unclear_answer_does_not_abort_guide(self):
        self.client=self.open_client(GuideAI());self.start('mumble')
        self.say('Нет интернета на телефоне','mumble')
        self.assertIn('что изменилось',self.say('что-то невнятное','mumble')['text'])
        r=self.say('опять невнятное','mumble')
        self.assertEqual(r['state'],'troubleshoot');self.assertIn('Шаг 2 из 3',r['text'])
        diag=self.client.get('/v1/calls/mumble').json()['issues']['technical']['diagnostics']
        self.assertEqual(diag['answers'],[{'step':1,'result':'unclear'}])
        self.assertIn('Шаг 3 из 3',self.say('Не помогло','mumble')['text'])
        r=self.say('Не помогло','mumble');self.assertEqual(r['state'],'confirm')
        self.say('Да','mumble')
        card=self.cards()[0]['diagnostics']
        self.assertEqual([a['step'] for a in card['answers']],[1,2,3])
    def test_diagnostic_failure_escalates_with_evidence(self):
        self.client=self.open_client(GuideAI());self.start('fail')
        self.say('Нет интернета на телефоне','fail')
        self.assertIn('Шаг 2 из 3',self.say('Не помогло','fail')['text'])
        self.assertIn('Шаг 3 из 3',self.say('Не помогло','fail')['text'])
        r=self.say('Не помогло','fail');self.assertEqual(r['state'],'confirm');self.assertIn('Удалённая диагностика не помогла',r['text'])
        r=self.say('Да','fail');self.assertEqual(r['action'],'handoff_ready')
        card=self.cards()[0];self.assertEqual(card['diagnostics']['guide_id'],'guide_internet_one_device');self.assertEqual(card['diagnostics']['outcome'],'unresolved')
        self.assertEqual([a['result'] for a in card['diagnostics']['answers']],['no','no','no'])
    def test_diagnostic_handoff_request_and_allowlist(self):
        self.client=self.open_client(GuideAI());self.start('stop')
        self.say('Нет интернета на телефоне','stop')
        r=self.say('Передайте в поддержку','stop');self.assertEqual(r['state'],'confirm');self.assertIn('Удалённая диагностика не помогла',r['text'])
        self.assertIsNone(allowed_guide({'guide_id':'payment_methods','steps':['x'],'synthetic':True}))
        self.assertIsNone(allowed_guide({'guide_id':'guide_internet_one_device','steps':['x'],'synthetic':False}))

if __name__=='__main__': unittest.main()
