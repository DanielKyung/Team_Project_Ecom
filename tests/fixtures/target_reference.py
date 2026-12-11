"""기존 타깃 진단의 독립 참조 공식 (테스트 전용).

원본: backup/archives/R40_target_diagnostics/r40_diagnose.py
2026-12-02 전달 소스의 상수 및 두 함수를 변경 없이 추출.
운영 모델·DB·실행 진단과 분리하며, 원본 백업은 변경하지 않는다.
"""
import itertools
import numpy as np
import pandas as pd

TOP = (.01, .03, .05, .1, .2)


TASTE_TOP = (.1, .2, .3, .5)


NAMES = ('excluded', 'reactivation', 'cross_sell', 'core', 'unknown_taste')


def percentile(x):
    # 동점 고객은 같은 상대 점수 (ID 순서에 의한 차이 방지)
    return pd.Series(x).rank(method='average', pct=True).to_numpy()


def aggregate(p, t, actual, meta):
    rows=[]
    valid=np.isfinite(t)
    positive=t[valid & (t>0)]
    for pp, tt in itertools.product(TOP,TASTE_TOP):
        # 0점은 높은 취향으로 간주하지 않음; 동점 포함으로 실제 규모 기록
        cutoff=float(np.quantile(positive,1-tt)) if len(positive) else None
        high_t=valid & (t>0) & (t>=cutoff) if cutoff is not None else np.zeros(len(t),bool)
        high_p=p>=1-pp
        seg=np.where(valid,2*high_p.astype(int)+high_t.astype(int),4)
        counts=np.bincount(seg,minlength=5)
        p_sum=np.bincount(seg,weights=p,minlength=5)
        t_sum=np.bincount(seg,weights=np.where(valid,t,0),minlength=5)
        hits=np.bincount(seg,weights=actual.astype(float),minlength=5) if actual is not None else None
        for i,name in enumerate(NAMES):
            row=dict(meta, prediction_top=pp,taste_top_positive=tt,taste_cutoff=cutoff,segment=name,n=int(counts[i]),share=float(counts[i]/len(p)),prediction_high_n=int(high_p.sum()),taste_high_n=int(high_t.sum()))
            if counts[i]:
                row['mean_target_percentile']=float(p_sum[i]/counts[i])
                row['mean_taste']=float(t_sum[i]/counts[i]) if i!=4 else None
            if hits is not None:
                row.update(actual_buyers=int(hits[i]),actual_buy_rate=float(hits[i]/counts[i]) if counts[i] else None)
            rows.append(row)
    return rows
