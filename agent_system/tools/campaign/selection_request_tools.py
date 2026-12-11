"""마케터가 4·10단계에서 분석할 카테고리를 지정할 때 사용하는 순수 파서."""
from __future__ import annotations
import re

CATEGORIES = ('긴소매 티셔츠','니트·스웨터','반소매 티셔츠','셔츠·블라우스','아우터')
_ALIASES = {
 '아우터':'아우터', '니트':'니트·스웨터','스웨터':'니트·스웨터','니트스웨터':'니트·스웨터',
 '셔츠':'셔츠·블라우스','블라우스':'셔츠·블라우스','셔츠블라우스':'셔츠·블라우스',
 '긴소매티셔츠':'긴소매 티셔츠','긴팔티셔츠':'긴소매 티셔츠',
 '반소매티셔츠':'반소매 티셔츠','반팔티셔츠':'반소매 티셔츠'
}

def parse_category_review(message: str) -> str | None:
    """명시적 카테고리 검토 요청만 허용. 확정·승인·복수 비교 요청은 여기서 처리하지 않음."""
    s=str(message or '').strip().rstrip('.!')
    # 카테고리 선택과 세부 유형 질문이 같이 들어오는 대표 대화 경로.
    natural = re.fullmatch(r"(?:좋아[,.]?\s*)?(아우터|니트|스웨터|니트·스웨터|셔츠·블라우스|긴소매 티셔츠|반소매 티셔츠)\s*(?:으?로)\s*(?:할게|갈게|결정할게|선택할게)(?:(?:[.!]\s*)?(?:어떤|무슨)\s*.*(?:종류|유형).*)?", s)
    if natural:
        return _ALIASES.get(re.sub(r'[\s·/\-]', '', natural.group(1)))
    if re.search(r'확정|승인|선택완료|상품\s*ID',s):
        return None
    s=re.sub(r'\s*(?:부터|도|로|을|를|는|은)?\s*(?:분석|비교|검토|보여줘|해줘|해\s*줘|해주세요|해\s*주세요|보고싶어|볼게|골라볼게|선택할게).*$', '', s)
    s=re.sub(r'^\s*(?:카테고리(?:는|를|로)?\s*|이번에는\s*|다른\s*|다음은\s*)','',s)
    key=re.sub(r'[\s·/\-]', '', s)
    return _ALIASES.get(key)


def parse_category_confirmation(message: str) -> str | None:
    """'분석해줘'와 구분되는 대분류 결정 표현만 인식한다."""
    s = str(message or '').strip().rstrip('.!?~ ')
    match = re.fullmatch(
        r"(?:좋아[,.]?\s*)?(아우터|니트|스웨터|니트·스웨터|셔츠|블라우스|셔츠·블라우스|긴소매 티셔츠|반소매 티셔츠)"
        r"\s*(?:으로|로)\s*(?:할게|갈게|결정할게|선택할게|확정할게|진행할게)"
        r"(?:요)?(?:[.!]\s*(?:어떤|무슨)\s*.*(?:종류|유형).*)?",
        s,
    )
    if not match:
        return None
    return _ALIASES.get(re.sub(r'[\s·/\-]', '', match.group(1)))


# 관련 기능 통합
import re


def requested_subtype_review(message: str, options: list[dict]) -> str | None:
    """현재 승인 상품군의 실제 후보 이름과 일치하는 분석 명령만 허용."""
    raw = str(message or '').strip().rstrip(' .!?~')
    normalized = re.sub(r'\s+', '', raw)
    for option in options:
        name = str(option.get('keyword') or '')
        if not name:
            continue
        prefix = re.escape(re.sub(r'\s+', '', name))
        # 유형/색상 선택 및 부정/비교 명령은 상세 분석으로 오인하지 않는다.
        if re.fullmatch(prefix + r'(?:에대해)?(?:상세|색상별|색상|세부)?(?:분석|비교|구매추이)(?:다시)?(?:해줘|해주세요|해|보여줘|보여주세요)', normalized):
            return name
        if re.fullmatch(prefix + r'(?:에대해)?(?:상세|색상별|색상|세부)?(?:분석|비교)(?:결과)?(?:다시)?보여줘', normalized):
            return name
    return None


def render_subtype_review(option: dict) -> str:
    """저장된 검증 근거만으로 유형별 상세 설명을 구성한다."""
    subtype = str(option['keyword'])
    count = int(option.get('purchases') or 0)
    growth = option.get('growth')
    naver = (f'네이버 상대 관심도 기간 변화: {growth:+.1%}' if isinstance(growth, (int, float))
             else '네이버 상대 관심도 변화: 비교 근거 미확보')
    market = option.get('musinsa_evidence') or {}
    if market.get('status') == 'observed':
        musinsa = (f"무신사 관련 상품명 잠정 후보 {int(market.get('related_products') or 0)}개 / "
                   f"연결 리뷰 {int(market.get('related_reviews') or 0)}건 (판매량 아님)")
        if subtype == '경량패딩':
            musinsa += f" / 경량 표현 명시 {int(market.get('explicit_lightweight') or 0)}개"
    else:
        musinsa = '무신사 유형별 연결 근거 미확보'
    return (f'■ {subtype} 상세 분석 (미선택·미승인)\n'
            f'H&M {option.get("period_label") or "과거 핵심 월 온라인 구매"}: {count:,}건\n'
            f'{naver}\n{musinsa}\n'
            '색상별 구매 그래프와 표를 함께 제공합니다. 다른 유형도 계속 분석할 수 있습니다.\n'
            '확정할 때만 유형 1개와 색상 1~3개를 함께 말씀하세요. '
            '예: 경량패딩 블랙이랑 그린카키로 할게.\n'
            '과거 구매·검색 관심도·무신사 표본은 서로 다른 지표이며 현재 판매량을 뜻하지 않습니다.')
