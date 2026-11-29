import math,os,re
import httpx
from .models import Analysis,Fact

class HTTPAI:
    def __init__(self,url):
        self.url=url
        self.llm_timeout=float(os.getenv('CORE_LLM_TIMEOUT','4.0'))
        if not math.isfinite(self.llm_timeout) or self.llm_timeout<=0:
            raise ValueError('CORE_LLM_TIMEOUT must be a finite positive number of seconds')
        self.guide_url=os.getenv('AI_GUIDE_URL') or (url.split('/v1/',1)[0]+'/v1/guide' if '/v1/' in url else url.rstrip('/')+'/v1/guide')
    def _headers(self):
        return {'Authorization':'Bearer '+os.environ['AI_TOKEN']} if os.getenv('AI_TOKEN') else {}
    def analyze(self,text,context,mode,allowed_actions):
        timeout=self.llm_timeout if mode=='llm' else 4.0
        response=httpx.post(self.url,headers=self._headers(),json={'text':text,'context':context,'mode':mode,'allowed_actions':allowed_actions},timeout=timeout)
        response.raise_for_status()
        return Analysis.model_validate(response.json())
    def guide(self,text,context):
        # Short deadline: a diagnostic is an optional enhancement, never a pause.
        response=httpx.post(self.guide_url,headers=self._headers(),json={'text':text,'context':context},timeout=float(os.getenv('AI_GUIDE_TIMEOUT','1.5')))
        response.raise_for_status()
        return response.json().get('guide')

class MockAI:
    """Deterministic synthetic classifier for integration tests, NOT a JEV/LLM."""
    def analyze(self,text,context,mode,allowed_actions):
        t=text.lower().replace('ё','е'); intents=[]; facts=[]
        def add(c):
            if c not in intents: intents.append(c)
        def fact(c,k,v,e=None):
            facts.append(Fact(category=c,key=k,value=v,evidence=e or text))
        speed_up=bool(
            re.search(r'мощн|скорост|быстр|усил|ускор|повыс|увелич|побольше|побыстрее',t)
            and re.search(r'хоч|хотел|нужн|надо|можно|сдела|подключ|перей|переход|повыс|увелич|усил|ускор|дайте|добав',t)
            and not re.search(r'роутер|маршрутизатор|оборудован|приставк',t))
        # A pending free-text goal must not swallow a bare color/indicator word
        # or a too-short fragment: «Оранжевый» is not a customer goal.
        GOAL_JUNK=re.compile(r'^(?:оранжев\w*|красн\w*|зелён\w*|зелен\w*|жёлт\w*|желт\w*|бел\w*|син\w*|голуб\w*|горит\w*|мигает\w*|мига\w*|лампочк\w*|индикатор\w*|не знаю|не помню|не скажу|не уверен|да|нет)\b|^.{0,3}$',re.I)
        # Mirror of the AI-module fix: a technical complaint needs BOTH a
        # connectivity cue and a trouble word (or an explicit speed complaint),
        # and a canned symptom requires an explicit connectivity phrase, so
        # «пропал звук» and «работает, но пропал звук» cannot invent one.
        conn_cue=re.search(r'интернет\w*|инет\w*|сеть|связ\w*|вай[- ]?фай|wi-?fi|сигнал\w*|трафик\w*|сайт\w*|страниц\w*|не груз|не открыва\w*|скорост\w* (?:упал\w*|пада\w*|низк\w*)|(?:низк\w*|медленн\w*) скорост',t)
        trouble=re.search(r'пропада\w*|пропал\w*|исчез\w*|обрыв\w*|сбой\w*|не ловит|отключил\w*|отвалил\w*|не работа\w*|не груз|тормоз\w*|лагает\w*|медленн\w*|буфериз\w*|скорост\w* (?:пада|упал|низк)|медленн|\bнет\b',t)
        if (conn_cue and trouble) or speed_up:
            add('technical')
            if re.search(r'пропада|обрыв',t): symptom='нестабильное соединение'
            elif speed_up or re.search(r'скорост\w* (?:пада|упал|низк)|медленн|тормоз|долго груз|плохо груз|буфериз|лагает',t): symptom='низкая скорость'
            elif re.search(r'нет интернета|нет доступа|нет связи|интернет\w*.{0,30}не работа\w*|не работа\w*.{0,30}интернет|не груз\w* сайт\w*|не открыва\w*',t): symptom='нет доступа в интернет'
            else: symptom=None
            if symptom: fact('technical','symptom',symptom)
            if speed_up: fact('technical','goal','сделать интернет быстрее')
        if re.search(r'оплат|платеж|деньги|баланс|списан',t):
            add('billing')
            if re.search(r'не дош|не зачис|не отображ|не прош|не поступ',t): fact('billing','payment_status','не зачислен')
            elif re.search(r'на месте|дош|зачислен|вижу|прошел|отображ|поступил',t): fact('billing','payment_status','зачислен')
        if re.search(r'подключ|провести интернет|провести сеть|домой интернет|(?:хоч|нужен|надо|сдела).{0,35}(?:домой|в квартиру|в дом|новый адрес)',t) and not speed_up and not re.search(r'подключен.*не работа|подключение пропад|не хочу подключ',t): add('connection')
        if re.search(r'оборудован|роутер|маршрутизатор|приставк',t) and not re.search(r'не работа|пропада|обрыв',t): add('equipment')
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
        # Same policy as the AI slot extractor: a pending goal hears the expanded
        # answer, and a soft speed reason does not fork a second issue.
        if active and pending=='goal':
            answer=t.strip(' .!'); raw=text.strip(' .!')
            soft=re.search(r'медленн|тормоз|долго груз|плохо груз|буфериз|лагает|скорост\w* (?:пада|упал|низк)',t)
            hard=re.search(r'не груз|пропада|пропал|нет интернет|не работа|обрыв|сбой|не ловит|отключил',t)
            if active!='technical' and soft and not hard and re.search(r'потому что|так как|из-за|поэтому',t) and set(intents)<={active,'technical'}:
                intents=[c for c in intents if c!='technical']
            if (answer and not re.match(r'(?:не знаю|не помню|не скажу|не уверен)',answer)
                    and not GOAL_JUNK.match(answer)
                    and not (set(intents)-{active,'technical'})):
                fact(active,'goal',raw); add(active)
        # A short response is only interpreted against the pending slot.
        if active and pending=='payment_status' and not any(f.key==pending for f in facts):
            if t.strip(' .!') in ('да','виден','зачислен','прошел'): fact(active,pending,'зачислен'); add(active)
            elif t.strip(' .!') in ('нет','не виден','не знаю'): fact(active,pending,'не зачислен' if 'знаю' not in t else 'неизвестно'); add(active)
        if active and pending in ('address','goal','contract','symptom','since') and not intents and t.strip(' .!') not in ('да','нет','не знаю','не помню','не скажу'):
            fact(active,pending,text); add(active)
        if active and pending=='address' and re.search(r'\d',t) and not any(f.key=='address' for f in facts):
            clean=text.strip(' .!')
            for _ in range(3):
                new=re.sub(r'^(?:ну|и|думаю|да|давайте|так|короче|говор\w*|домой|адрес|мой|наш|вот)\b[,\s]*','',clean,flags=re.I)
                if new==clean: break
                clean=new
            fact(active,'address',clean or text); add(active)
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
    def guide(self,text,context):
        # Base mock intentionally has no guides, so existing dialog tests keep
        # their documented confirm-then-card flow. Guide tests subclass this.
        return None

def build_ai():
    url=os.getenv('AI_URL')
    return HTTPAI(url) if url else MockAI()
