"""R42.5: 로컬 시장 DB 구조 통합. 운영 DB·외부 API를 사용하지 않는다."""
from pathlib import Path
import importlib.util
import sys
from types import ModuleType
import pandas as pd
import pytest

from common import data_sources, external_data_store as store
from agent_system.common_tools.external_data import musinsa_sample, trend_files


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    # 운영 .env 및 실제 파일 경로가 테스트에 영향을 주지 않게 한다.
    for key in ('MUSINSA', 'NAVER', 'YOUTUBE'):
        for suffix in ('DB', 'DIR'):
            monkeypatch.delenv(f'CART_SIGNAL_{key}_{suffix}', raising=False)
    monkeypatch.setenv('CART_SIGNAL_EXTERNAL_SOURCE', 'duckdb')


@pytest.fixture
def frames(monkeypatch):
    ranking = pd.DataFrame([
        {'category':'outer', 'item_id':'001', 'ranking':1, 'name':'여성 경량패딩'},
        {'category':'knit_sweater', 'item_id':'001', 'ranking':1, 'name':'니트'},
    ])
    info = pd.DataFrame([
        {'category':'outer', 'item_id':'001', 'gender':'여', 'rating':4.5, 'review_count':10},
        {'category':'knit_sweater', 'item_id':'001', 'gender':'공용', 'rating':4.0, 'review_count':2},
    ])
    reviews = pd.DataFrame([
        {'category':'outer', 'item_id':'001', 'review_id':'01', 'review':'가벼워요'},
        {'category':'knit_sweater', 'item_id':'001', 'review_id':'01', 'review':'부드러워요'},
    ])
    tables = {
        'musinsa_ranking':ranking, 'musinsa_add_info':info, 'musinsa_review':reviews,
        'naver_trend':pd.DataFrame([{'keyword':'경량패딩', 'period':'2026-11-01', 'ratio':'20', 'request_id':'x', 'collected_at':None}]),
        'youtube_candidate':pd.DataFrame([{'category':'아우터', 'keyword':'패딩', 'links':'https://example.invalid/a|https://example.invalid/b', 'source_file':'candidates.csv'}]),
    }
    def fake_fetch(table, category=None):
        return tables[table].copy(deep=True)
    monkeypatch.setattr(store, 'fetch', fake_fetch)
    monkeypatch.setattr(musinsa_sample, 'fetch', fake_fetch)
    monkeypatch.setattr(trend_files, 'fetch', fake_fetch)
    return tables


def test_local_paths_and_registry_are_separate(monkeypatch, tmp_path):
    assert store.ROOT == data_sources.PROJECT_ROOT
    for name, filename in store.DB_FILES.items():
        assert store.db_path(name) == (data_sources.PROJECT_ROOT / 'database' / filename).resolve()
        assert store.db_path(name, tmp_path) == (tmp_path / filename).resolve()
        assert data_sources.get_source(name) is None
    custom = tmp_path / 'custom.duckdb'
    monkeypatch.setenv('CART_SIGNAL_MUSINSA_DB', str(custom))
    assert store.db_path('musinsa', tmp_path / 'unused') == custom
    with pytest.raises(ValueError):
        store.db_path('hm')


def test_mode_default_and_explicit(monkeypatch):
    monkeypatch.delenv('CART_SIGNAL_EXTERNAL_SOURCE')
    assert not store.enabled()
    monkeypatch.setenv('CART_SIGNAL_EXTERNAL_SOURCE', 'DUCKDB')
    assert store.enabled()


def test_musinsa_existing_loader_contract(frames):
    bundle = musinsa_sample.load()
    assert set(bundle) == {'products','reviews','collected_at','categories'}
    assert len(bundle['products']) == len(bundle['reviews']) == 2
    assert set(bundle['products']['category']) == {'아우터','니트·스웨터'}
    assert bundle['products']['item_id'].tolist() == ['001','001']
    p, r, stamp = musinsa_sample.category_frames('아우터')
    assert len(p) == len(r) == 1 and p.iloc[0]['gender'] == '여'
    assert r.iloc[0]['review_id'] == '01' and '미상' in stamp
    with pytest.raises(ValueError):
        musinsa_sample.category_frames('invalid')


def test_naver_youtube_existing_loader_contract(frames):
    naver = trend_files.load_naver()
    assert list(naver.columns) == ['keyword','period','ratio','request_id','collected_at']
    assert naver.iloc[0]['ratio'] == 20
    assert isinstance(naver.iloc[0]['period'], pd.Timestamp)
    bundle = trend_files.load_youtube()
    assert bundle['videos'].empty and bundle['files'] == ['candidates.csv']
    assert len(bundle['candidates'].iloc[0]['links']) == 2


def test_csv_override_keeps_naver_behavior(frames, monkeypatch, tmp_path):
    pd.DataFrame({'날짜':['2026-11-01'],'CSV 키워드':[71]}).to_csv(tmp_path / 'trend.csv', index=False)
    monkeypatch.setenv('CART_SIGNAL_NAVER_DIR', str(tmp_path))
    assert trend_files.load_naver()['keyword'].tolist() == ['CSV 키워드']


def test_unknown_categories_are_not_silently_accepted(frames):
    frames['musinsa_ranking'].loc[0,'category'] = 'invalid'
    with pytest.raises(ValueError, match='미등록 카테고리'):
        musinsa_sample.load()


def test_category_market_duckdb_route(frames, monkeypatch):
    from agent_system.common_tools.external_data import category_market
    def analyze(category, p, r, naver, stamp):
        assert category == '아우터' and len(p) == len(r) == len(naver) == 1
        assert p.iloc[0]['item_id'] == '001'
        return {'category_market':{}}
    monkeypatch.setattr(category_market, 'analyze_category', analyze)
    assert category_market.build_category_market('아우터')['category_market']['external_source'] == 'duckdb'


def test_ranked_evidence_duckdb_route(frames, monkeypatch):
    from agent_system.tools.campaign import musinsa_ranked_evidence as ranked
    def analyze(p, info, r, subtype):
        assert len(p) == len(info) == len(r) == 1
        assert info.iloc[0]['category'] == 'outer' and subtype == '경량패딩'
        return {'ok':True}
    monkeypatch.setattr(ranked, 'analyze_ranked', analyze)
    assert ranked.load_ranked_evidence('아우터','경량패딩') == {'ok':True}


def test_missing_db_and_table_guard(monkeypatch, tmp_path):
    monkeypatch.setenv('CART_SIGNAL_MUSINSA_DB', str(tmp_path / 'missing.duckdb'))
    with pytest.raises(ValueError, match='허용되지 않은 테이블'):
        store.fetch('invalid')
    with pytest.raises(FileNotFoundError):
        store.fetch('musinsa_ranking')
    assert not (tmp_path / 'missing.duckdb').exists()


def test_common_connection_passes_read_only_flag(monkeypatch, tmp_path):
    fake = ModuleType('duckdb')
    calls = []
    connection = object()
    def connect(path, **kwargs):
        calls.append((path, kwargs))
        return connection
    fake.connect = connect
    # 실제 DuckDB가 없는 환경에서도 공통 연결의 인자를 독립적으로 검증.
    monkeypatch.setitem(sys.modules, 'duckdb', fake)
    path = data_sources.PROJECT_ROOT / 'common' / 'db_client.py'
    spec = importlib.util.spec_from_file_location('_r425_mock_db_client', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    db = tmp_path / 'local.duckdb'
    db.touch()
    opened = module.open_local_external_connection(db)
    # 실행 SQL 기록용 래퍼(common/sql_log.py)가 감싸므로 원래 연결을 꺼내 비교합니다.
    assert getattr(opened, '_connection', opened) is connection
    assert calls == [(str(db), {'read_only': True})]
    with pytest.raises(FileNotFoundError):
        module.open_local_external_connection(tmp_path / 'missing.duckdb')
    assert len(calls) == 1


def test_read_only_connection_and_query_on_temporary_database(monkeypatch, tmp_path):
    duckdb = pytest.importorskip('duckdb')
    from common.db_client import open_local_external_connection
    db = tmp_path / 'market.duckdb'
    with duckdb.connect(str(db)) as con:
        con.execute("CREATE TABLE musinsa_ranking AS SELECT 'outer' AS category, '001' AS item_id")
    monkeypatch.setenv('CART_SIGNAL_MUSINSA_DB', str(db))
    assert store.fetch('musinsa_ranking','outer')['item_id'].tolist() == ['001']
    with pytest.raises(ValueError):
        store.fetch('musinsa_ranking', "outer' OR 1=1 --")
    with open_local_external_connection(db) as con:
        with pytest.raises(duckdb.Error):
            con.execute('DROP TABLE musinsa_ranking')
    assert len(store.fetch('musinsa_ranking')) == 1
    with pytest.raises(FileNotFoundError):
        open_local_external_connection(tmp_path / 'missing.duckdb')


def test_import_verify_roundtrip_on_temporary_databases(monkeypatch, tmp_path):
    pytest.importorskip('duckdb')
    src, out = tmp_path/'input', tmp_path/'db'
    src.mkdir()
    for key in store.DB_FILES:
        monkeypatch.setenv(f'CART_SIGNAL_{key.upper()}_DB', str(out/store.DB_FILES[key]))
    categories = list(store.CATEGORIES)
    ids = [f'{i:03d}' for i in range(len(categories))]
    pd.DataFrame({'category':categories,'item_id':ids,'ranking':[1]*len(ids),'name':['샘플']*len(ids)}).to_csv(src/'ranking.csv',index=False)
    pd.DataFrame({'category':categories,'item_id':ids,'gender':['여']*len(ids),'rating':[4.5]*len(ids),'review_count':[1]*len(ids)}).to_csv(src/'add_info.csv',index=False)
    pd.DataFrame({'category':categories,'item_id':ids,'review_id':ids,'review':['샘플 리뷰']*len(ids)}).to_csv(src/'review.csv',index=False)
    pd.DataFrame({'날짜':['2026-11-01','2026-11-02'],'패딩':[10,20]}).to_csv(src/'shopping_daily.csv',index=False)
    pd.DataFrame({'상품 카테고리':['아우터'],'키워드':['패딩'],'등장 채널 수':[1],'근거 링크':['https://example.invalid/a'],'기준':['예시']}).to_csv(src/'keyword_candidates_rule_20261123.csv',index=False)
    # 운영 프로젝트의 실제 CSV를 읽지 않음.
    prepare = store.prepare_frames
    monkeypatch.setattr(store,'prepare_frames', lambda source: prepare(source, project=tmp_path))
    counts = store.import_data(src, out)
    assert counts['musinsa_ranking'] == len(categories) and counts['naver_trend'] == 2
    assert store.verify(out)['tables'] == counts
    assert sorted(musinsa_sample.load()['products']['item_id'].tolist()) == sorted(ids)
    assert trend_files.load_naver().sort_values('period')['ratio'].tolist() == [10,20]
