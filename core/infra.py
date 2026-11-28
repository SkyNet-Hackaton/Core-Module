"""Single-process call coordination and optional demo service authorization."""
import hmac
import json
import logging
import os
import threading
import time
from contextlib import contextmanager
from fastapi.responses import JSONResponse

log = logging.getLogger('uvicorn.error')


class CallLocks:
    """Reference-counted keyed locks: unrelated calls never wait for the same lock."""
    def __init__(self):
        self.guard = threading.Lock()
        self.entries = {}

    @contextmanager
    def hold(self, key):
        with self.guard:
            entry = self.entries.setdefault(key, [threading.RLock(), 0])
            entry[1] += 1
        try:
            with entry[0]:
                yield
        finally:
            with self.guard:
                entry[1] -= 1
                if not entry[1]:
                    del self.entries[key]


ROLES = ('voice', 'employee', 'supervisor', 'ai')


class Access:
    def __init__(self, enabled=None, tokens=None):
        raw = os.getenv('CORE_AUTH_ENABLED', '0')
        if enabled is None and raw not in ('0', '1'):
            raise ValueError('CORE_AUTH_ENABLED must be 0 or 1')
        self.enabled = (raw == '1') if enabled is None else enabled
        self.tokens = tokens if tokens is not None else {r: os.getenv(f'CORE_TOKEN_{r.upper()}', '') for r in ROLES}
        if self.enabled:
            if any(not isinstance(self.tokens.get(r), str) or len(self.tokens[r]) < 32 or not self.tokens[r].isascii() or any(c.isspace() for c in self.tokens[r]) for r in ROLES):
                raise ValueError('Each CORE_TOKEN_* must be a distinct ASCII token of at least 32 characters')
            if len({self.tokens[r] for r in ROLES}) != len(ROLES):
                raise ValueError('CORE_TOKEN_* must be distinct')

    def role(self, header):
        if not header.startswith('Bearer '):
            return None
        candidate = header[7:].encode('utf-8')
        return next((r for r in ROLES if hmac.compare_digest(self.tokens[r].encode(), candidate)), None)

    @staticmethod
    def permitted(path, method):
        if path == '/v1/voice/events': return {'voice'}
        if path.startswith('/v1/demo/calls/'): return {'supervisor'}
        if path.startswith('/v1/calls/') or path.startswith('/v1/crm/'):
            if path == '/v1/crm/stats' or path.endswith('/reviews'): return {'supervisor'}
            if method in ('GET', 'HEAD'): return {'employee', 'supervisor'}
            return {'employee', 'supervisor'}
        if path == '/v1/rules' or path.startswith('/v1/rules/') or path == '/v1/policies': return {'supervisor'}
        if path in ('/v1/knowledge/catalog', '/v1/demo/availability'): return {'ai', 'employee', 'supervisor'}
        return set()

    def reject(self, request):
        if not self.enabled or request.method == 'OPTIONS' or request.url.path in ('/health', '/health/live', '/health/ready', '/docs', '/redoc', '/openapi.json', '/docs/oauth2-redirect'):
            return None
        role = self.role(request.headers.get('Authorization', ''))
        if not role:
            return JSONResponse({'detail': 'Bearer token required'}, 401, headers={'WWW-Authenticate': 'Bearer'})
        if role not in self.permitted(request.url.path, request.method):
            return JSONResponse({'detail': 'Insufficient service role'}, 403)
        return None


def log_http(request, status, started):
    # Only route templates and fixed metadata; never log body, query, raw IDs or headers.
    route = request.scope.get('route')
    log.info(json.dumps({'event': 'http_request', 'method': request.method,
                         'route': getattr(route, 'path', 'unmatched'), 'status': status,
                         'duration_ms': round((time.perf_counter()-started)*1000, 2)}, ensure_ascii=True))
