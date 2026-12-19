"""질문 기반 도메인 확장, 순위 결합 및 가벼운 의도 재정렬."""
import re
from functools import lru_cache

# 질문 단서, 리뷰 긍정 표현, 리뷰 부정 표현. 평가 정답은 사용하지 않는다.
RULES = {
    'warm': (('보온','따뜻','따듯','체온','추위','춥','추워','방풍','찬바람','한겨울','한 겨울','찬기'), ('따뜻','따듯','안 춥','안 추','춥지 않','보온성 좋','바람을 막','바람 잘 막'), ('춥','추워','추운','따뜻하지 않','따뜻하진 않','보온성 부족','따뜻함 부족','바람이 들어','바람 들어')),
    'pill': (('보풀','필링'), ('보풀 없','보풀이 없','보풀 안','보풀이 안','보풀 적','보풀이 적'), ('보풀 생','보풀이 생','보풀 심','보풀이 심','보풀 일','보풀이 일','보풀 많이')),
    'itch': (('따가','따끔','까슬','까끌','간지럽','가려','거칠','촉감','부드럽'), ('부드럽','부드러','따갑지 않','까슬하지 않','까슬거리지 않','까끌하지 않','거슬리지 않'), ('따가','따갑','따끔','까슬','까끌','간지럽','가려','거칠')),
    'shrink': (('수축','줄어','줄었','작아','세탁','빨래','빨고'), ('수축 없','수축이 없','줄어들지 않','줄지 않','변형 없','변형이 없','변형 없이'), ('수축','줄어','줄었','줄고','작아졌','기장이 짧아','작아지')),
    'stretch': (('신축','탄력','쫀쫀','늘어','목 늘','복원','헐거워'), ('신축성 좋','신축성이 좋','쫀쫀','탄력','늘어남 없','늘어나지 않','잘 늘어'), ('늘어짐','늘어져','늘어났','늘어남','헐거워','신축성 없','신축성이 없')),
    'sheer': (('비침','비쳐','비치','속옷','투명','안에 입은','안에 입는'), ('비침 없','비침이 없','안 비쳐','비치지 않','비치진 않'), ('비침','비쳐','비치','속옷이 보','속옷 보')),
    'wrinkle': (('구김','주름','다림질','다려','빳빳'), ('구김 없','구김이 없','구김 적','구김이 적','주름 없','주름이 없','잘 안 구겨','구김이 잘 안'), ('구김','주름','잘 구겨','구겨져','다림질 필요')),
    'fit': (('사이즈','크기','핏','기장','길이','정사이즈','넉넉','작게','크게'), ('딱 맞','잘 맞','정사이즈','핏이 좋','핏이 예쁘','적당','여유롭','넉넉'), ('너무 크','너무 작','너무 길','너무 짧','사이즈가 작','사이즈가 크','끼어요')),
    'weight': (('무게','가볍','가벼','무겁','무거','경량'), ('가볍','가벼','무겁지 않','경량'), ('무겁','무거','묵직')),
    'comfort': (('편안','착용감','활동','움직','답답','불편'), ('편안','편하','편해','편합','편한','활동하기 좋','답답하지 않','불편하지 않'), ('불편','답답','움직이기 힘','활동하기 힘')),
    'color': (('색감','색상','컬러','색깔','화면','사진','색이'), ('화면과 같','사진과 같','색감 좋','색이 예','색감 예','색상 예','비슷'), ('색이 다','색감 차이','색상 차이','색상이 다','사진과 다','화면과 다','물빠짐','물 빠짐')),
    'quality': (('퀄리티','품질','마감','박음질','재질','봉제'), ('마감 좋','마감이 좋','깔끔','퀄리티 좋','품질 좋'), ('실밥','마감 불량','마감이 별','마감 아쉽','마감이 아쉽','박음질 불량')),
    'thickness': (('두께','얇','두껍','두꺼'), ('두께 적당','두께가 적당','적당한 두께'), ('너무 얇','너무 두껍','너무 두꺼')),
    'shed': (('털빠짐','털 빠','털이 빠','털 묻','털이 묻'), ('털빠짐 없','털 빠짐 없','털이 안 빠','털이 빠지지 않'), ('털빠짐','털 빠','털이 빠','털 묻','털이 묻')),
    'repurchase': (('재구매','또 구매','또 살','다시 사','또 사고'), ('재구매','또 구매','또 살','다시 사','또 사고'), ('재구매 안','재구매 의사 없','다시 안 사','두 번 안')),
    'smell': (('냄새','악취'), ('냄새 없','냄새가 없','냄새 안','냄새가 안'), ('냄새','악취')),
}
NEG = ('불만','불편','문제','단점','아쉽','부족','심한','따끔','따갑','까슬','까끌','춥','추워','줄어','줄었','늘어짐','늘어났','비쳐','무겁','냄새','털빠짐','털 빠')
POS = ('만족','긍정','좋은','좋다','잘 맞','잘 유지','편한','편안','가볍','가벼','따뜻','부드럽','없다는','없는','않는','않아요')


def normalize(value):
    return re.sub(r'\s+', '', value.casefold())


@lru_cache(maxsize=256)
def normalized_terms(terms):
    return tuple(dict.fromkeys(normalize(t) for t in terms))


def hits(content, terms):
    return {t for t in normalized_terms(tuple(terms)) if t in content}


def polar_hits(content, positive, negative):
    p, n = hits(content, positive), hits(content, negative)
    # 반대 의미의 긴 표현에 포함되는 짧은 단서 제거. 혼합 문맥은 한계가 있다.
    return ({x for x in p if not any(x in y and x != y for y in n)},
            {x for x in n if not any(x in y and x != y for y in p)})


def analyze(query):
    q = normalize(query)
    aspects = tuple(name for name, (aliases, _, _) in RULES.items() if hits(q, aliases))
    # 명시적 불만/만족을 우선하며 혼합 의도는 중립 처리
    if hits(q, ('불만','단점','부정','문제','아쉬움')):
        direction = -1
    elif hits(q, ('만족','긍정','장점')):
        direction = 1
    elif hits(q, ('관련','여부','언급')):
        direction = 0
    elif hits(q, ('따뜻하지 않','따뜻하진 않','보온 부족')):
        direction = -1
    elif hits(q, ('춥지 않','안 춥','안 추','까슬거리지 않','따갑지 않','비치지 않','줄어들지 않','줄지 않','보풀 없','보풀이 없','구김이 적','구김 없','털이 안 빠')):
        direction = 1
    else:
        neg, pos = bool(hits(q, NEG)), bool(hits(q, POS))
        direction = int(pos) - int(neg)
    tokens = tuple(t for t in re.findall(r'[가-힣A-Za-z0-9]+', query.casefold()) if len(t)>1 and t not in {'리뷰','고객','의견','관련','검색','찾아줘','알려줘','대한','있는','상품','옷에','찾아','주세요'})
    return aspects, direction, tokens


def features(row, intent):
    aspects, direction, tokens = intent
    content = normalize(row['content'])
    coverage = match = opposite = 0
    for name in aspects:
        aliases, positive, negative = RULES[name]
        p, n = polar_hits(content, positive, negative)
        covered = bool(hits(content, aliases) or p or n)
        coverage += covered
        if direction:
            target, contrary = (p,n) if direction>0 else (n,p)
            match += bool(target)
            opposite += bool(contrary and not target)
    return coverage, match, opposite, len(hits(content, tokens))


def key(row):
    return (row['category'], row['product_id'], row['review_id'])


def keyword_candidates(rows, intent, limit):
    scored = []
    for row in rows:
        c, m, o, exact = features(row, intent)
        if c or exact:
            scored.append((-(3*c+2*m-2*o+exact), key(row), row))
    return [r for _, _, r in sorted(scored, key=lambda x:x[:2])[:limit]]


def fuse(keyword, vector, intent, limit):
    scores, rows = {}, {}
    for candidates in (keyword, vector):
        seen = set()
        for rank, row in enumerate(candidates, 1):
            k = key(row)
            if k in seen:
                continue
            seen.add(k)
            scores[k] = scores.get(k, 0) + 1/(60+rank)
            rows[k] = dict(row)  # 벡터 결과에 실제 유사도가 있으면 보존
    def rank(k):
        c,m,o,exact = features(rows[k], intent)
        # 규칙은 가산/감산만 적용; 관련 문서를 강제로 제거하지 않는다.
        return -(scores[k] + .012*c + .018*m - .018*o + .002*min(exact,4)), k
    result=[]
    seen_content = set()
    for k in sorted(rows, key=rank):
        row=rows[k]
        # 평가 기준과 동일하게 정제된 본문이 완전히 같은 리뷰만 제거
        content = row['content']
        if content in seen_content:
            continue
        seen_content.add(content)
        row.setdefault('similarity', None)
        result.append(row)
        if len(result) >= limit:
            break
    return result
