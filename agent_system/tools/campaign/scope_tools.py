"""신규 기획전의 상품군/과거 거래 채널. 고객 성별과 분리하고 구형 Run은 보존한다."""
from __future__ import annotations
import re

GROUPS = {'women': ('Ladieswear',), 'men': ('Menswear',),
          'both': ('Ladieswear', 'Menswear'),
          'all': ('Ladieswear', 'Menswear', 'Divided'),
          'legacy': ('Ladieswear', 'Divided')}
LABELS = {'women': '여성용(Ladieswear) 상품', 'men': '남성용(Menswear) 상품',
          'both': '여성용·남성용(Ladieswear·Menswear) 상품',
          'all': '지원 상품군 전체(Ladieswear·Menswear·Divided)',
          'legacy': '여성용(Ladieswear·Divided) 상품(구형 분석 범위)'}
CHANNELS = {'online': (2,), 'offline': (1,), 'all': (1, 2)}
CHANNEL_LABELS = {'online': '온라인', 'offline': '오프라인', 'all': '온라인·오프라인'}
LEGACY = {'product_gender': 'legacy', 'channel': 'online'}
MODEL_NOTE = '구매 예측은 상품 유형×색상 기준이며 상품 성별별·판매 채널별 구매 예측이 아닙니다. 기존 모델의 전체 채널 구매 이력을 사용합니다.'


def parse_scope(request):
    text = str(request or '')
    # 고객 성별은 상품 성별과 별개이며 원천 고객 테이블에 확인값이 없다.
    if re.search(r'(?:남성|여성|남자|여자)\s*(?:고객|회원|소비자|타[깃겟])|(?:고객|회원|타[깃겟])\s*(?:성별|은|는|을|를|이|가)\s*(?:남성|여성|남자|여자)', text):
        raise ValueError('고객 성별은 H&M 고객 데이터에서 확인할 수 없습니다. 상품 성별만 지정하거나 고객 성별 조건을 제외해 주세요.')
    if re.search(r'공용|유니섹스|unisex|아동|키즈|유아|어린이', text, re.I):
        raise ValueError('공용·아동 상품의 분류는 아직 검증되지 않았습니다. 여성용·남성용 또는 지원 상품군 전체 범위를 지정해 주세요.')
    if re.search(r'제외|아닌|아니라|말고|이외', text) and re.search(r'여성|남성|여자|남자|온라인|오프라인|매장', text):
        raise ValueError('부정·제외 조건이 포함되어 상품군 또는 채널을 안전하게 확정할 수 없습니다. 원하는 조건을 직접 지정해 주세요.')
    # 성별 단어가 상품을 수식하는 경우만 상품군으로 확정한다.
    merchandise = r'(?:의류|옷|상품|패션|아우터|셔츠|니트|경량\s*패딩|패딩|코트|팬츠|바지|재킷|자켓|티셔츠|컬렉션|기획전)'
    women = bool(re.search(r'(?:여성|여자)(?:용)?\s*'+merchandise+r'|여성복|여자옷|\bwomen(?:’s|\x27s)?\s+apparel|womenswear', text, re.I))
    men = bool(re.search(r'(?:남성|남자)(?:용)?\s*'+merchandise+r'|남성복|남자옷|\bmen(?:’s|\x27s)?\s+apparel|menswear', text, re.I))
    if re.search(r'(?:남성|여성|남자|여자)\s*(?:에게|(?:을|를)?\s*대상|위한|만\s*대상)|(?:남성|여성|남자|여자)\s*\d+\s*대', text):
        raise ValueError('고객 성별 조건을 적용할 수 없습니다. 상품 성별과 고객 조건을 구분해 주세요.')
    if re.search(r'(?:여성|여자)\s*(?:및|과|와|·|/|,|&|이랑)\s*(?:남성|남자)|(?:남성|남자)\s*(?:및|과|와|·|/|,|&|이랑)\s*(?:여성|여자)', text):
        women = men = True
    if not (women or men) and re.search(r'여성|남성|여자|남자', text):
        raise ValueError('상품 성별 조건을 명확히 지정해 주세요. 예: 여성 의류 또는 남성 의류.')
    if re.search(r'남녀|남여', text):
        women = men = True
    gender = 'women' if women and not men else 'men' if men and not women else 'both' if women and men else 'all'
    offline = bool(re.search(r'오프\s*라인|매장|팝업\s*스토어', text))
    online = bool(re.search(r'온\s*라인|비대면', text))
    if re.search(r'온\s*[·ㆍ/＆&-]?\s*오프라인|전체\s*채널|모든\s*채널', text):
        online = offline = True
    channel = 'online' if online and not offline else 'offline' if offline and not online else 'all'
    return {'product_gender': gender, 'channel': channel}


def normalize(scope):
    if not isinstance(scope, dict) or set(scope) != {'product_gender', 'channel'} or scope['product_gender'] not in GROUPS or scope['channel'] not in CHANNELS:
        raise ValueError('기획전 상품군·채널 조건이 올바르지 않습니다.')
    return dict(scope)


def plan_scope(plan=None):
    return normalize((plan or {}).get('campaign_scope', LEGACY))


def bind_plan(plan, scope):
    scope = normalize(scope)
    if 'campaign_scope' in plan and plan_scope(plan) != scope:
        raise ValueError('이미 확정된 상품군·채널 조건과 다릅니다. 새 분석을 시작하세요.')
    return {**plan, 'campaign_scope': scope}


def run_scope(run):
    scope = normalize(run.get('campaign_scope', LEGACY))
    if run.get('period_plan') and plan_scope(run['period_plan']) != scope:
        raise ValueError('상품군·채널과 공통 분석 계획이 다릅니다. 새 분석을 시작하세요.')
    return scope


def labels(plan=None):
    scope = plan_scope(plan)
    return LABELS[scope['product_gender']], CHANNEL_LABELS[scope['channel']]


def eligible_articles(articles, scope):
    scope = normalize(scope)
    if 'index_group_name' not in articles:
        raise ValueError('H&M 상품군 분류 컬럼이 없습니다.')
    out = articles.loc[articles['index_group_name'].isin(GROUPS[scope['product_gender']])].copy()
    if out.empty and scope['product_gender'] != 'legacy':
        raise ValueError('지정 상품군의 H&M 상품을 확인할 수 없습니다. 다른 상품군으로 대체하지 않습니다.')
    return out


def channel_sql(plan=None):
    # 기존 SQL의 연령/날짜 파라미터 순서를 유지. 값은 위 허용 목록에서만 생성한다.
    ids = CHANNELS[plan_scope(plan)['channel']]
    return 't.sales_channel_id = 2' if ids == (2,) else 't.sales_channel_id = 1' if ids == (1,) else 't.sales_channel_id IN (1, 2)'


def unsupported_scope(request):
    try: parse_scope(request)
    except ValueError as exc: return str(exc)
    return ''


def image_terms(gender):
    return {'women': ("women's apparel", 'adult female fashion models'),
            'men': ("men's apparel", 'adult male fashion models'),
            'both': ("women's and men's apparel", 'adult female and/or male fashion models'),
            'all': ('adult apparel, no unisex classification implied', 'adult fashion models'),
            'legacy': ("women's apparel", 'adult female fashion models')}[gender]


# 관련 기능 통합
import re

# 기존 선택 사전의 표준 이름과 동일하게 유지한다.
COLOR_ALIASES = {'블랙':'Black','검정':'Black','라이트베이지':'Light Beige','밝은베이지':'Light Beige','다크베이지':'Dark Beige','화이트':'White','네이비':'Dark Blue','그레이':'Grey','회색':'Grey','라이트블루':'Light Blue','그린카키':'Greenish Khaki','카키':'Greenish Khaki','베이지':'Beige','다크블루':'Dark Blue','옐로위시브라운':'Yellowish Brown','노란빛브라운':'Yellowish Brown'}
DISPLAY = {'Black':'블랙','Greenish Khaki':'그린 카키','Beige':'베이지','White':'화이트','Dark Blue':'다크 블루','Light Beige':'라이트 베이지','Dark Beige':'다크 베이지','Grey':'그레이','Light Blue':'라이트 블루','Yellowish Brown':'옐로위시 브라운'}


def korean_color(color):
    return DISPLAY.get(color, color)


def mentioned_color(text, colors):
    normalized = re.sub(r'\s+','',str(text)).casefold()
    hits = []
    for color in colors:
        aliases = [color, korean_color(color), *[k for k,v in COLOR_ALIASES.items() if v==color]]
        for alias in aliases:
            key = re.sub(r'\s+','',alias).casefold()
            if not key: continue
            for match in re.finditer(re.escape(key),normalized):
                hits.append((match.start(),match.end(),color))
    # 라이트 베이지 안의 베이지처럼 포함된 짧은 별칭만 제외한다.
    winners = {c for a,b,c in hits if not any(x<=a and b<=y and (x<a or b<y) for x,y,_ in hits)}
    return next(iter(winners)) if len(winners)==1 else None


# 관련 기능 통합
from datetime import date, timedelta
import re

MONTH_SEASONS = ('겨울','겨울','봄','봄','봄','여름','여름','여름','가을','가을','가을','겨울')
ENGLISH = {'봄':'SPRING','여름':'SUMMER','가을':'AUTUMN','겨울':'WINTER'}


def explicit_seasons(text):
    """긍정적으로 명시한 계절만 추출하고 봄버 등의 상품명은 제외한다."""
    text = str(text or '')
    if re.search(r'또는|혹은|예시|비교', text):
        return []
    pattern = re.compile(r'(?<![가-힣A-Za-z])(?:(?:올해|올|초|한|늦)\s*)?(봄|여름|가을|겨울)(?=$|[^가-힣A-Za-z]|철|용|옷|의류|상품|기획전|시즌|부터|에|을|은|과|로|의|까지|맞이|느낌|분위기|컬렉션|스타일|이|가|만)')
    hits = []
    for match in pattern.finditer(text):
        tail = text[match.end():]
        if re.match(r'\s*(?:이|가|은|는|을|를)?\s*(?:말고|아닌|아니라|제외)', tail):
            continue
        hits.append(match.group(1))
    english = {'spring':'봄','summer':'여름','autumn':'가을','winter':'겨울'}
    for match in re.finditer(r'(?i)(?<![A-Za-z])(spring|summer|autumn|winter)(?![A-Za-z])',text):
        hits.append(english[match.group(1).lower()])
    return list(dict.fromkeys(hits))


def resolve_season(request='', dates=None, *, precision='exact', explicit=None):
    explicit = explicit_seasons(request) if explicit is None else list(dict.fromkeys(explicit))
    if any(s not in ENGLISH for s in explicit):
        raise ValueError('명시 계절이 올바르지 않습니다.')
    counts = {}
    months = []
    if dates:
        try:
            start, end = (date.fromisoformat(str(dates[k])) for k in ('start','end'))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError('기획전 운영 기간 형식 오류') from exc
        if start > end or (end-start).days > 366:
            raise ValueError('기획전 운영 기간 범위 오류')
        if precision == 'month':
            from calendar import monthrange
            start = start.replace(day=1)
            end = end.replace(day=monthrange(end.year,end.month)[1])
        cursor = start
        while cursor <= end:
            season = MONTH_SEASONS[cursor.month-1]
            counts[season] = counts.get(season, 0)+1
            month = cursor.strftime('%Y-%m')
            if month not in months: months.append(month)
            cursor += timedelta(days=1)
    ranked = sorted(counts, key=lambda s:-counts[s])
    # 동률일 때는 두 계절을 함께 표기한다. 여러 계절 운영 정보는 별도 보존한다.
    selected = explicit or [s for s in ranked if counts[s]==counts[ranked[0]]]
    return {'season':'·'.join(selected) or '계절 중립',
            'season_en':' / '.join(ENGLISH[s] for s in selected) or 'COLLECTION',
            'source':'explicit' if explicit else 'period' if counts else 'neutral',
            'period_seasons':ranked,'season_days':counts,'campaign_months':months,
            'season_conflict':bool(explicit and ranked and not set(explicit).intersection(s for s in ranked if counts[s]==counts[ranked[0]])),
            'period_precision':precision if dates else None}


def from_campaign(run=None, campaign=None):
    run = run or {}; values = (campaign or {}).get('values') or {}
    plan = run.get('period_plan') or {}
    dates = run.get('campaign_dates')
    if plan.get('campaign_start') and plan.get('campaign_end'):
        dates = {'start':plan['campaign_start'],'end':plan['campaign_end']}
    precision = (plan.get('schedule_interpretation') or run.get('schedule_interpretation') or {}).get('precision','exact')
    if not dates:
        from agent_system.tools.campaign.period_context import parse_period
        dates = parse_period(values.get('schedule'))
    return resolve_season(run.get('request',''), dates, precision=precision, explicit=run.get('marketing_seasons'))


def season_words(context=None):
    season = (context or {}).get('season','계절 중립')
    if season == '계절 중립':
        return '일상', 'COLLECTION', '데일리 워드로브'
    return season, (context or {}).get('season_en','COLLECTION'), {'겨울':'윈터 워드로브','봄':'스프링 워드로브','여름':'서머 워드로브','가을':'가을 워드로브'}.get(season,f'{season} 워드로브')
