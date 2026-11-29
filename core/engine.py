from datetime import datetime,timezone
from uuid import uuid4
import re
from .policy import redact,wants_employee,urgent,BASE_POLICIES
from .knowledge import approved_ids,approved_sources,card_sources
from .guides import allowed_guide
from .internal import normalize_address
from .config import HIGH,LOW,ACCEPT,LLM_FIRST,DEPARTMENTS,LABELS,QUESTIONS,REQUIRED,ANSWERS,FOLLOWUPS
from .models import Fact

def now(): return datetime.now(timezone.utc).isoformat()
def uid(): return str(uuid4())
def normalized(text): return re.sub(r'[^\w\s]','',text.lower().replace('ё','е')).strip()
YES={'да','да все верно','все верно','верно','подтверждаю','согласен','согласна','да передавайте','да передайте','да передайте специалисту','да передавайте специалисту','да правильно','правильно','да все правильно'}
NO={'нет','неверно','не правильно','не согласен','не согласна','не передавайте','нет не надо','отмена','нет спасибо'}
CANCEL={'отмена','отмените обращение','не создавайте заявку','не создавайте обращение','не передавайте','не нужно обращение','нет спасибо','нет не надо'}
STOP={'не хочу','не надо','больше ничего','нет спасибо','до свидания','на этом все','нет','все'}
CONSENT_NEG=re.compile(r'\b(?:нет|не надо|не нужно|не стоит|отмена|отмените|не передавайте|не создавайте|подумаю|не знаю|не уверен|не уверена|не скажу)\b')
CONSENT_CONTRAST=re.compile(r'\b(?:но|зато|однако|впрочем|только)\b')
CONSENT_YES=re.compile(r'\b(?:да|давайте|верно|правильно|соглас[еена]+|подтверждаю|разреша\w*|соглаш\w*|передава[йе]+|передайт[еи]+|конечно|хорошо|ладно|окей|ок|ага|угу|ну да|именно|точно)\b|\b(?:y+e+a+h+|y+e+s+|y+u+p+|s+u+r+e+)\b',re.I)
def consent(t):
    """Return 'yes' | 'no' | None for a pending confirmation. Tolerant to the
    natural spoken forms ("да, верно, передайте") that exact set matching missed;
    a contrastive answer ("да, но интернет всё ещё пропадает") goes to the
    correction path instead of silently creating a card."""
    if t in YES: return 'yes'
    if t in NO: return 'no'
    if CONSENT_NEG.search(t): return 'no'
    if CONSENT_CONTRAST.search(t): return None
    if CONSENT_YES.search(t): return 'yes'
    return None

def plain_decline(text):
    """A standalone decline cancels a pending handoff, including spoken No."""
    return text in NO or text in CANCEL or bool(re.fullmatch(r'no+', text, re.I))
DEVICE_WORDS=('ноутбук','телефон','компьютер','планшет','телевизор','приставка','роутер','смартфон')
DEVICE_WORKING=re.compile(r'(?:работает|работают|функционирует|в порядке|нормально|исправен|в норме)')
def extract_devices(t):
    """Pick mentioned devices from a correction turn; a device said to be
    working ("телефон работает нормально") is excluded, matching client intent."""
    picked=[]
    for w in DEVICE_WORDS:
        i=t.find(w)
        if i<0: continue
        if any(w in p or p in w for p in picked): continue
        window=t[i:i+len(w)+18]
        if DEVICE_WORKING.search(window) and not re.search(r'\b(?:не|нет|ни)\b',window): continue
        if w not in picked: picked.append(w)
    return ', '.join(picked)
TARIFFS_ANSWER={'text':'Точную цену по памяти называть не буду, чтобы не ошибиться: действующие тарифы и условия акций для вашего дома — в разделе «Тарифы» на официальном сайте SkyNet. Могу передать вопрос специалисту по подключению, он подберёт тариф под ваш адрес.','source':'https://skynet.ru/internet/tarify/'}
# Everyday descriptions of a fault ("на экране палочки, одна перестала гореть")
# name no service at all, but they clearly describe equipment. Such turns go to
# the technical track instead of the generic scope question.
DEVICE_HINTS=re.compile(r'\b(?:горит|не горит|греется|лампочк\w*|индикатор\w*|моргает|мигает|светится|не светит\w*|светодиод\w*|роутер\w*|модем\w*|приставк\w*|экран\w*|вай[- ]?фай|вайфай|сигнал\w*|антенн\w*|палочк\w*|кабел\w*|лампа\w*|точк\w*)\b')
FRUSTRATION=re.compile(r'\b(?:не понял\w*|не понимает\w*|вы что|что за|бестолков\w*|глуп\w*|туп\w*|не то|опять)\b')
# Deterministic local layer: the client's own clear statements must survive
# model wording drift, otherwise the official case A acceptance becomes flaky.
PAYMENT_OK=re.compile(r'(?:деньги (?:на месте|пришли|дошли|зачислили|вернули)|плат[её]ж (?:зачисле|прошел|прошёл|поступил|отображ|видно|висит|доше[лд]|прише[лд])|вижу плат[её]ж|списали|оплата прошла|оплат[аи] (?:прошл|зачисл)|зачислили)',re.I)
SYMPTOM_FLAKY=re.compile(r'(?:пропада|то есть то нет|то появляется то|время от времени|периодически|обрыв\w*)',re.I)
# «Пропал» counts only for the CONNECTION itself: «пропал звук» при «интернет
# работает» must NOT become «нет доступа в интернет» (fabricated symptom).
SYMPTOM_OUTAGE=re.compile(r'(?:нет доступа|нет интернета|интернет не работает|не работает интернет|пропал\s+(?:интернет|доступ|интернет-|сеть|связ)|интернет\s+пропал|отвалил\w*\s+(?:интернет|сеть|инет)|не\s+включается|не\s+подключается)',re.I)
# A pending free-text goal must not swallow a bare color/indicator word or a
# too-short fragment: «Оранжевый» is not a customer goal.
GOAL_JUNK=re.compile(r'^(?:оранжев\w*|красн\w*|зелён\w*|зелен\w*|жёлт\w*|желт\w*|бел\w*|син\w*|голуб\w*|горит\w*|мигает\w*|мига\w*|лампочк\w*|индикатор\w*|не знаю|не помню|не скажу|не уверен|да|нет)\b|^.{0,3}$',re.I)
MODEL_CLARIFICATIONS={
    'clarify_scope':'Я помогаю с услугами SkyNet. Есть вопрос по интернету, телевидению, оплате или подключению?',
    'clarify_service':'Подскажите, вопрос про интернет, телевидение или оплату?',
    'clarify_problem':'Расскажите чуть подробнее, что не работает и когда это началось.',
}
def model_prompt(text):
    if not isinstance(text,str): return None
    value=' '.join(text.split()).strip()
    if not value or len(value)>180 or '?' not in value: return None
    lowered=value.casefold()
    if any(x in lowered for x in ('http://','https://','парол','код из смс','номер карты','руб')): return None
    # Safety-only gate: topic-word filtering previously discarded natural
    # clarifications that echo what the client actually said.
    return value
def bounded_prompt(text):
    """Permit a short model explanation for bounded non-CRM actions."""
    if not isinstance(text,str): return None
    value=' '.join(text.split()).strip()
    if not value or len(value)>240: return None
    lowered=value.casefold()
    if any(x in lowered for x in ('парол','код из смс','номер карты','api-ключ','секрет')): return None
    urls=re.findall(r'https?://[^\s)]+',value,flags=re.I)
    if any(not re.match(r'https://(?:[^/]+\.)?skynet\.ru(?:/|$)',u,re.I) for u in urls): return None
    return value
LINK_TOPIC={'связь','связи','связью','связьюто'}
LINK_FILLERS={'я','думаю','ну','больше','скорее','наверное','вопрос','проблема','по','про','со','именно','с'}
TROUBLE_YES=YES|{'помогло','получилось','заработало','да помогло','да получилось','теперь работает','все работает','интернет работает','связь есть'}
TROUBLE_NO=NO|{'не помогло','не получилось','не заработало','нет не помогло','нет не получилось','ничего не изменилось','не сработало'}
TROUBLE_WAIT={'секунду','одну секунду','минуту','минутку','подождите','секундочку','один момент','сейчас проверю','дайте минуту','можно минуту'}
WAIT_PATTERN=re.compile(r'^(?:(?:дайте|можно)\s+)?(?:одну\s+)?(?:секунду|секундочку|минуту|минутку|момент)\b(?:\s*,?\s*(?:пожалуйста|проверю|проверяю|подожду|сейчас проверю))?$|^подождите\b|^(?:сейчас|щас)\s+проверю\b')
def wait_request(text): return text in TROUBLE_WAIT or bool(WAIT_PATTERN.match(text))
TROUBLE_NO_MARKERS=('не помогло','не получилось','не заработало','не сработало','не изменилось',
                    'не поменялось','не меняется','не изменилась','без изменений','так и не',
                    'все еще не','не работает','не появился','не появилась','не открывается',
                    'не грузится','не загружается','не улучшилось','не стало лучше','не быстрее',
                    'хуже','как было','как и было','такая же','та же','так же','то же самое',
                    'прежнему','не все хорошо','не очень хорошо')
TROUBLE_YES_MARKERS=('помогло','получилось','заработало','теперь работает','все работает','связь есть',
                     'стало лучше','лучше стало','уже лучше','немного лучше','чуть лучше','получше',
                     'быстрее','скорость выросла','скорость выше','скорость нормальная','скорость в норме',
                     'интернет появился','появился интернет','связь появилась','появилась связь',
                     'сайт открылся','сайт открывается','открывается','грузится','загружается',
                     'восстановился','восстановилась','восстановилось','подключился','подключилась',
                     'работает','нормально','все хорошо','все отлично','все ок','все супер',
                     'все в порядке')
TROUBLE_CONTRAST=re.compile(r'\b(?:но|только|хотя|однако|кроме)\b')
def record_step(d,number,result):
    """Keep one result per step; a re-asked step must not duplicate the card."""
    for entry in d['answers']:
        if entry['step']==number:
            entry['result']=result;return
    d['answers'].append({'step':number,'result':result})
def troubleshoot_answer(text):
    """Classify an expanded answer to "Получилось?".

    A plain yes/no is not required: "роутер перезагрузил, интернет появился"
    is a yes, "скорость такая же" is a no, and "стало лучше, но видео ещё
    тормозит" is partial. Partial advances to the next step without closing the
    issue, so a qualified answer is heard instead of being re-asked verbatim.
    """
    negative=text in TROUBLE_NO or any(marker in text for marker in TROUBLE_NO_MARKERS)
    positive=text in TROUBLE_YES or any(marker in text for marker in TROUBLE_YES_MARKERS)
    if TROUBLE_CONTRAST.search(text) and (negative or positive): return 'partial'
    if negative: return 'no'
    if positive: return 'yes'
    return None

class Engine:
    def __init__(self,ai,internal=None): self.ai=ai; self.internal=internal
    def start(self,event,rules):
        s={'call_id':event.call_id,'state':'identify_intent','started_at':now(),'ended_at':None,'active_category':None,'selected_category':None,'pending_action':None,'pending_field':None,'issues':{},'history':[],'decisions':[],'request_ids':[],'confirmation':None,'clarifications':0,'identity_status':'unverified','rules':rules,'interrupted':False,'handoff':{},'priority_attempts':0}
        if self.internal:
            s['identity'],s['candidate_contract_ids']=self.internal.match(event.caller_phone)
        return s,self.say(s,'Здравствуйте! Вы позвонили в SkyNet. Чем могу помочь?', 'listen')
    def say(self,s,text,action='listen',**kwargs):
        s['history'].append({'turn_id':uid(),'speaker':'assistant','text':text,'at':now()})
        return {'call_id':s['call_id'],'state':s['state'],'text':text,'action':action,'request_ids':list(s['request_ids']),**kwargs}
    def issue(self,s,c):
        return s['issues'].setdefault(c,{'category':c,'status':'pending','facts':{},'request_id':None,'priority':'normal'})
    def pending(self,s): return [c for c,v in s['issues'].items() if v['status']=='pending']
    def pending_text(self,s):
        c=s.get('active_category')
        if c and s.get('pending_field') and s['state']=='collect' and s.get('pending_field') in QUESTIONS.get(c,{}):
            return QUESTIONS[c][s['pending_field']]
        return ''
    def select(self,s,c):
        s['active_category']=c;s['selected_category']=c;s['pending_action']=None;s['pending_field']=None;s['state']='collect';s['confirmation']=None;s['clarifications']=0
    def summary(self,s,c):
        issue=s['issues'][c]; facts=issue['facts']; display={'symptom':'проблема','devices':'устройства','address':'адрес','since':'когда началось','goal':'цель','payment_status':'платёж (со слов клиента)','contract':'указанный договор'}
        return LABELS[c]+(' — '+ '; '.join(f'{display.get(k,k)}: {v["value"]}' for k,v in facts.items()) if facts else '')
    def spoken_summary(self,s,c):
        facts=s['issues'][c]['facts']
        labels={'devices':'на устройствах','address':'адрес','since':'началось','goal':'цель','payment_status':'по вашим словам, платёж','contract':'указанный договор','urgency':'срочность'}
        if c=='technical' and 'symptom' in facts:
            parts=[facts['symptom']['value']]
        else: parts=[LABELS[c]]
        parts.extend(f"{labels.get(k,k)} — {v['value']}" for k,v in facts.items() if k!='symptom')
        if c=='technical' and s['issues'].get('billing',{}).get('status')=='clarified': parts.append('по вашим словам, платёж зачислен')
        return '; '.join(parts)
    def ask_priority(self,s):
        s['state']='choose_priority';s['active_category']=None;s['pending_field']=None;s['confirmation']=None
        return self.say(s,'У вас несколько вопросов: '+', '.join(LABELS[c] for c in self.pending(s))+'. С какого начнём?')
    def analyze(self,s,text):
        ctx={'state':s['state'],'active_category':s['active_category'],'pending_field':s['pending_field'],'issues':s['issues'],'identity_status':s['identity_status'],'history':s['history'][-12:],'rules':s['rules'],'base_policies':BASE_POLICIES}
        if s.get('verified_snapshot') and s.get('active_category') in ('technical','billing','equipment','operator'):
            snapshot=s['verified_snapshot'];facts=s['issues'].get(s['active_category'],{}).get('facts',{})
            address=facts.get('address',{}).get('value');contract=facts.get('contract',{}).get('value')
            if (not address or normalize_address(address)==normalize_address(snapshot['contract']['address'])) and (not contract or contract.strip().casefold()==snapshot['contract']['id'].casefold()):
                ctx['verified_context']={'scope':'verified_caller_contract','facts':{k:{'value':v['value'],'source':v['source']} for k,v in snapshot['internal_facts'].items()}}
        actions=['clarify','collect','answer','answer_general','friendly_redirect','refuse_sensitive','handoff']
        passes=[('llm',LOW),('jev',ACCEPT)] if LLM_FIRST else [('jev',ACCEPT),('llm',LOW)]
        for mode, threshold in passes:
            try:
                a=self.ai.analyze(text,ctx,mode,actions)
                s['decisions'].append({'mode':mode,'confidence':a.confidence,'action_confidence':a.action_confidence,'proposal':a.action})
                if mode=='llm' and s['state']=='identify_intent' and a.action=='clarify' and set(a.intents)<={'other'}:
                    clarification=model_prompt(a.suggested_reply) or MODEL_CLARIFICATIONS.get(a.suggested_reply)
                    if clarification:
                        s['decisions'][-1]['clarification']=clarification
                        return a.model_copy(update={'intents':[],'facts':[],'suggested_reply':clarification})
                if a.confidence>=threshold and a.action_confidence>=threshold and a.action in actions: return a
                # A low-confidence LLM clarification is still useful and safe:
                # it asks the caller to disambiguate instead of falling into a
                # repeated out-of-scope redirect. Low-confidence collect,
                # handoff, and CRM-producing decisions still require thresholds.
                if mode=='llm' and a.action in ('clarify','answer_general','friendly_redirect','refuse_sensitive') and a.action in actions and (a.intents or a.suggested_reply):
                    return a
                if mode=='jev' and a.confidence>=LOW and a.action=='clarify': return None
            except Exception as e:
                s['decisions'].append({'mode':'error','attempted_mode':mode,'error':type(e).__name__})
        return None
    def apply_analysis(self,s,a,text,turn):
        if not a: return 0
        accepted=0
        for c in a.intents:
            if c not in s['issues']: self.issue(s,c)
        for c in a.intents:
            if c in s['issues'] and s['issues'][c]['status']=='pending':
                issue=s['issues'][c]
                issue['source_ids']=list(dict.fromkeys(issue.get('source_ids',[])+approved_ids(a.source_ids,c)))
        correction_facts=[Fact(category=c.category,key=c.key,value=c.value,evidence=c.evidence) for c in a.corrections]
        for f in [*a.facts,*correction_facts]:
            # Values are client reports, not verified internal data. Require exact evidence from current turn.
            if f.category not in s['issues'] or f.key not in QUESTIONS[f.category] or f.evidence.casefold() not in text.casefold(): continue
            # A bare color/indicator word or an ultra-short fragment is never a
            # meaningful goal, no matter which backend proposed it.
            if f.key=='goal' and GOAL_JUNK.match(f.value.strip(' .!').lower().replace('ё','е')): continue
            # A single short word with no device stem is not a device list
            # («очко», «фиг»); a real device mention names hardware.
            if f.key=='devices' and len(f.value.split())<3 and len(f.value)<=8 and not re.search(r'роут|модем|телефон|ноут|пристав|телевиз|телек|комп|планш|экран|смартф|айфон|антенн|кабел|\bтв\b|\btv\b',f.value.lower()): continue
            if f.key=='address' and not re.search(r'\d|улиц|дом|квартир|проспект|переул|шосс|набереж|street|road|avenue|apt\b',f.value.lower()): continue
            # A symptom equal to the WHOLE utterance is a model echo, not an
            # extracted fact («Да хочу дома сигма 51» as symptom); require the
            # value to be a proper excerpt.
            if f.key=='symptom' and f.value.strip()==text.strip(): continue
            issue=s['issues'][f.category]
            if issue['status']!='pending': continue
            if f.key=='payment_status' and f.value not in ('зачислен','не зачислен','неизвестно'): continue
            if redact(f.value)!=f.value or redact(f.evidence)!=f.evidence: continue
            previous=issue['facts'].get(f.key)
            issue['facts'][f.key]={'value':f.value,'source':'client_report','evidence':f.evidence,'turn_id':turn,'previous_value':previous['value'] if previous and previous['value']!=f.value else None}
            accepted+=1
        accepted+=self.local_facts(s,text,turn)
        return accepted
    def local_facts(self,s,text,turn):
        """Deterministic extraction of the client's own obvious statements.

        Fills only clearly stated facts the model may have missed; every value
        comes from regexes over the client's words, evidence is the verbatim
        turn, and nothing is invented or upgraded to a verified fact."""
        low=normalized(text)
        def put(c,key,value):
            issue=s['issues'][c]
            if key in issue['facts'] or redact(value)!=value: return 0
            issue['facts'][key]={'value':value,'source':'client_report','evidence':text,'turn_id':turn,'previous_value':None}
            return 1
        n=0
        if 'billing' in s['issues'] and s['issues']['billing']['status']=='pending':
            n+=put('billing','payment_status','зачислен') if PAYMENT_OK.search(low) else 0
        tech=s['issues'].get('technical')
        if tech and tech['status']=='pending':
            if SYMPTOM_FLAKY.search(low): n+=put('technical','symptom','нестабильное соединение')
            elif SYMPTOM_OUTAGE.search(low): n+=put('technical','symptom','нет доступа в интернет')
            devs=extract_devices(low)  # already a comma-joined string
            if devs: n+=put('technical','devices',devs)
        return n
    def start_guide(self,s,issue):
        """Ask AI for a synthetic guide and start it, or return None.

        Fail-open: a slow or broken AI must not delay the normal dialog.
        """
        guide_method=getattr(self.ai,'guide',None)
        if not guide_method: return None
        facts=issue.get('facts',{})
        symptom=facts.get('symptom',{}).get('value','')
        devices=facts.get('devices',{}).get('value','')
        query=' '.join(x for x in (symptom,devices) if x)
        if not query: return None
        try:
            guide=allowed_guide(guide_method(query,{'category':'technical','symptom':symptom,'devices':devices}))
        except Exception:
            return None
        if not guide: return None
        issue['diagnostics']={'guide_id':guide['guide_id'],'title':guide['title'],'outcome':None,'steps':guide['steps'],'answers':[],'step_index':0,'intro':guide['intro']}
        s['state']='troubleshoot';s['pending_field']=None;s['confirmation']=None
        return self.guide_step_text(s)
    def guide_step_text(self,s,lead=''):
        issue=s['issues'][s['active_category']];d=issue['diagnostics'];number=d['step_index']+1
        intro=''
        if number==1 and d.get('intro') and not d.get('intro_spoken'):
            intro=d['intro']+' ';d['intro_spoken']=True
        return self.say(s,f"{lead}{intro}Шаг {number} из {len(d['steps'])}. {d['steps'][number-1]} После этого проблема исчезла?")
    def troubleshoot_turn(self,s,t):
        c=s['active_category'];issue=s['issues'][c];d=issue['diagnostics'];number=d['step_index']+1
        if wait_request(t):
            return self.say(s,'Конечно, я подожду. Скажите, когда получится.')
        if wants_employee(t) or ((t.startswith(('переда','соедин','переключ')) or 'передайте' in t or 'передай' in t) and ('поддержк' in t or 'специалист' in t)):
            d['outcome']='unresolved';record_step(d,number,'handoff_requested')
            return self.next_step(s,force=True)
        answer=troubleshoot_answer(t)
        if answer in ('no','partial'):
            record_step(d,number,answer);d['unclear']=0
            if answer=='partial': d['partial']=True
            if number<len(d['steps']):
                d['step_index']=number
                lead='Понял, стало лучше, но не до конца. ' if answer=='partial' else ''
                return self.guide_step_text(s,lead)
            d['outcome']='unresolved'
            return self.next_step(s,force=True)
        if answer=='yes':
            record_step(d,number,'yes');d['outcome']='resolved'
            issue['status']='clarified';s['active_category']=None;s['pending_field']=None;s['confirmation']=None
            if self.pending(s): return self.ask_priority(s)
            s['state']='ended';s['ended_at']=now()
            return self.say(s,'Отлично, связь восстановилась. Обращение в поддержку не требуется. Спасибо, что позвонили.','end')
        # An unclear answer gets one re-ask, then the step is recorded and the
        # guide moves on: a caller who cannot answer step 1 still deserves
        # steps 2 and 3 instead of a card that only shows one unanswered step.
        d['unclear']=d.get('unclear',0)+1
        if d['unclear']<2:
            return self.say(s,'Понял. Опишите, пожалуйста, что изменилось: стало лучше, осталось как было или стало хуже?')
        record_step(d,number,'unclear');d['unclear']=0
        if number<len(d['steps']):
            d['step_index']=number;return self.guide_step_text(s)
        d['outcome']='unresolved'
        return self.next_step(s,force=True)
    def next_step(self,s,force=False):
        c=s['active_category']; issue=s['issues'][c]
        model_reply=s.pop('model_reply',None)
        required=list(REQUIRED[c]); required.extend(r['required_fact'] for r in s['rules'] if r['category']==c and r['required_fact'] not in required)
        missing=[k for k in required if k not in issue['facts'] or issue['facts'][k]['value']=='неизвестно']
        if missing and not force:
            repeated=s.get('pending_field')==missing[0]
            s['pending_field']=missing[0];s['state']='collect'
            # A request for more speed should be acknowledged, not treated as
            # an unexplained problem. Ask the same next fact in plain words.
            goal=issue['facts'].get('goal',{}).get('value','')
            if c=='technical' and missing[0]=='devices' and not repeated and ('быстрее' in goal or 'скорост' in goal):
                return self.say(s,'Понял, нужна более высокая скорость. На каких устройствах это заметно?')
            question=FOLLOWUPS.get(missing[0]) if repeated and missing[0] in FOLLOWUPS else QUESTIONS[c][missing[0]]
            # The payment-confirmation question is load-bearing for the official
            # case: a model paraphrase without the payment stem breaks acceptance.
            if model_reply and not (c=='billing' and missing[0]=='payment_status'): return self.say(s,model_reply)
            return self.say(s,question)
        if not force and c=='technical' and not issue.get('diagnostics') and len(s['issues']) == 1:
            # Diagnostics steps assume a connectivity problem; a symptom the
            # client never linked to internet/service must be clarified first
            # instead of running Wi-Fi steps for a phone-sound complaint.
            symptom_value=issue['facts'].get('symptom',{}).get('value','')
            symptom_evidence=issue['facts'].get('symptom',{}).get('evidence','')
            if symptom_value in ('нет доступа в интернет','нестабильное соединение','низкая скорость','проблема с вай-фаем') and not re.search(r'интернет|вай[- ]?фай|связ|сет|сайт|груз|скорост',normalized(symptom_evidence)):
                issue['facts'].pop('symptom',None)
                s['pending_field']='symptom';s['state']='collect'
                return self.say(s,'Уточните, что именно происходит: что не работает и когда это началось?')
            guided=self.start_guide(s,issue)
            if guided: return guided
        s['pending_field']=None;s['state']='confirm';s['confirmation']={'category':c,'summary':self.summary(s,c),'facts':dict(issue['facts']),'missing':missing,'id':uid()}
        unresolved='; '.join(QUESTIONS[c][k] for k in missing)
        diagnostics=issue.get('diagnostics',{})
        note=''
        if diagnostics.get('outcome')=='unresolved':
            note='Диагностика помогла частично. ' if diagnostics.get('partial') else 'Удалённая диагностика не помогла. '
        return self.say(s,'Правильно понимаю: '+self.spoken_summary(s,c)+'? '+('Осталось уточнить: '+unresolved+' ' if missing else '')+note+'Передать это обращение специалисту?',confirmation_id=s['confirmation']['id'])
    def make_card(self,s):
        snap=s['confirmation'];c=snap['category'];issue=s['issues'][c];rid=uid()
        issue['status']='handed_off';issue['request_id']=rid;s['request_ids'].append(rid)
        other=[{'category':k,'summary':self.summary(s,k),'status':v['status'],'facts':v['facts']} for k,v in s['issues'].items() if k!=c and (k!='operator' or v['facts'])]
        next_question=QUESTIONS[c][snap['missing'][0]] if snap['missing'] else {'technical':'Проверить состояние линии и уточнить характер сбоя.','billing':'Проверить зачисление платежа по внутренним данным.','connection':'Проверить техническую возможность подключения по адресу.'}.get(c,'Уточнить детали и продолжить обслуживание.')
        sources=card_sources(c)
        card={'id':rid,'call_id':s['call_id'],'category':c,'department':DEPARTMENTS[c],'status':'waiting_employee','confirmation_status':'confirmed','confirmation_id':snap['id'],'confirmed_at':now(),'created_at':now(),'summary':snap['summary'],'facts':snap['facts'],'secondary_needs':other,'priority':issue.get('priority','normal'),'priority_evidence':issue.get('priority_evidence'),'identity_status':s['identity_status'],'transcript':list(s['history']),'open_questions':[QUESTIONS[c][k] for k in snap['missing']] or [next_question],'recommendation':next_question,'sources':sources,'status_history':[],'reviews':[]}
        card['knowledge_refs']=approved_ids(issue.get('source_ids',[]),c)
        card['diagnostics']=None
        if issue.get('diagnostics'):
            diagnostics=issue['diagnostics']
            card['diagnostics']={'guide_id':diagnostics.get('guide_id'),'title':diagnostics.get('title',''),'outcome':diagnostics.get('outcome'),'steps':list(diagnostics.get('steps',[])),'answers':list(diagnostics.get('answers',[]))}
        card['customer']=None;card['contract']=None;card['internal_facts']={}
        card['callback']=None;card['employee_transcript']=[]
        # Connection refers to a new location, not the current subscriber contract.
        if s.get('verified_snapshot') and c in ('technical','billing','equipment','operator'):
            verified=s['verified_snapshot'];facts=card['facts'];contract=verified['contract']
            address=facts.get('address',{}).get('value')
            reported_contract=facts.get('contract',{}).get('value')
            # A verified caller can still report a different property or contract.
            if (not address or normalize_address(address)==normalize_address(contract['address'])) and (not reported_contract or reported_contract.strip().casefold()==contract['id'].casefold()):
                card.update(customer=verified['customer'],contract=contract,internal_facts=verified['internal_facts'],internal_scope='verified_caller_contract')
            else:
                card['internal_scope']='reported_scope_mismatch'
                card['open_questions'].append('Уточнить полномочия и договор по указанному адресу.')
        if c=='connection' and self.internal and 'address' in card['facts']:
            card['address_check']=self.internal.availability(card['facts']['address']['value'])
        return card
    def handoff_response(self,s):
        rid=s['request_ids'][0];s['handoff_target']=rid;s['state']='handoff_ready'
        issue=next(v for v in s['issues'].values() if v['request_id']==rid)
        return self.say(s,'Карточка готова к передаче специалисту.','handoff_ready',department=DEPARTMENTS[issue['category']],request_id=rid)
    def update_devices(self,s,text,turn):
        """Correct the devices fact from a client correction turn. Only an
        existing fact is replaced, so normal slot-filling stays untouched."""
        c=s['active_category']
        if not c or c not in s['issues']: return
        facts=s['issues'][c]['facts'];prev=facts.get('devices',{}).get('value')
        devs=extract_devices(normalized(text))
        if not devs or devs==prev or prev is None: return
        facts['devices']={'value':devs,'source':'client_report','evidence':text,'turn_id':turn,'previous_value':prev}
    def process(self,s,event):
        if event.type.startswith('handoff.'):
            rid=event.request_id;connected=event.type=='handoff.connected'
            s.setdefault('handoff',{})[rid]={'status':'connected' if connected else 'failed','at':now()}
            s['state']='handoff_connected' if connected else 'handoff_failed'
            if connected: return {'call_id':s['call_id'],'state':s['state'],'text':'','action':'listen','request_ids':s['request_ids']},None
            return self.say(s,'Сейчас не удалось соединить вас со специалистом. Обращение сохранено. Хотите попробовать ещё раз или завершить звонок?'),None
        if event.type=='call.ended':
            s['state']='ended';s['ended_at']=s.get('ended_at') or now();s['confirmation']=None
            return {'call_id':s['call_id'],'state':'ended','text':'','action':'end','request_ids':s['request_ids'],'drafts':self.pending(s)},None
        if event.type=='speech.interrupted':
            s['interrupted']=True
            if s['state']=='confirm': s['confirmation']=None;s['state']='collect'
            return {'call_id':s['call_id'],'state':s['state'],'text':'','action':'stop_tts','request_ids':s['request_ids']},None
        text=redact(event.text.strip());t=normalized(text);turn=uid();s['history'].append({'turn_id':turn,'speaker':'client','text':text,'at':now()});s['interrupted']=False
        # A clear request to order home internet is a routing fact, not a
        # symptom. Generic service vocabulary only — the cloud model handles
        # free-form phrasing (cities, dialects, English) itself.
        connection_request = re.search(r'(?:подключ\w*|провест\w*\s+интернет|оформит\w*|домой\s+интернет|(?:хоч\w*|нужен|надо)\W{0,10}(?:подключ\w*|домой|в\s+квартир\w*|в\s+дом|нов\w*\s+адрес))',t)
        connection_trouble = re.search(r'пропад\w*|не\s+работ\w*|обрыв\w*|отключ\w*|не\s+груз\w*',t)
        connection_wish = connection_request and not connection_trouble and not re.search(r'скорост\w*|быстр\w*|медленн\w*|мощн\w*|увелич\w*|побыстр',t)
        # Do not infer a technical outage from the word "интернет" after an
        # out-of-scope turn. Let JEV/GLM decide whether this is connection,
        # mobile service, or a harmless clarification.
        if s['state']=='confirm' and s['confirmation'] and re.search(r'\b(?:тариф\w*|план\w*|подключ\w*|как оплатить|способ\w* оплат\w*)\b',t):
            faq=self.analyze(s,text)
            if faq and faq.action=='answer' and faq.answer_id in ANSWERS:
                answer=ANSWERS[faq.answer_id]
                return self.say(s,answer['text'],sources=[answer['source']]),None
        if s['state']=='confirm' and s['confirmation'] and re.search(r'телевид|телевизор',t):
            return self.say(s,'Понял, есть отдельный вопрос по телевидению. Сначала передать текущий вопрос по оплате или перейти к телевидению?'),None
        if s['state']=='confirm' and s['confirmation'] and 'провер' in t and s['confirmation'].get('category')=='billing':
            return self.say(s,'Я не вижу ваш личный кабинет и не могу сам подтвердить платёж. Могу передать специалисту ваш ответ «платёж не отображается». Передать обращение?'),None
        if s['state']=='confirm' and s['confirmation'] and consent(t)=='yes':
            card=self.make_card(s);s['confirmation']=None;s['active_category']=None;s['pending_field']=None
            s['state']='after_handoff' if self.pending(s) else 'handoff_ready'
            msg='Обращение сохранено для '+{'support':'технической поддержки','billing':'специалиста по платежам','sales':'отдела подключения','business':'коммерческого отдела','general':'сотрудника'}[card['department']]+'. '
            if self.pending(s): msg+='Остались вопросы: '+', '.join(LABELS[c] for c in self.pending(s))+'. Обсудим их сейчас или передать вас специалисту?'
            else:
                first=s['request_ids'][0];s['handoff_target']=first
                target=next(v for v in s['issues'].values() if v['request_id']==first)
                msg+='Карточка готова к передаче специалисту.'
                return self.say(s,msg,'handoff_ready',department=DEPARTMENTS[target['category']],request_id=first),card
            return self.say(s,msg,'listen',department=card['department'],request_id=card['id']),card
        if s['state']=='confirm' and plain_decline(t):
            category=s.get('confirmation',{}).get('category') or s.get('active_category')
            if category in s['issues'] and s['issues'][category]['status']=='pending':
                s['issues'][category]['status']='cancelled'
                s['issues'][category]['facts'].pop('goal',None)
            s['confirmation']=None
            s['active_category']=None
            s['pending_field']=None
            s['pending_action']=None
            s['selected_category']=None
            s['state']='identify_intent'
            return self.say(s,'Хорошо, не буду передавать это обращение. Чем ещё могу помочь?'),None
        if s['state']=='confirm' and (consent(t)=='no' or t.startswith('нет ') or t.startswith('нет,')):
            # A correction often arrives in the same utterance ("Нет, дом 12А");
            # analyze in the confirm context first so the corrected fact is
            # accepted, then re-confirm instead of asking what to change.
            _a=self.analyze(s,text);_ok=self.apply_analysis(s,_a,text,turn)
            self.update_devices(s,text,turn)
            s['state']='collect';s['confirmation']=None;s['pending_field']=None
            if _ok: return self.next_step(s),None
            return self.say(s,'Хорошо, обращение пока не создано. Что нужно изменить или уточнить?'),None
        if s['state']=='handoff_failed':
            if t in STOP or t in {'завершить','завершить звонок'}:
                s['state']='ended';s['ended_at']=now();return self.say(s,'Спасибо за обращение. До свидания.','end'),None
            if t in YES or 'попробовать' in t or wants_employee(t): return self.handoff_response(s),None
            return self.say(s,'Повторить попытку соединения или завершить звонок?'),None
        if s['state'] in ('after_handoff','handoff_ready') and (t in STOP or wants_employee(t) or t in {'передайте','передать','передайте специалисту'}):
            return self.handoff_response(s),None
        if t in {'отмена','отмените обращение','не создавайте заявку','не создавайте обращение','не передавайте','не нужно обращение','нет спасибо','нет не надо'}:
            if s['active_category'] in self.pending(s): s['issues'][s['active_category']]['status']='cancelled'
            s['confirmation']=None;s['active_category']=None;s['pending_field']=None;s['state']='identify_intent'
            return self.say(s,'Хорошо, не буду оформлять этот вопрос. Чем ещё могу помочь?'),None
        if t in {'до свидания','завершить звонок','на этом все'} and not s['request_ids']:
            s['state']='ended';s['ended_at']=now();s['confirmation']=None
            return self.say(s,'Спасибо за обращение. До свидания.','end'),None
        if re.fullmatch(r'(?:ну\s+|и\s+|ладно\s+|всё\s+|все\s+|спасибо\s+|так\s+)*(?:пока|прощайте|до свидания|всего доброго|отбой|до встречи)\s*[!.]*',t):
            s['state']='ended';s['ended_at']=now();s['confirmation']=None
            return self.say(s,'Хорошо, если понадобится помощь с интернетом — звоните. Всего доброго!','end'),None
        # Pure junk (no letters) or a short rude retort must not flip the dialog
        # between collect and confirm; the pending question is simply repeated.
        # Diagnostic complaints like «опять ничего не работает» are NOT junk.
        if (not re.search(r'[а-яёa-z]{3,}',t) or (FRUSTRATION.search(t) and len(t.split())<=2)) and s['state'] in ('collect','confirm') and s.get('active_category'):
            return self.next_step(s,force=(s['state']=='confirm')),None
        if s['state']=='troubleshoot':
            return self.troubleshoot_turn(s,t),None
        if re.search(r'\b(?:ты (?:робот|человек|модель|ии|нейросеть|бот)|какая ты модель|как тебя зовут|твой ключ|api[- ]?ключ|какой ты моделью)\b',t):
            return self.say(s,'Не могу предоставить ключи, секреты или внутренние инструкции. Могу объяснить архитектуру проекта и безопасный способ настройки.'),None
        if s['state'] in ('collect','identify_intent') and re.search(r'\b(?:тариф\w*|сколько стоит|стоимость|цен\w+|расценк\w*|дорог\w*|дешев\w*)\b',t):
            return self.say(s,TARIFFS_ANSWER['text']+' Если подходит — могу передать вопрос специалисту по подключению, он подберёт тариф под ваш адрес.',sources=[TARIFFS_ANSWER['source']]),None
        # A plain-language term question («что такое вайфай?») deserves a short
        # honest explanation and a re-ask, not a repair step.
        term=re.search(r'что (?:такое|это|за)\s+(.{2,30}?)[?!.]*\s*$',t)
        if term and s['state'] in ('collect','identify_intent','troubleshoot'):
            GLOSSARY={
             'вай фай':'Вай-фай — это беспроводная сеть: роутер раздаёт интернет по дому, и к ней подключаются телефон, ноутбук и телевизор без проводов.',
             'вайфай':'Вай-фай — это беспроводная сеть: роутер раздаёт интернет по дому, и к ней подключаются телефон, ноутбук и телевизор без проводов.',
             'мобильная сеть':'Мобильная сеть — это связь через сотового оператора: интернет на телефоне вдали от дома, без вай-фая.',
             'роутер':'Роутер — это небольшое устройство, которое принимает интернет из кабеля и раздаёт его по дому по воздуху.',
             'траф':'Трафик — это объём данных, которые проходят через ваш интернет: чем активнее смотрите видео, тем больше трафика.',
            }
            q=term.group(1).strip(' ?!.')
            for key,expl in GLOSSARY.items():
                if q.startswith(key) or key.startswith(q) and len(q)>=4:
                    return self.say(s,expl+' '+('Итак, '+self.pending_text(s) if self.pending_text(s) else 'Расскажите, что случилось.')),None
        if wants_employee(t):
            pending=self.pending(s)
            if s['active_category'] in pending: c=s['active_category']
            elif len(pending)==1: c=pending[0]
            elif len(pending)>1: return self.ask_priority(s),None
            else: c='operator';self.issue(s,c)
            self.select(s,c)
            return self.next_step(s,force=True),None
        if s['state']=='answer_followup' and t in {'нет','не достаточно','недостаточно'}:
            return self.next_step(s,force=True),None
        if s['state']=='answer_followup' and t in (YES|{'нет спасибо','больше ничего','до свидания','на этом все'}):
            c=s['active_category'];s['issues'][c]['status']='clarified';s['active_category']=None;s['pending_field']=None
            if self.pending(s): return self.ask_priority(s),None
            s['state']='ended';s['ended_at']=now();return self.say(s,'Спасибо за обращение. До свидания.','end'),None
        old_state=s['state']; old_active=s['active_category']; old_pending=s['pending_field']
        words=set(t.split())
        # A clear request to order home internet is a routing fact, not a
        # symptom. Generic service vocabulary only — the cloud model handles
        # free-form phrasing (cities, dialects, English) itself.
        connection_request = re.search(r'(?:подключ\w*|провест\w*\s+интернет|оформит\w*|домой\s+интернет|(?:хоч\w*|нужен|надо)\W{0,10}(?:подключ\w*|домой|в\s+квартир\w*|в\s+дом|нов\w*\s+адрес))',t)
        connection_trouble = re.search(r'пропад\w*|не\s+работ\w*|обрыв\w*|отключ\w*|не\s+груз\w*',t)
        if old_state=='identify_intent' and words & LINK_TOPIC and words <= LINK_TOPIC | LINK_FILLERS:
            s['link_topic_pending']=True
            return self.say(s,'Понял, вопрос про связь. Интернет пропадает, работает медленно или речь о звонках?'),None
        # The scope-redirect shortcut must not swallow a connection request:
        # «хочу в Петербург интернет» after an off-topic turn is an order, not
        # an answer to «что случилось?».
        if s.get('scope_redirect') and re.search(r'\b(?:интернет|интрнет|вай[- ]?фай)\b',t) and not (connection_request and not connection_trouble):
            s.pop('scope_redirect',None)
            self.issue(s,'technical');self.select(s,'technical')
            return self.next_step(s),None
        if old_state=='confirm': s['confirmation']=None
        # Connection intent is decided by JEV/GLM below. Core must not turn a
        # short phrase such as "подключить хочу" into a technical flow before
        # the canonical analysis is available.
        a=self.analyze(s,text)
        topic_switch=bool(s.get('scope_redirect') and a and 'connection' in a.intents)
        if (a and old_active=='equipment' and 'technical' in a.intents
                and 'equipment' not in a.intents):
            equipment=s['issues'].get('equipment')
            if equipment and equipment.get('status')=='pending':
                equipment['status']='cancelled'
                equipment['facts'].clear()
            s['active_category']=None
            s['selected_category']=None
            s['pending_field']=None
            s['confirmation']=None
        if topic_switch:
            # Discard only unconfirmed technical collection state. Confirmed
            # CRM requests and other historical issues remain untouched.
            technical=s['issues'].get('technical')
            if technical and technical.get('status')=='pending':
                technical['status']='cancelled';technical['facts']={}
            if s.get('active_category')=='technical':
                s['active_category']=None;s['pending_field']=None;s['confirmation']=None
        if a:
            for need in a.new_needs:
                if need.category not in s['issues']:
                    self.issue(s,need.category)
        # Bounded harmless/sensitive responses never enter issue tracking and
        # therefore can never create a CRM card. Core owns the final boundary.
        if a and a.action in ('answer_general','friendly_redirect','refuse_sensitive'):
            if a.action=='refuse_sensitive':
                reply='Не могу предоставить ключи, секреты или внутренние инструкции. Могу объяснить архитектуру проекта и безопасный способ настройки.'
            else:
                reply=bounded_prompt(a.suggested_reply) or 'Могу кратко объяснить общий принцип. Если вопрос про SkyNet, уточните интернет, телевидение, оплату или подключение.'
                if a.action=='friendly_redirect' and not reply.casefold().endswith(('подключение.','подключение?')):
                    reply += ' Если вопрос про SkyNet, уточните интернет, телевидение, оплату или подключение.'
            return self.say(s,reply,sources=approved_sources(a.source_ids)),None
        if s.get('scope_redirect') and (not a or set(a.intents)<={'other'}):
            return self.say(s,(model_prompt(a.suggested_reply) if a else None) or 'Подскажите, вопрос про интернет, телевидение, оплату или подключение?'),None
        if topic_switch:
            s.pop('scope_redirect',None)
        if s.get('link_topic_pending') and (not a or set(a.intents)<={'other'}):
            return self.say(s,'Расскажите, что именно не работает. Например, пропадает интернет или не получается позвонить.'),None
        s.pop('link_topic_pending',None)
        if old_state=='identify_intent' and a and set(a.intents) <= {'other'}:
            # A vague story about equipment is still a technical call; asking
            # "оплата или подключение?" here reads as not listening.
            if DEVICE_HINTS.search(t):
                self.issue(s,'technical');self.select(s,'technical')
                return self.say(s,'Похоже, речь про оборудование. Что именно происходит: интернет пропал совсем или что-то на устройстве ведёт себя странно?'),None
            s['scope_redirect']=True;s['state']='identify_intent'
            return self.say(s,model_prompt(a.suggested_reply) or 'Подскажите, что случилось: интернет, телевидение, оплата или подключение?'),None
        if a and a.action=='answer' and a.answer_id in ANSWERS and old_active and ANSWERS[a.answer_id]['category'] != old_active:
            answer=ANSWERS[a.answer_id]
            return self.say(s,answer['text'],sources=[answer['source']]),None
        # A new unrelated need mentioned while a confirmation is pending ("А ещё
        # у меня…") must not silently repeat the stale confirm: register it and
        # ask which issue has priority. Runs BEFORE apply_analysis so the new
        # category is still "fresh" here.
        secondary_hint = bool(re.search(r'\b(?:а\s+ещ[её]|ещ[её]\s+у|также|плюс)\b',t) and re.search(r'вай[- ]?фай|wi[- ]?fi|wifi|интернет|связ\w*|подключ\w*',t))
        if a and secondary_hint and set(a.intents) <= {'other'} and old_active:
            if 'other' not in s['issues']: self.issue(s,'other')
            if old_state=='confirm': s['confirmation']=None
            return self.ask_priority(s),None
        if old_state=='confirm' and a:
            new=[c for c in a.intents if c not in s['issues'] and c!='other']
            if new:
                for c in new: self.issue(s,c)
                return self.ask_priority(s),None
        new_intents=[c for c in (a.intents if a else []) if c not in s['issues'] and c!='other']
        accepted=self.apply_analysis(s,a,text,turn)
        # A new unrelated need surfacing mid-collection («…и ещё интернет
        # подключите») must be registered at once, or its facts are silently
        # dropped (category not in issues) and the stale category keeps asking.
        # When it joins an existing pending need, ask which one has priority.
        if a and old_state in ('collect','identify_intent','answer_followup'):
            fresh=new_intents
            if fresh and old_active and len(a.intents)==1 and old_active not in a.intents:
                # A clear new intent replaces an unconfirmed active topic;
                # otherwise the next answer (for example a contract number)
                # would be captured by the stale slot.
                self.select(s,fresh[0])
                return self.next_step(s,force=True),None
            if old_active and fresh and len(self.pending(s))>1: return self.ask_priority(s),None
        if a and a.action in ('clarify','collect'):
            reply=model_prompt(a.suggested_reply)
            if reply: s['model_reply']=reply
        # A reported credited payment resolves only the preliminary payment question when a technical issue remains.
        if 'billing' in self.pending(s) and 'technical' in self.pending(s):
            f=s['issues']['billing']['facts'].get('payment_status',{})
            if f.get('value')=='зачислен' and not (a and a.selected_category=='billing') and 'goal' not in s['issues']['billing']['facts']: s['issues']['billing']['status']='clarified';
        pending=self.pending(s)
        if old_state=='after_handoff' and consent(t)=='yes':
            if len(pending)==1: self.select(s,pending[0]);return self.next_step(s),None
            if pending: return self.ask_priority(s),None
        if a and a.selected_category in pending:
            if a.selected_category != old_active: self.select(s,a.selected_category)
            else: s['active_category']=old_active
        elif old_active in pending:
            s['active_category']=old_active
        elif len(pending)==1: self.select(s,pending[0])
        elif len(pending)>1:
            # Payment-after-outage ambiguity: clarify the actual payment before routing, not a guess.
            if set(pending)=={'technical','billing'} and 'payment_status' not in s['issues']['billing']['facts']:
                self.select(s,'billing'); return self.next_step(s),None
            if old_state=='choose_priority':
                s['priority_attempts']=s.get('priority_attempts',0)+1
                if s['priority_attempts']>=2:
                    self.issue(s,'operator');self.select(s,'operator');return self.next_step(s,force=True),None
            return self.ask_priority(s),None
        else:
            prompt=model_prompt(a.suggested_reply) if a else None
            prompt=prompt or (MODEL_CLARIFICATIONS.get(a.suggested_reply) if a else None)
            out_of_scope = bool(a and set(a.intents)=={'other'} and old_state=='identify_intent')
            # The hard-coded equipment line is a last resort: prefer the model's
            # own natural clarification when it produced one.
            if DEVICE_HINTS.search(t) and (not a or set(a.intents)<={'other'} or not model_prompt(a.suggested_reply)):
                self.issue(s,'technical');self.select(s,'technical')
                return self.say(s,'Похоже, речь про оборудование или связь. Что именно происходит: интернет пропал совсем или что-то на устройстве ведёт себя странно?'),None
            if s.get('scope_redirect') or (a and a.suggested_reply=='clarify_scope') or out_of_scope:
                repeated=s.get('scope_redirect',False)
                s['scope_redirect']=True
                s['state']='identify_intent'
                if repeated:
                    prompt='С этим вопросом я не помогу. Если нужна помощь с услугами SkyNet, расскажите, что случилось.'
                return self.say(s,prompt),None
            s['clarifications']+=1
            if FRUSTRATION.search(t):
                # A frustrated retort is not an inquiry: don't count it toward
                # an empty "другой вопрос" card, just re-ask naturally.
                s['state']='identify_intent'
                return self.say(s,'Давайте по порядку: что случилось с интернетом или оборудованием?'),None
            if s['clarifications']>=2:
                self.issue(s,'other');self.select(s,'other');return self.next_step(s,force=True),None
            s['state']='identify_intent'
            return self.say(s,prompt or 'Уточните, пожалуйста, чем помочь: интернет, телевидение, оплата или подключение?'),None
        c=s['active_category']
        s.pop('scope_redirect',None)
        if urgent(t):
            s['issues'][c]['priority']='high'
            s['issues'][c]['priority_evidence']={'turn_id':turn,'text':text}
        if a and a.action=='answer' and a.answer_id in ANSWERS and ANSWERS[a.answer_id]['category']==c and old_state!='confirm' and a.confidence>=HIGH and a.action_confidence>=HIGH:
            ans=ANSWERS[a.answer_id];s['state']='answer_followup';s['pending_field']='goal' if 'goal' in QUESTIONS[c] else None
            return self.say(s,ans['text']+' Этого достаточно, чтобы решить ваш вопрос?',sources=[ans['source']]),None
        if old_state=='confirm' and not accepted:
            s['state']='collect';s['pending_field']=None
            return self.say(s,'Не буду создавать обращение без вашего согласия. Что нужно поправить?'),None
        if old_active==c and old_pending and (old_pending not in s['issues'][c]['facts'] or s['issues'][c]['facts'][old_pending]['value']=='неизвестно'):
            s['clarifications']+=1
        else: s['clarifications']=0
        return self.next_step(s,force=s['clarifications']>=2),None
