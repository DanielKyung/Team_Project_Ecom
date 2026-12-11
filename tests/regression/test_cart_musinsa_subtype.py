"""V4.28 네이버·H&M·무신사 세부 유형 판단 근거 분리 테스트."""
from agent_system.tools.campaign.subtype_selection import review_options, guide, collect_musinsa_subtype_evidence


def _inv():
    return {
        '경량패딩': {'purchases': 1328, 'colors': [{'name': 'Black', 'purchases': 721}]},
        '재킷': {'purchases': 25687, 'colors': [{'name': 'Black', 'purchases': 11372}]},
        '코트': {'purchases': 24249, 'colors': [{'name': 'Black', 'purchases': 6629}]},
    }


def test_market_evidence_changes_reference_order_without_fake_naver_growth():
    market = {
        '경량패딩': {'status': 'observed', 'related_products': 40, 'explicit_lightweight': 19,
                  'related_reviews': 881},
        '재킷': {'status': 'observed', 'related_products': 0, 'related_reviews': 0},
        '코트': {'status': 'observed', 'related_products': 12, 'related_reviews': 55},
    }
    opts = review_options('아우터', {'경량패딩': {'category': '아우터', 'recent_growth': 1.97}}, _inv(), market)
    assert [o['keyword'] for o in opts] == ['경량패딩', '코트', '재킷']
    assert [o['evidence_level'] for o in opts] == ['naver_hm_musinsa', 'hm_musinsa', 'hm_only']
    assert opts[1]['growth'] is None
    output = guide(opts)
    assert '경량 표현 명시 19개' in output
    assert '관련 상품명 잠정 후보 12개' in output
    assert '판매량·긍정 평가·시장 점유율이 아닙니다' in output


def test_broad_padding_is_not_specific_lightweight_proof():
    market = {'경량패딩': {'status': 'observed', 'related_products': 40,
                       'explicit_lightweight': 0, 'related_reviews': 881}}
    opts = review_options('아우터', {'경량패딩': {'recent_growth': .2}}, _inv(), market)
    assert opts[0]['evidence_level'] == 'naver_hm'
    assert '경량 표현 명시 0개' in guide(opts)


def test_missing_market_data_not_scored_as_low_interest():
    opts = review_options('아우터', {'경량패딩': {'recent_growth': .2}}, _inv(), {})
    assert opts[0]['evidence_level'] == 'naver_hm'
    assert '무신사 유형별 비교 자료 미확보' in guide(opts)


def test_real_loader_contract_with_mock(monkeypatch):
    from agent_system.tools.campaign import musinsa_ranked_evidence
    def fake(category, key):
        if key == '코트':
            raise FileNotFoundError('missing')
        return {'related_products': 40, 'lightweight_named_products': 19,
                'related_reviews': 881, 'eligible_products': 65,
                'gender_scope': '여성·공용', 'basis': '상품명 규칙'}
    monkeypatch.setattr(musinsa_ranked_evidence, 'load_ranked_evidence', fake)
    data = collect_musinsa_subtype_evidence('아우터', ['경량패딩', '코트'])
    assert data['경량패딩']['explicit_lightweight'] == 19
    assert data['코트']['status'] == 'unavailable'
    assert 'reason' in data['코트']
