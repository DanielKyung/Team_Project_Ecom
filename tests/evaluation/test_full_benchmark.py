
# 평가 모듈의 기존 import 이름 및 직접 실행 호환성 유지
import sys as _layout_sys
from pathlib import Path as _LayoutPath
_layout_root = _LayoutPath(__file__).resolve().parents[2]
for _layout_path in (_layout_root, _layout_root / "evaluation_metrics"):
    if str(_layout_path) not in _layout_sys.path:
        _layout_sys.path.insert(0, str(_layout_path))

import unittest
import numpy as np
import pandas as pd
import evaluate_baselines as base
import evaluate_full_benchmark as full
class Tests(unittest.TestCase):
    def test_topk(self):
        rng=np.random.default_rng(2026)
        for n in [1,10,1000]:
            for k in [1,5,n,n+1]:
                v=rng.integers(-4,5,n).astype(float)
                np.testing.assert_array_equal(full.topk(v,k),np.lexsort((np.arange(n),-v))[:k])
    def test_sparse_rank(self):
        ids=pd.Index(['a','b','c','d','e'])
        for ix in [[],[1],[0,2,4],list(range(5))]:
            h=pd.DataFrame({'customer_id':ids[ix],'last_purchase':['2020-01-01']*len(ix),'purchase_count':[1]*len(ix)})
            for k in [1,3,5]:
                for actual,expected in zip(full.sparse_rank(ids,h,k),base.rankings(ids,h)):
                    np.testing.assert_array_equal(actual,expected[:k])
    def test_summary(self):
        rows=[]
        for p,h in [(0,0),(2,1)]:
            r=dict(k_effective=2,actual_buyers=p,random_expected_hits=p/2,model_hits=h)
            for m in base.METHODS[1:]: r[m+'_hits']=h
            rows.append(r)
        s=full.summarize(rows)
        self.assertEqual(s['lift_vs_random_expected'],1)
        self.assertEqual(s['distribution_frequency']['zero_denominator'],1)
        self.assertEqual(s['comparison_frequency']['ties'],2)
if __name__=='__main__': unittest.main()
