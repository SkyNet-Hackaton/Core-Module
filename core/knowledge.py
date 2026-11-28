"""Approved reference registry (not a vector database or generative RAG).
External AI may cite these IDs; Core ignores unknown or irrelevant IDs.
"""
from .config import ANSWERS

TECHNICAL_SUPPORT_REFERENCE = 'https://skynet.ru/vopros-otvet/populyarnye/'

def card_sources(category, existing=()):
    sources = [*existing, *(item['source'] for item in ANSWERS.values() if item['category']==category)]
    if category=='technical':
        sources.append(TECHNICAL_SUPPORT_REFERENCE)
    return list(dict.fromkeys(sources))

def with_card_sources(card):
    return {**card, 'sources':card_sources(card['category'], card.get('sources') or ())}

def catalog():
    return [{'id':key,'category':v['category'],'url':v['source'],'approved_text':v['text'],'source_type':'case_reference'} for key,v in ANSWERS.items()]

def approved_ids(ids,category):
    return list(dict.fromkeys(i for i in ids if i in ANSWERS and ANSWERS[i]['category']==category))
