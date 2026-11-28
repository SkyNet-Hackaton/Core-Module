"""Deterministic concurrency and service-role regressions."""
import concurrent.futures as cf
import threading
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from core.api import create_app
from core.adapters import MockAI
from core.infra import CallLocks, ROLES


def event(cid, eid, kind='speech.final', text='Нет интернета на телефоне'):
    body={'call_id':cid,'event_id':eid,'type':kind}
    if kind=='speech.final': body['text']=text
    return body


class GateAI(MockAI):
    def __init__(self):
        self.entered=threading.Event();self.release=threading.Event()
    def analyze(self,text,context,mode,actions):
        if 'медленный' in text:
            self.entered.set()
            if not self.release.wait(8): raise RuntimeError('test gate timeout')
        return super().analyze(text,context,mode,actions)


class InfraTests(unittest.TestCase):
    def test_parallel_calls_and_crm_not_blocked_by_ai(self):
        ai=GateAI()
        with TestClient(create_app(':memory:',ai)) as c, cf.ThreadPoolExecutor(max_workers=4) as pool:
            def post(body): return c.post('/v1/voice/events',json=body)
            for cid in ('slow','fast'): self.assertEqual(post(event(cid,cid+'-start','call.started')).status_code,200)
            f=pool.submit(post,event('slow','slow-1',text='Нет интернета на телефоне медленный'))
            try:
                self.assertTrue(ai.entered.wait(3))
                fast=pool.submit(post,event('fast','fast-1'))
                self.assertEqual(fast.result(timeout=2).json()['state'],'confirm')
                ready=pool.submit(c.get,'/health/ready')
                self.assertEqual(ready.result(timeout=2).status_code,200)
                second=pool.submit(post,event('slow','slow-2',text='Да'))
                self.assertFalse(second.done())
            finally: ai.release.set()
            self.assertEqual(f.result(timeout=3).json()['state'],'confirm')
            self.assertEqual(second.result(timeout=3).json()['state'],'handoff_ready')
    def test_cross_call_event_collision_while_ai_running(self):
        ai=GateAI()
        with TestClient(create_app(':memory:',ai)) as c, cf.ThreadPoolExecutor(max_workers=2) as pool:
            def post(body): return c.post('/v1/voice/events',json=body)
            for cid in ('slow','fast'): post(event(cid,cid+'-start','call.started'))
            f=pool.submit(post,event('slow','collision',text='Нет интернета на телефоне медленный'))
            try:
                self.assertTrue(ai.entered.wait(3))
                self.assertEqual(pool.submit(post,event('fast','collision')).result(timeout=2).status_code,200)
            finally: ai.release.set()
            self.assertEqual(f.result(timeout=3).status_code,409)
            self.assertEqual(c.get('/v1/calls/slow').json()['issues'],{})
    def test_identity_writer_serializes_with_voice(self):
        ai=GateAI()
        with TestClient(create_app(':memory:',ai,identity_token='demo-test')) as c, cf.ThreadPoolExecutor(max_workers=2) as pool:
            c.post('/v1/voice/events',json=dict(event('a','start','call.started'),caller_phone='+70000000001'))
            f=pool.submit(c.post,'/v1/voice/events',json=event('a','speech',text='Нет интернета медленный'))
            try:
                self.assertTrue(ai.entered.wait(3))
                v=pool.submit(c.post,'/v1/demo/calls/a/verify',json={'contract_id':'DEMO-1001'},headers={'X-Demo-Identity-Token':'demo-test'})
                self.assertFalse(v.done())
            finally: ai.release.set()
            self.assertEqual(f.result(timeout=3).json()['state'],'collect')
            self.assertEqual(v.result(timeout=3).status_code,200)
            self.assertEqual(c.get('/v1/calls/a').json()['identity_status'],'verified')
    def test_call_locks_released_on_exception(self):
        locks=CallLocks()
        with self.assertRaises(ValueError):
            with locks.hold('a'): raise ValueError()
        self.assertEqual(locks.entries,{})
    def test_roles_and_missing_token(self):
        tokens={r:(r+'-')*32 for r in ROLES}
        def headers(r):return {'Authorization':'Bearer '+tokens[r]}
        with TestClient(create_app(':memory:',MockAI(),auth_enabled=True,auth_tokens=tokens)) as c:
            self.assertEqual(c.get('/health/ready').status_code,200)
            self.assertEqual(c.get('/v1/crm/requests').status_code,401)
            self.assertEqual(c.get('/v1/crm/requests',headers=headers('voice')).status_code,403)
            self.assertEqual(c.get('/v1/crm/requests',headers=headers('employee')).status_code,200)
            self.assertEqual(c.post('/v1/voice/events',json=event('a','start','call.started'),headers=headers('employee')).status_code,403)
            self.assertEqual(c.post('/v1/voice/events',json=event('a','start','call.started'),headers=headers('voice')).status_code,200)
            self.assertEqual(c.get('/v1/rules',headers=headers('employee')).status_code,403)
            self.assertEqual(c.get('/v1/rules',headers=headers('supervisor')).status_code,200)
            self.assertEqual(c.get('/v1/knowledge/catalog',headers=headers('ai')).status_code,200)
            self.assertEqual(c.get('/v1/crm/requests',headers=headers('ai')).status_code,403)
            self.assertEqual(c.get('/v1/crm/requests',headers={'Authorization':'Bearer invalid'}).status_code,401)
    def test_invalid_auth_config_fails_closed(self):
        with self.assertRaises(ValueError): create_app(':memory:',auth_enabled=True,auth_tokens={})
        with self.assertRaises(ValueError): create_app(':memory:',auth_enabled=True,auth_tokens={r:'x'*32 for r in ROLES})
    def test_readiness_failed_dependency(self):
        with patch.dict('os.environ',{'AI_HEALTH_URL':'http://mock-ai:8001/health'}):
            with TestClient(create_app(':memory:',MockAI())) as c, patch('core.api.httpx.get',side_effect=TimeoutError):
                self.assertEqual(c.get('/health/live').status_code,200)
                r=c.get('/health/ready');self.assertEqual(r.status_code,503);self.assertEqual(r.json()['checks']['ai'],'unavailable')
    def test_logs_no_raw_ids_or_payload(self):
        with TestClient(create_app(':memory:',MockAI())) as c, self.assertLogs('uvicorn.error',level='INFO') as logs:
            c.post('/v1/voice/events',json=event('private-id-abc','start','call.started'))
            c.get('/v1/calls/private-id-abc?secret=secret-marker')
        text=' '.join(logs.output);self.assertIn('/v1/calls/{call_id}',text);self.assertNotIn('private-id-abc',text);self.assertNotIn('secret-marker',text)

if __name__=='__main__': unittest.main()
