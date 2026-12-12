from decimal import Decimal
from uuid import uuid4

from common.llm_usage.collector import normalize, record
from common.llm_usage.pricing import estimate
from env.model_settings import ModelConfig, ModelSettingsStore, validate_selection


def test_default_and_existing_options(tmp_path):
    store = ModelSettingsStore(tmp_path)
    assert store.current() == ModelConfig('openai', 'gpt-4o-mini')
    old = {'provider': 'openai', 'model': 'gpt-4o-mini'}
    assert validate_selection(old).public() == old
    luna = {'provider': 'openai_luna', 'model': 'gpt-6-luna'}
    assert validate_selection(luna).public() == luna
    assert len(store.public_status()['options']) == 4
    assert validate_selection({'provider': 'nvidia', 'model': 'nvidia/nemotron-3.5-super-vl-120b-a12b'}).provider == 'nvidia'
    assert validate_selection({'provider': 'gemini', 'model': 'gemini-3.1-flash-lite'}).provider == 'gemini'


def test_saved_setting_takes_priority(tmp_path, monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'test-placeholder')
    store = ModelSettingsStore(tmp_path)
    selected = {'provider': 'openai_luna', 'model': 'gpt-6-luna'}
    store.apply(selected)
    assert ModelSettingsStore(tmp_path).current().public() == selected
    store.apply({'provider': 'openai_luna', 'model': 'gpt-6-luna'})
    assert ModelSettingsStore(tmp_path).current().model == 'gpt-6-luna'


def test_usage_and_pricing_without_double_count():
    data = normalize({'prompt_tokens': 1000, 'completion_tokens': 200, 'total_tokens': 1200,
                      'prompt_tokens_details': {'cached_tokens': 100},
                      'completion_tokens_details': {'reasoning_tokens': 50}})
    assert data['total_tokens'] == 1200
    assert data['cached_tokens'] == 100
    assert data['reasoning_tokens'] == 50
    assert estimate('openai_luna', 'gpt-6-luna', data) == Decimal('0.000191')
    assert estimate('gemini', 'gemini-3.1-flash-lite', data) is None


def test_missing_usage_not_zero():
    assert all(v is None for v in normalize(None).values())
    data = normalize({'input_tokens': 3, 'output_tokens': 2})
    assert data['total_tokens'] == 5
    assert estimate('openai', 'gpt-4o-mini', data) is None


def test_langchain_shape():
    data = normalize({'input_tokens': 10, 'output_tokens': 5, 'input_token_details': {'cache_read': 0}, 'output_token_details': {'reasoning': 2}})
    assert data['cached_tokens'] == 0 and data['reasoning_tokens'] == 2
    assert data['total_tokens'] == 15


def test_collection_disabled(monkeypatch):
    monkeypatch.setenv('CART_SIGNAL_LLM_USAGE', '0')
    record('openai', 'gpt-4o-mini', 'test')


def test_db_failure_does_not_break_response(monkeypatch, caplog):
    import sys
    from types import SimpleNamespace
    def fail(row):
        raise RuntimeError('private test error')
    monkeypatch.setitem(sys.modules, 'database.operations.llm_usage_repository', SimpleNamespace(insert_usage=fail))
    monkeypatch.setenv('CART_SIGNAL_LLM_USAGE', '1')
    record('openai', 'gpt-4o-mini', 'test', call_id=uuid4())
    assert 'LLM_USAGE_WRITE_FAILED' in caplog.text
    assert 'private test error' not in caplog.text


def test_record_success(monkeypatch):
    import sys
    from types import SimpleNamespace
    rows = []
    monkeypatch.setitem(sys.modules, 'database.operations.llm_usage_repository', SimpleNamespace(insert_usage=rows.append))
    monkeypatch.setenv('CART_SIGNAL_LLM_USAGE', '1')
    record('openai_luna', 'gpt-6-luna', 'routing', {'input_tokens': 10, 'output_tokens': 2}, run_id='abc')
    assert len(rows) == 1
    assert rows[0]['total_tokens'] == 12 and rows[0]['request_id'] == 'abc'
    assert rows[0]['estimated_cost_usd'] is None


def test_monitoring_engine_does_not_use_legacy_url(monkeypatch):
    from database.operations import connection
    monkeypatch.setenv('OPS_DATABASE_URL', 'postgresql+psycopg://legacy@localhost:5433/legacy')
    for key, value in {'DB_USER': 'sample', 'DB_PASSWORD': 'placeholder', 'DB_NAME': 'sampledb', 'MONITORING_DB_HOST': '127.0.0.1', 'MONITORING_DB_PORT': '5434'}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(connection, 'create_engine', lambda url, **kwargs: url)
    connection.get_monitoring_engine.cache_clear()
    try:
        assert connection._database_url() == 'postgresql+psycopg://legacy@localhost:5433/legacy'
        assert connection.get_monitoring_engine().port == 5434
        assert connection.get_monitoring_engine().database == 'sampledb'
    finally:
        connection.get_monitoring_engine.cache_clear()


def test_callback_records_once(monkeypatch):
    import pytest
    pytest.importorskip('langchain_core')
    from types import SimpleNamespace
    from common.llm_usage import callback
    rows = []
    monkeypatch.setattr(callback, 'record', lambda *args, **kwargs: rows.append((args, kwargs)))
    monkeypatch.setattr(callback, 'request_id', lambda: 'test-request')
    handler = callback.UsageCallback('openai', 'gpt-6-luna')
    run = uuid4()
    handler.on_chat_model_start({}, [], run_id=run, metadata={'langgraph_node': 'routing'})
    response = SimpleNamespace(llm_output={'token_usage': {'prompt_tokens': 10, 'completion_tokens': 2}}, generations=[])
    handler.on_llm_end(response, run_id=run)
    handler.on_llm_end(response, run_id=run)
    assert len(rows) == 1
    assert rows[0][0][:3] == ('openai', 'gpt-6-luna', 'routing')
    assert rows[0][1]['run_id'] == 'test-request'


def test_factory_model_options(monkeypatch):
    import pytest
    pytest.importorskip('langchain_openai')
    from env import gpt_client
    monkeypatch.setenv('OPENAI_API_KEY', 'test-placeholder')
    monkeypatch.setenv('CART_SIGNAL_LLM_USAGE', '0')
    monkeypatch.setattr(gpt_client, 'ChatOpenAI', lambda **kwargs: kwargs)
    luna = gpt_client.get_openai_chat_client(model_config=ModelConfig('openai_luna', 'gpt-6-luna'))
    mini = gpt_client.get_openai_chat_client(model_config=ModelConfig())
    assert luna['model'] == 'gpt-6-luna' and luna['reasoning_effort'] == 'none'
    assert luna['use_responses_api'] is False
    assert mini['model'] == 'gpt-4o-mini' and 'reasoning_effort' not in mini
