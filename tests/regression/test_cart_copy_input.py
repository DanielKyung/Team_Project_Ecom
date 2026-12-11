from copy import deepcopy
import pytest
from test_cart_segment_copy import case, draft, r41

@pytest.mark.parametrize('opening,closing', [('"','"'), ('“','”'), ('“','“'), ('”','”'), ('‘','’'), ("'","'")])
def test_exact_quotes(case, opening, closing):
    run,campaign=draft(case)
    old=deepcopy(run['segment_copy_r41'])
    title='경량패딩으로 만나는 새로운 컬러'
    result=r41.handle(f'교차판매 제목을 {opening}{title}{closing}로 바꿔줘',run,campaign)
    assert result['rows']['cross_sell']['headline']==title
    assert result['rows']['cross_sell']['body']==old['rows']['cross_sell']['body']
    assert result['rows']['core']==old['rows']['core']
    assert result['rows']['reactivation']==old['rows']['reactivation']
    assert result['token']!=old['token']
    assert result['revision']==old['revision']+1
    assert run['segment_copy_r41']==old

def test_unquoted_and_style(case):
    run,campaign=draft(case)
    old=run['segment_copy_r41']
    new=r41.handle('교차판매 제목을 새로운 컬러의 발견으로 바꿔줘',run,campaign)
    assert new['rows']['cross_sell']['headline']=='새로운 컬러의 발견'
    new=r41.handle('재활성화 본문을 감성적으로 수정해줘',run,campaign)
    assert new['rows']['reactivation']['body']!=old['rows']['reactivation']['body']
    assert new['rows']['reactivation']['headline']==old['rows']['reactivation']['headline']
    assert new['rows']['cross_sell']==old['rows']['cross_sell']

@pytest.mark.parametrize('name,particle',[('경량패딩','으로'),('코트','로'),('니트','로'),('신발','로'),('재킷','으로')])
def test_particle(name,particle):
    assert r41._direction_particle(name)==particle
    assert name+particle in r41._template('cross_sell',name,['Black'])['headline']
    assert name+particle in r41._template('cross_sell',name,['Black'],'간결')['body']

def test_guards_unchanged(case):
    run,campaign=draft(case)
    old=deepcopy(run['segment_copy_r41'])
    with pytest.raises(ValueError): r41.handle('교차판매 제목을 “무료 배송“으로 바꿔줘',run,campaign)
    with pytest.raises(ValueError): r41.handle('교차판매 제목을 무료 배송으로 바꿔줘',run,campaign)
    assert run['segment_copy_r41']==old
