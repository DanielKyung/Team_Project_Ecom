"""V4.2 색상 1~3개 및 10단계 승인 요약 검증 (외부 DB 불필요)."""
import pytest
from agent_system.tools.campaign.subtype_selection import parse_selection
from agent_system.tools.campaign.category_confirmation import build_step10_request


@pytest.fixture
def options():
    return [{'keyword': '경량패딩', 'colors': [
        {'name': 'Black', 'purchases': 881},
        {'name': 'Greenish Khaki', 'purchases': 318},
        {'name': 'Beige', 'purchases': 289},
        {'name': 'Dark Blue', 'purchases': 170},
    ]}]


@pytest.mark.parametrize('text,count', [
    ('유형: 1, 색상: Black', 1),
    ('유형: 1, 색상: Black, Beige', 2),
    ('유형: 1, 색상: Black, Beige, Dark Blue', 3),
])
def test_one_to_three_colors(options, text, count):
    assert len(parse_selection(text, options)['colors']) == count


def test_four_colors_rejected(options):
    with pytest.raises(ValueError, match='1~3개'):
        parse_selection('유형: 1, 색상: Black, Beige, Dark Blue, Greenish Khaki', options)


def test_duplicates_not_counted(options):
    assert parse_selection('유형: 1, 색상: Black, Black, Beige', options)['colors'] == ['Black', 'Beige']


def test_subtype_only_has_no_color(options):
    assert parse_selection('경량패딩으로 할게', options)['colors'] == []


def make_run(colors):
    rows = [{'article_id': '0000000001', 'prod_name': 'Lightweight padded jacket',
             'selected_subtype': '경량패딩', 'keyword_match_verified': True,
             'colour_group_name': c, 'winter_online_purchases': 10 + i}
            for i, c in enumerate(colors)]
    return {
        'review_category': '아우터', 'subtype_flow': True,
        'selected_subtype': '경량패딩', 'selected_colors': colors,
        'verified_candidate_ids': [r['article_id'] for r in rows],
        'verified_candidate_rows': rows,
    }


def test_approval_prompt_contains_every_selected_option():
    run = make_run(['Black'])
    request = build_step10_request(run)
    assert '주력상품 선정을 확정하시겠습니까?' not in request['question']
    assert request['question'].count('■ 과거 H&M 판매 참고 사례 확인 및 상품 구성 방향 검토') == 1
    assert '대분류: 아우터' in request['question']
    assert '소분류: 경량패딩' in request['question']
    assert 'Black' in request['question']
    assert '0000000001' in request['question']
    assert request['updates']['products'] == '0000000001'


def test_four_colors_not_approvable():
    with pytest.raises(ValueError, match='1~3개'):
        build_step10_request(make_run(['Black', 'Beige', 'Dark Blue', 'Greenish Khaki']))


def test_unverified_products_cannot_be_approved():
    run = make_run(['Black'])
    run['verified_candidate_rows'][0]['keyword_match_verified'] = False
    with pytest.raises(ValueError, match='검증'):
        build_step10_request(run)


def test_missing_color_product_cannot_be_approved():
    run = make_run(['Black', 'Beige'])
    run['verified_candidate_rows'] = run['verified_candidate_rows'][:1]
    with pytest.raises(ValueError):
        build_step10_request(run)
