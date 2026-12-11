"""Slack 자연어 색상 선택 표현 회귀 테스트 (외부 서비스 의존성 없음)."""
import pytest
from agent_system.tools.campaign.subtype_selection import parse_selection


@pytest.fixture
def options():
    return [{'keyword': '경량패딩', 'growth': .2, 'colors': [
        {'name': 'Black', 'purchases': 881},
        {'name': 'Greenish Khaki', 'purchases': 318},
        {'name': 'Beige', 'purchases': 289},
        {'name': 'Dark Blue', 'purchases': 170},
    ]}]


@pytest.mark.parametrize('sentence', [
    '경량패딩 블랙, 그린 카키 색으로 정할게',
    '경량패딩으로 하고 블랙이랑 그린 카키 색으로 정할게',
    '경량패딩 블랙, 그린 카키 색상으로 고를게',
    '경량패딩 블랙, 그린 카키 색으로 할게',
    '경량패딩 블랙, 그린 카키',
])
def test_two_colors_in_natural_phrase(options, sentence):
    assert parse_selection(sentence, options) == {
        'subtype': '경량패딩', 'colors': ['Black', 'Greenish Khaki']
    }


def test_three_colors(options):
    assert parse_selection('경량패딩 블랙, 그린 카키, 베이지 색으로 정할게', options) == {
        'subtype': '경량패딩', 'colors': ['Black', 'Greenish Khaki', 'Beige']
    }


def test_four_colors_rejected(options):
    with pytest.raises(ValueError, match='1~3개'):
        parse_selection('경량패딩 블랙, 그린 카키, 베이지, 다크 블루 색으로 정할게', options)


def test_unknown_color_rejected(options):
    with pytest.raises(ValueError, match='색상을 정확히'):
        parse_selection('경량패딩 블랙, 빨강 색으로 정할게', options)
