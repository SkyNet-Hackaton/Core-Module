import os,re
import httpx
from .models import Analysis,Fact

class HTTPAI:
    def __init__(self,url): self.url=url
    def analyze(self,text,context,mode,allowed_actions):
        headers={'Authorization':'Bearer '+os.environ['AI_TOKEN']} if os.getenv('AI_TOKEN') else {}
        response=httpx.post(self.url,headers=headers,json={'text':text,'context':context,'mode':mode,'allowed_actions':allowed_actions},timeout=4.0)
        response.raise_for_status()
        return Analysis.model_validate(response.json())

class MockAI:
    """Deterministic synthetic classifier for integration tests, NOT a JEV/LLM."""
    def analyze(self,text,context,mode,allowed_actions):
        t=text.lower().replace('ё','е'); intents=[]; facts=[]
        def add(c):
            if c not in intents: intents.append(c)
        def fact(c,k,v,e=None):
            facts.append(Fact(category=c,key=k,value=v,evidence=e or text))
        if re.search(r'не груз|пропада|пропал|нет интернет|не работа|обрыв|сбой|не ловит|отключил',t):
            add('technical'); fact('technical','symptom', 'нестабильное соединение' if 'пропада' in t else 'нет доступа в интернет')
        if re.search(r'оплат|платеж|деньги|баланс|списан',t):
            add('billing')
            if re.search(r'не дош|не зачис|не отображ|не прош|не поступ',t): fact('billing','payment_status','не зачислен')
            elif re.search(r'на месте|дош|зачислен|вижу|прошел|отображ|поступил',t): fact('billing','payment_status','зачислен')
        if re.search(r'подключ|провести интернет',t): add('connection')
        if re.search(r'оборудован|купить роутер',t): add('equipment')
        if re.search(r'коммерческ|предложение для бизнеса',t): add('commercial')
        if re.search(r'оператор|живого человека|сотрудник',t): add('operator')
        devices=[x for x in ['телефон','ноутбук','компьютер','планшет','телевизор'] if x in t]
        if devices or 'на всех' in t or 'оба устройства' in t:
            add('technical'); fact('technical','devices',', '.join(devices) if devices else 'все устройства' if 'на всех' in t else 'два устройства')
        if 'со вчера' in t: fact('technical','since','со вчерашнего дня')
        if 'через час' in t: fact('technical','goal','восстановить связь перед встречей через час')
        active=context.get('active_category'); pending=context.get('pending_field')
        selected=None
        if re.search(r'с моего|с моей|с интернет|с техничес|сначала интернет',t): selected='technical'
        elif re.search(r'с оплаты|с платеж',t): selected='billing'
        elif re.search(r'с мам|с подключения',t): selected='connection'
        if context.get('state')=='choose_priority' and len(intents)==1: selected=selected or intents[0]
        # A short response is only interpreted against the pending slot.
        if active and pending=='payment_status' and not any(f.key==pending for f in facts):
            if t.strip(' .!') in ('да','виден','зачислен','прошел'): fact(active,pending,'зачислен'); add(active)
            elif t.strip(' .!') in ('нет','не виден','не знаю'): fact(active,pending,'не зачислен' if 'знаю' not in t else 'неизвестно'); add(active)
        if active and pending in ('address','goal','contract','symptom','since') and not intents and t.strip(' .!') not in ('да','нет','не знаю','не помню','не скажу'):
            fact(active,pending,text); add(active)
        if active and pending=='address' and re.search(r'\d',t) and not any(f.key=='address' for f in facts): fact(active,'address',text); add(active)
        if active and pending=='devices' and not devices and t.strip(' .!') in ('не знаю','не помню'): fact(active,'devices','неизвестно'); add(active)
        if active and context.get('state')=='confirm' and re.search(r'дом|улиц|адрес|квартир',t) and re.search(r'\d',t):
            old=context['issues'][active]['facts'].get('address',{}).get('value','')
            correction=re.search(r'дом\s+(\d+[а-яa-z]?)',text,re.I)
            if correction and old and 'улиц' not in t and 'квартир' not in t:
                value=re.sub(r'(дом\s+)\d+[а-яa-z]?',lambda m:m.group(1)+correction.group(1),old,flags=re.I)
            else: value=text
            fact(active,'address',value); add(active)
        answer_id=None
        if re.search(r'как оплатить|способы оплаты',t): answer_id='payment_methods'
        elif 'как подключить' in t: answer_id='connection_info'
        return Analysis(intents=intents,confidence=.95 if intents or selected else .35,action_confidence=.95 if intents or selected else .35,action='answer' if answer_id else 'collect' if intents else 'clarify',selected_category=selected,facts=facts,answer_id=answer_id)

def build_ai():
    url=os.getenv('AI_URL')
    return HTTPAI(url) if url else MockAI()
