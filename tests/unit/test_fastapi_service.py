"""HTTP 계약 및 인증 테스트: 외부 API/DB 호출 없이 검증합니다."""
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from backend.api.dependencies import get_chat_service
from backend.api.security import owned_thread
from backend.main import app
from backend.schemas.chat import ChatResponse

KEY = 'a' * 40


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('CART_SIGNAL_API_KEYS', '{"alice":"' + KEY + '"}')
    class Stub:
        def chat(self, request, user_id):
            return ChatResponse(thread_id=owned_thread(user_id, request.thread_id),
                                turn_type='chitchat', answer=request.message,
                                request_id='test-run', model='gpt-4o-mini')
    app.dependency_overrides[get_chat_service] = Stub
    try:
        with TestClient(app) as api:
            yield api
    finally:
        app.dependency_overrides.pop(get_chat_service, None)


def test_chat_contract(client):
    response = client.post('/chat', headers={'X-API-Key': KEY}, json={'message': '안녕'})
    assert response.status_code == 200
    assert response.json()['request_id'] == 'test-run'
    assert response.json()['model'] == 'gpt-4o-mini'
    assert response.json()['thread_id'] == owned_thread('alice')


@pytest.mark.parametrize('key', [None, 'wrong'])
def test_chat_auth(client, key):
    headers = {'X-API-Key': key} if key else {}
    assert client.post('/chat', headers=headers, json={'message': '안녕'}).status_code == 401


def test_blank_message(client):
    assert client.post('/chat', headers={'X-API-Key': KEY}, json={'message': '  \n '}).status_code == 422


def test_thread_isolation(client):
    assert client.post('/chat', headers={'X-API-Key': KEY}, json={'message': '안녕', 'thread_id': owned_thread('bob')}).status_code == 404


@pytest.mark.parametrize('state,code,expected', [('ready',200,'ok'), ('missing',503,'not_initialized'), ('offline',503,'disconnected')])
def test_monitoring_health(client, monkeypatch, state, code, expected):
    from database.operations import connection
    class Conn:
        def execute(self, statement):
            assert 'monitoring.llm_usage' in str(statement)
            return self
        def scalar_one(self):
            return state == 'ready'
    class Engine:
        @contextmanager
        def connect(self):
            if state == 'offline':
                raise RuntimeError('offline')
            yield Conn()
    monkeypatch.setattr(connection, 'get_monitoring_engine', lambda: Engine())
    response = client.get('/health/monitoring', headers={'X-API-Key': KEY})
    assert response.status_code == code
    data = response.json()
    assert data.get('detail', data)['monitoring'] == expected


def test_monitoring_auth(client):
    assert client.get('/health/monitoring').status_code == 401
