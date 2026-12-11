from datetime import date, timedelta
import pytest
from shared_analysis.product.campaign_period import build_period_plan, validate_observed_days, core_sql


def plan(start='2026-12-10', end='2027-01-06', **kw):
    return build_period_plan(start, end, '2018-09-20', '2020-09-22', kw.pop('as_of','2020-09-22'), **kw)


def observed():
    first, last = date(2018,9,20), date(2020,9,22)
    return [first+timedelta(days=i) for i in range((last-first).days+1)]


def test_cross_year():
    p=validate_observed_days(plan(),observed())
    assert core_sql(p)[1]==['2018-12-01','2019-01-31','2019-12-01','2020-01-31']
    assert p['seasons'][0]['before']['start']=='2018-11-01'
    assert p['seasons'][0]['after'] is None
    assert sum(s['core']['days'] for s in p['seasons']) == 124
    assert len(p['excluded'])==2


def test_partial_buffer():
    p=validate_observed_days(plan('2026-10-01','2026-10-31'),observed())
    assert not p['seasons'][0]['before']['complete']
    assert p['seasons'][0]['core']['complete']


def test_cutoff():
    p=validate_observed_days(plan(as_of='2019-12-31'),observed())
    assert len(p['seasons'])==1


def test_gap_blocks():
    with pytest.raises(ValueError):
        validate_observed_days(plan(),[d for d in observed() if d!=date(2018,12,12)])


def test_unvalidated_blocks():
    with pytest.raises(ValueError): core_sql(plan())


def test_leap():
    p=validate_observed_days(plan('2028-02-29','2028-03-02'),observed())
    assert p['seasons'][0]['core']['start']=='2019-02-01'
    assert p['seasons'][1]['core']['start']=='2020-02-01'


def test_invalid():
    with pytest.raises(ValueError): plan('2026-12-10','2026-12-01')
    with pytest.raises(ValueError): plan(as_of='2018-10-01')


def test_no_buffers():
    p=validate_observed_days(plan(buffer_months=0),observed())
    assert p['seasons'][0]['before'] is None and p['seasons'][0]['after'] is None


def test_shared_sql_filter():
    from agent_system.common_tools.local_data.campaign_period import purchase_date_filter
    p=validate_observed_days(plan(),observed())
    sql, params = purchase_date_filter(date(2020,9,22),period_plan=p)
    assert 'EXTRACT' not in sql
    assert sql.count('?')==5
    assert params==['2020-09-22','2018-12-01','2019-01-31','2019-12-01','2020-01-31']
    with pytest.raises(ValueError): purchase_date_filter(date(2020,9,21),period_plan=p)
    assert 'EXTRACT' in purchase_date_filter(date(2020,9,22))[0]


def test_optional_after():
    from shared_analysis.product.campaign_period import period_sql
    p=validate_observed_days(plan(after_months=1),observed())
    assert period_sql(p,scope='after')[1]==['2019-02-01','2019-02-28','2020-02-01','2020-02-29']
    assert period_sql(p,scope='before')[1]==['2018-11-01','2018-11-30','2019-11-01','2019-11-30']

def test_partial_month_excluded():
    p=validate_observed_days(plan('2026-09-22','2026-09-25'),observed())
    assert core_sql(p)[1]==['2019-09-01','2019-09-30']

def test_scope_filter():
    from agent_system.common_tools.local_data.campaign_period import purchase_date_filter
    p=validate_observed_days(plan(),observed())
    assert purchase_date_filter(date(2020,9,22),period_plan=p,scope='before')[1]==['2020-09-22','2018-11-01','2018-11-30','2019-11-01','2019-11-30']
    with pytest.raises(ValueError): purchase_date_filter(date(2020,9,22),period_plan=p,scope='after')
    with pytest.raises(ValueError): purchase_date_filter(date(2020,9,22),scope='before')
