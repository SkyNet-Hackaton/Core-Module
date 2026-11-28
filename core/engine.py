from datetime import datetime,timezone
from uuid import uuid4
import re
from .policy import redact,wants_employee,urgent,BASE_POLICIES
from .knowledge import approved_ids
from .internal import normalize_address
from .config import HIGH,LOW,DEPARTMENTS,LABELS,QUESTIONS,REQUIRED,ANSWERS

def now(): return datetime.now(timezone.utc).isoformat()
def uid(): return str(uuid4())
def normalized(text): return re.sub(r'[^\w\s]','',text.lower().replace('ё','е')).strip()
YES={'да','да все верно','все верно','верно','подтверждаю','согласен','согласна','да передавайте','да передайте','да правильно','правильно','да все правильно'}
NO={'нет','неверно','не правильно','не согласен','не согласна','не передавайте','нет не надо','отмена','нет спасибо'}
STOP={'не хочу','не надо','больше ничего','нет спасибо','до свидания','на этом все','нет','все'}

class Engine:
    def __init__(self,ai,internal=None): self.ai=ai; self.internal=internal
    def start(self,event,rules):
        s={'call_id':event.call_id,'state':'identify_intent','started_at':now(),'ended_at':None,'active_category':None,'pending_field':None,'issues':{},'history':[],'decisions':[],'request_ids':[],'confirmation':None,'clarifications':0,'identity_status':'unverified','rules':rules,'interrupted':False,'handoff':{},'priority_attempts':0}
        if self.internal:
            s['identity'],s['candidate_contract_ids']=self.internal.match(event.caller_phone)
        return s,self.say(s,'Здравствуйте! Вы позвонили в SkyNet. Чем могу помочь?', 'listen')
    def say(self,s,text,action='listen',**kwargs):
        s['history'].append({'turn_id':uid(),'speaker':'assistant','text':text,'at':now()})
        return {'call_id':s['call_id'],'state':s['state'],'text':text,'action':action,'request_ids':list(s['request_ids']),**kwargs}
    def issue(self,s,c):
        return s['issues'].setdefault(c,{'category':c,'status':'pending','facts':{},'request_id':None,'priority':'normal'})
    def pending(self,s): return [c for c,v in s['issues'].items() if v['status']=='pending']
    def select(self,s,c):
        s['active_category']=c;s['pending_field']=None;s['state']='collect';s['confirmation']=None;s['clarifications']=0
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
        actions=['clarify','collect','answer','handoff'] if s['state']!='confirm' else ['clarify','collect']
        for mode, threshold in [('jev',HIGH),('llm',LOW)]:
            try:
                a=self.ai.analyze(text,ctx,mode,actions)
                s['decisions'].append({'mode':mode,'confidence':a.confidence,'action_confidence':a.action_confidence,'proposal':a.action})
                if a.confidence>=threshold and a.action_confidence>=threshold and a.action in actions: return a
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
        for f in a.facts:
            # Values are client reports, not verified internal data. Require exact evidence from current turn.
            if f.category not in s['issues'] or f.key not in QUESTIONS[f.category] or f.evidence.casefold() not in text.casefold(): continue
            issue=s['issues'][f.category]
            if issue['status']!='pending': continue
            if f.key=='payment_status' and f.value not in ('зачислен','не зачислен','неизвестно'): continue
            if redact(f.value)!=f.value or redact(f.evidence)!=f.evidence: continue
            previous=issue['facts'].get(f.key)
            issue['facts'][f.key]={'value':f.value,'source':'client_report','evidence':f.evidence,'turn_id':turn,'previous_value':previous['value'] if previous and previous['value']!=f.value else None}
            accepted+=1
        return accepted
    def next_step(self,s,force=False):
        c=s['active_category']; issue=s['issues'][c]
        required=list(REQUIRED[c]); required.extend(r['required_fact'] for r in s['rules'] if r['category']==c and r['required_fact'] not in required)
        missing=[k for k in required if k not in issue['facts'] or issue['facts'][k]['value']=='неизвестно']
        if missing and not force:
            s['pending_field']=missing[0];s['state']='collect'
            return self.say(s,QUESTIONS[c][missing[0]])
        s['pending_field']=None;s['state']='confirm';s['confirmation']={'category':c,'summary':self.summary(s,c),'facts':dict(issue['facts']),'missing':missing,'id':uid()}
        unresolved='; '.join(QUESTIONS[c][k] for k in missing)
        return self.say(s,'Правильно понимаю: '+self.spoken_summary(s,c)+'? '+('Осталось уточнить: '+unresolved+' ' if missing else '')+'Передать это обращение специалисту?',confirmation_id=s['confirmation']['id'])
    def make_card(self,s):
        snap=s['confirmation'];c=snap['category'];issue=s['issues'][c];rid=uid()
        issue['status']='handed_off';issue['request_id']=rid;s['request_ids'].append(rid)
        other=[{'category':k,'summary':self.summary(s,k),'status':v['status'],'facts':v['facts']} for k,v in s['issues'].items() if k!=c]
        next_question=QUESTIONS[c][snap['missing'][0]] if snap['missing'] else {'technical':'Проверить состояние линии и уточнить характер сбоя.','billing':'Проверить зачисление платежа по внутренним данным.','connection':'Проверить техническую возможность подключения по адресу.'}.get(c,'Уточнить детали и продолжить обслуживание.')
        sources=[ANSWERS[x]['source'] for x in ANSWERS if ANSWERS[x]['category']==c]
        card={'id':rid,'call_id':s['call_id'],'category':c,'department':DEPARTMENTS[c],'status':'waiting_employee','confirmation_status':'confirmed','confirmation_id':snap['id'],'confirmed_at':now(),'created_at':now(),'summary':snap['summary'],'facts':snap['facts'],'secondary_needs':other,'priority':issue.get('priority','normal'),'priority_evidence':issue.get('priority_evidence'),'identity_status':s['identity_status'],'transcript':list(s['history']),'open_questions':[QUESTIONS[c][k] for k in snap['missing']] or [next_question],'recommendation':next_question,'sources':sources,'status_history':[],'reviews':[]}
        card['knowledge_refs']=approved_ids(issue.get('source_ids',[]),c)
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
        if s['state']=='confirm' and s['confirmation'] and t in YES:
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
        if s['state']=='confirm' and t in NO and t not in {'отмена','не передавайте','нет спасибо','нет не надо'}:
            s['state']='collect';s['confirmation']=None;s['pending_field']=None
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
        if old_state=='confirm': s['confirmation']=None
        a=self.analyze(s,text);accepted=self.apply_analysis(s,a,text,turn)
        # A reported credited payment resolves only the preliminary payment question when a technical issue remains.
        if 'billing' in self.pending(s) and 'technical' in self.pending(s):
            f=s['issues']['billing']['facts'].get('payment_status',{})
            if f.get('value')=='зачислен' and not (a and a.selected_category=='billing') and 'goal' not in s['issues']['billing']['facts']: s['issues']['billing']['status']='clarified';
        pending=self.pending(s)
        if old_state=='after_handoff' and t in YES:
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
            s['clarifications']+=1
            if s['clarifications']>=2:
                self.issue(s,'other');self.select(s,'other');return self.next_step(s,force=True),None
            s['state']='identify_intent';return self.say(s,'Уточните, пожалуйста, какого результата вы хотите: проверить оплату, решить проблему с интернетом или что-то другое?'),None
        c=s['active_category']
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
