"""13단계 최종 문장에 랭킹 관찰과 H&M 실증을 구분해 제시하는지 검증."""
from agent_system.tools.content.copy_tools import selection_brief


def _input(hm=True):
    summary = {
        'candidates': [{'label': '색상별 스타일링 선택'}, {'label': '상품별 디자인 상세 비교'}],
        'ranked_evidence': {
            'related_products': 40, 'related_reviews': 881,
            'related_shapes': [{'label': '후드형', 'products': 17},
                               {'label': '푸퍼형', 'products': 5},
                               {'label': '크롭형', 'products': 3}],
        },
        'verified_designs': [
            {'label': '스탠드칼라', 'products': 1, 'matched_ids': ['0775825001']},
            {'label': '셔츠형 칼라', 'products': 1, 'matched_ids': ['0837810001']},
            {'label': '봄버형', 'products': 1, 'matched_ids': ['0830545001']},
        ] if hm else [],
    }
    selected = {'points': ['색상별 스타일링 선택', '상품별 디자인 상세 비교']}
    campaign = {'values': {'category': '아우터', 'subtype': '경량패딩',
                           'colors': 'Black, Greenish Khaki'}}
    return summary, selected, campaign


def test_final_summary_compares_market_observation_and_verified_hm():
    text = selection_brief(*_input())
    final = text.split('**현재 정리:**', 1)[1]
    assert '후드형·푸퍼형·크롭형' in final
    assert '스탠드칼라·셔츠형 칼라·봄버형' in final
    assert 'Black·Greenish Khaki' in final
    assert '해당 상품별' in final
    assert '판매량·선호도' in final
    assert '보온 성능·착용감' in final


def test_no_unverified_hm_shape_assertion():
    text = selection_brief(*_input(hm=False))
    final = text.split('**현재 정리:**', 1)[1]
    assert '스탠드칼라' not in final and '후드형' not in final
    assert '확인되지 않은 성능 표현은 제외' in final
