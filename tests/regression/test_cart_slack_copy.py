"""11~13단계 Slack 본문 표현만 경량화하고 근거를 보존하는 회귀 테스트."""
from agent_system.tools.content.selling_point_tools import review_brief
from pathlib import Path


def test_review_brief_is_scoped_and_short():
    market = {'category': '아우터', 'sample_reviews': 1891, 'saved_rows': [
        {'source': 'musinsa', 'aspect': '사이즈', 'mention_reviews': 719},
        {'source': 'musinsa', 'aspect': '보온성', 'mention_reviews': 565},
        {'source': 'musinsa', 'aspect': '색감', 'mention_reviews': 522},
    ]}
    text = review_brief(market, '경량패딩')
    assert '아우터 전체' in text and '경량패딩만 선별한 리뷰가 아니' in text
    assert '719건' in text and '565건' in text and '522건' in text
    assert len(text) < 650


def test_step10_workflow_does_not_duplicate_approval_copy():
    text = Path('agent_system/orchestrator/tools/workflow.py').read_text(encoding='utf-8')
    assert '아래 선택 옵션과 상품별 근거를 확인하고 [승인] 또는 [반려] 버튼을 눌러 주세요.' not in text
