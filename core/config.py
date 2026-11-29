import os
HIGH=float(os.getenv('JEV_HIGH','0.90'))
LOW=float(os.getenv('JEV_LOW','0.60'))
# Fast demo mode: accept a confident JEV result without waiting for the cloud LLM.
# Defaults to HIGH, so normal deployments keep the two-stage fallback.
ACCEPT=float(os.getenv('JEV_ACCEPT', str(HIGH)))
# GLM is the primary semantic interpreter; JEV remains the fallback path.
# Set CORE_LLM_FIRST=0 only for a deliberate JEV-first benchmark.
LLM_FIRST=os.getenv('CORE_LLM_FIRST','1')=='1'
if not 0 <= LOW < HIGH <= 1: raise ValueError('Invalid thresholds')
if not 0 <= ACCEPT <= 1: raise ValueError('Invalid JEV_ACCEPT')
DEPARTMENTS={'technical':'support','billing':'billing','connection':'sales','equipment':'support','commercial':'business','operator':'general','other':'general'}
LABELS={'technical':'техническая проблема','billing':'оплата','connection':'подключение','equipment':'оборудование','commercial':'коммерческое предложение','operator':'разговор с сотрудником','other':'другой вопрос'}
QUESTIONS={
 'technical':{'symptom':'Что именно происходит с интернетом?', 'devices':'На каких устройствах наблюдается проблема?', 'address':'По какому адресу возникает проблема?', 'since':'Когда началась проблема?', 'goal':'Какого результата вы ждёте от специалиста?', 'urgency':'Насколько срочно нужно решить вопрос?'},
 'billing':{'payment_status':'Платёж уже отображается в личном кабинете?', 'goal':'Что именно нужно выяснить по оплате?', 'contract':'Какой номер договора вы хотите указать для специалиста?'},
 'connection':{'address':'По какому адресу нужно подключить интернет?', 'goal':'Что именно нужно подключить?'},
 'equipment':{'goal':'Что именно нужно выяснить по оборудованию?','indicator_color':'Какого цвета индикатор и он горит постоянно или мигает?','indicator_state':'Индикатор горит постоянно или мигает?'},
 'commercial':{'goal':'Расскажите, пожалуйста, суть предложения.'},
 'operator':{'goal':'По какому вопросу вы хотите поговорить с сотрудником?'},
 'other':{'goal':'Какой вопрос должен решить специалист?'}}
REQUIRED={'technical':['symptom','devices'],'billing':['payment_status'],'connection':['address'],'equipment':['goal'],'commercial':['goal'],'operator':[],'other':['goal']}
# A second ask for a free-text goal must not repeat the first question verbatim.
FOLLOWUPS={
 'goal':'Опишите, пожалуйста, своими словами, что нужно сделать или что должно измениться.',
 'symptom':'Интернет совсем пропал, периодически отключается или просто стал медленнее?',
}
# Only generic, non-personal information from the supplied case. No invented tariff data.
ANSWERS={'payment_methods':{'text':'Способы оплаты описаны на официальном сайте SkyNet в разделе «Способы оплаты». Если нужно проверить конкретный платёж, передам вопрос специалисту.','source':'https://skynet.ru/metody-oplaty/','category':'billing'},'connection_info':{'text':'Чтобы проверить доступность подключения и актуальные планы, нужен адрес. Откройте официальный раздел подключения или сообщите адрес — специалист проверит условия по нему.','source':'https://skynet.ru/order/','category':'connection'}}
