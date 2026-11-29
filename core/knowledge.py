"""Approved reference registry (not a vector database or generative RAG).
External AI may cite these IDs; Core ignores unknown or irrelevant IDs.
"""
from .config import ANSWERS

TECHNICAL_SUPPORT_REFERENCE = 'https://skynet.ru/vopros-otvet/populyarnye/'
OFFICIAL_SOURCES = {
    'payment_methods': ('billing', 'https://skynet.ru/metody-oplaty/'),
    'skynet_lk': ('other', 'https://lk.skynet.ru'),
    'skynet_llm_info': ('other', 'https://skynet.ru/llm-info/'),
    'skynet_faq': ('other', 'https://skynet.ru/vopros-otvet/'),
    'skynet_password_reset': ('other', 'https://skynet.ru/o-kompanii/novosti/card/3657/'),
    'skynet_app': ('other', 'https://skynet.ru/internet/dopolnitelnye-servisy/mobilnoe-prilozhenie-ios/'),
    'skynet_tariffs': ('connection', 'https://skynet.ru/internet/tarify/'),
    'skynet_connection': ('connection', 'https://skynet.ru/internet/'),
    'skynet_address_check': ('connection', 'https://skynet.ru/internet/podkluchenie/'),
    'skynet_equipment': ('equipment', 'https://skynet.ru/internet/oborudovanie/'),
}

def card_sources(category, existing=()):
    sources = [*existing, *(item['source'] for item in ANSWERS.values() if item['category']==category)]
    if category=='technical':
        sources.append(TECHNICAL_SUPPORT_REFERENCE)
    return list(dict.fromkeys(sources))

def with_card_sources(card):
    return {**card, 'sources':card_sources(card['category'], card.get('sources') or ())}

def catalog():
    rows=[{'id':key,'category':v['category'],'url':v['source'],'approved_text':v['text'],'source_type':'case_reference'} for key,v in ANSWERS.items()]
    rows.extend({'id':key,'category':category,'url':url,'approved_text':'Официальный источник SkyNet; ответ ограничен опубликованными сведениями.','source_type':'official_rag'} for key,(category,url) in OFFICIAL_SOURCES.items() if key not in ANSWERS)
    return rows

def approved_ids(ids,category):
    return list(dict.fromkeys(i for i in ids if ((i in ANSWERS and ANSWERS[i]['category']==category) or (i in OFFICIAL_SOURCES and OFFICIAL_SOURCES[i][0]==category))))

def approved_sources(ids):
    return list(dict.fromkeys(
        [ANSWERS[i]['source'] if i in ANSWERS else OFFICIAL_SOURCES[i][1]
         for i in ids if i in ANSWERS or i in OFFICIAL_SOURCES]
    ))
