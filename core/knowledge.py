"""Approved reference registry (not a vector database or generative RAG).
External AI may cite these IDs; Core ignores unknown or irrelevant IDs.
"""
from .config import ANSWERS

def catalog():
    return [{'id':key,'category':v['category'],'url':v['source'],'approved_text':v['text'],'source_type':'case_reference'} for key,v in ANSWERS.items()]

def approved_ids(ids,category):
    return list(dict.fromkeys(i for i in ids if i in ANSWERS and ANSWERS[i]['category']==category))
