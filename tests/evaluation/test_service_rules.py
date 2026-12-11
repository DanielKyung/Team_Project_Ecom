"""기존 R42.8.3 서비스 함수 직접 검증. 가상 입력이며 실데이터 성능이 아님."""

# 평가 모듈의 기존 import 이름 및 직접 실행 호환성 유지
import sys as _layout_sys
from pathlib import Path as _LayoutPath
_layout_root = _LayoutPath(__file__).resolve().parents[2]
for _layout_path in (_layout_root, _layout_root / "evaluation_metrics"):
    if str(_layout_path) not in _layout_sys.path:
        _layout_sys.path.insert(0, str(_layout_path))

import sys
from pathlib import Path
import pytest
from agent_system.tools.targeting import audience_tools as audience
from agent_system.tools.content import page_render_tools as page

@pytest.mark.parametrize('text,lo,hi',[('20~30대',20,39),('30대',30,39),('25~34세',25,34),('2030대',20,39)])
def test_age(text,lo,hi):
    assert audience.parse_age(text)=={'age_min':lo,'age_max':hi}

def test_age_partition():
    assert audience.valid_counts({'before_age':518920,'after_age':307215,'outside_age':208794,'unknown_age':2911},307215)
    assert not audience.valid_counts({'before_age':518920,'after_age':307215,'outside_age':208794,'unknown_age':2910},307215)

@pytest.mark.parametrize('q,expected',[('기획전 페이지 완성해줘','generate'),('기획전 페이지 완성본 보여줘','show'),('기획전 페이지 완성본 다시 만들어줘','regenerate'),('기획전 보고서 만들어줘',None),('기획전 페이지 제목과 상품 이미지는 유지하고 CTA 버튼 문구만 “컬렉션 보기”로 바꿔줘','edit')])
def test_final_page_route(q,expected):
    assert page.intent(q,reviewing=True)==expected

def test_cta_edit():
    data={'spec':{'hero_title':'기존 제목','hero_body':'기존 본문','cta':'지금 기획전 보기','theme':'warm'},'colors':['Black','Greenish Khaki'],'subtype':'경량패딩'}
    assets={'hero':object(),'cards':[]}; hero=assets['hero']
    def forbidden(*a,**k): pytest.fail('이미지 API 호출 금지')
    d,a=page.revise(data,assets,'제목과 상품 이미지는 유지하고 CTA 버튼 문구만 “컬렉션 보기”로 바꿔줘',generate_image=forbidden)
    assert d['spec']=={'hero_title':'기존 제목','hero_body':'기존 본문','cta':'컬렉션 보기','theme':'warm'}; assert a['hero'] is hero
