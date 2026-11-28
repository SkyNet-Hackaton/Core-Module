"""Synthetic internal systems adapter. No real SkyNet/customer data.
Phone match is discovery only; a trusted demo verifier confirms contract scope.
"""
from copy import deepcopy
import re

# Deliberately non-routable phone numbers and fictional addresses.
CUSTOMERS = {
    'demo-customer-01': {'id':'demo-customer-01','name':'Анна Тестова'},
    'demo-customer-02': {'id':'demo-customer-02','name':'Иван Примеров'},
}
CONTRACTS = {
    'DEMO-1001': {'id':'DEMO-1001','customer_id':'demo-customer-01','phone':'+70000000001','address':'улица Тестовая, дом 12','service_status':'active','latest_payment_status':'credited','line_status':'unknown'},
    'DEMO-2001': {'id':'DEMO-2001','customer_id':'demo-customer-02','phone':'+70000000002','address':'улица Тестовая, дом 12А','service_status':'active','latest_payment_status':'pending','line_status':'outage'},
    'DEMO-2002': {'id':'DEMO-2002','customer_id':'demo-customer-02','phone':'+70000000002','address':'улица Демонстрационная, дом 5','service_status':'active','latest_payment_status':'credited','line_status':'normal'},
}
ADDRESSES = {
    'улица тестовая дом 12': {'availability':'available','max_speed_mbps':1000},
    'улица тестовая дом 12а': {'availability':'available','max_speed_mbps':100},
    'улица демонстрационная дом 5': {'availability':'unavailable','max_speed_mbps':None},
}

def normalize_phone(value):
    return re.sub(r'[\s()-]', '', value or '')

def normalize_address(value):
    return ' '.join(re.sub(r'[,.;]', ' ', value.lower().replace('ё','е')).split())

class DemoInternalSystems:
    def match(self, caller_phone):
        if not caller_phone: return {'lookup_status':'not_provided','candidate_count':0}, []
        ids=[cid for cid,c in CONTRACTS.items() if c['phone']==normalize_phone(caller_phone)]
        return {'lookup_status':'matched' if len(ids)==1 else 'ambiguous' if ids else 'not_found','candidate_count':len(ids)}, ids

    def verified_snapshot(self, contract_id):
        c=CONTRACTS[contract_id]
        return {'customer':deepcopy(CUSTOMERS[c['customer_id']]),
                'contract':{'id':c['id'],'address':c['address']},
                'internal_facts':{k:{'value':c[k],'source':'demo_internal_api','contract_id':c['id']}
                                  for k in ('service_status','latest_payment_status','line_status')}}

    def availability(self,address):
        result=ADDRESSES.get(normalize_address(address), {'availability':'unknown','max_speed_mbps':None})
        return {'address':address,**result,'source':'demo_internal_api','synthetic':True}
