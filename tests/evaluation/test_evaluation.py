"""가상 데이터 및 모의 모델 API를 사용한 검증. 실제 H&M 학습 결과가 아님."""

# 평가 모듈의 기존 import 이름 및 직접 실행 호환성 유지
import sys as _layout_sys
from pathlib import Path as _LayoutPath
_layout_root = _LayoutPath(__file__).resolve().parents[2]
for _layout_path in (_layout_root, _layout_root / "evaluation_metrics"):
    if str(_layout_path) not in _layout_sys.path:
        _layout_sys.path.insert(0, str(_layout_path))

import contextlib
from datetime import date
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
import zipfile
import numpy as np
import pandas as pd
import evaluate_baselines as ev

class Tests(unittest.TestCase):
    def test_rank_metrics(self):
        ids=pd.Index(['a','b','c','d','e'])
        h=pd.DataFrame({'customer_id':['a','b','c'],'last_purchase':['2020-01-01','2020-01-03','2020-01-02'],'purchase_count':[5,1,2]})
        r,f=ev.rankings(ids,h)
        self.assertEqual(r.tolist(),[1,2,0,3,4]); self.assertEqual(f.tolist(),[0,2,1,3,4])
        samples=[np.random.default_rng(s).choice(5,2,replace=False) for s in [2026,2027]]
        scores=pd.DataFrame({'customer_id':['b','a','c','d','e']})
        row=ev.evaluate_case(ids,scores,{'a','b','out'},2,samples,r,f,r,f)
        self.assertEqual(row['model_hits'],2); self.assertEqual(row['recency_hits'],1); self.assertEqual(row['frequency_hits'],1)
        self.assertEqual(row['random_expected_hits'],.8); self.assertEqual(row['lift_vs_random_expected'],2.5)
        self.assertEqual(ev.summarize([row])['comparison_frequency'],{'wins':1,'ties':0,'losses':0})
        self.assertEqual(row,ev.evaluate_case(ids,scores,{'a','b','out'},2,samples,r,f,r,f))
        zero=ev.evaluate_case(ids,scores,set(),5,[np.arange(5)],r,f,r,f)
        self.assertIsNone(zero['model_recall']); self.assertIsNone(zero['lift_vs_frequency'])
        with self.assertRaises(ValueError): ev.evaluate_case(ids,pd.DataFrame({'customer_id':['a','a','c','d','e']}),{'a'},2,samples,r,f,r,f)
    def test_plan(self):
        h=pd.DataFrame({'colour':['White','Black','Greenish Khaki','Unknown'],'purchase_count':[5,5,2,100]})
        supported={('Coat',c) for c in h.colour}
        self.assertEqual([x[0] for x in ev.colour_plan('Coat',h,supported)],['Black','White'])
        self.assertEqual([x[0] for x in ev.colour_plan('Jacket',h,set())],['Black','Greenish Khaki'])
    def test_integration(self):
        calls={'train':0,'score':0}; d=date(2020,1,30)
        colors=['Black','Greenish Khaki']
        class Model:
            as_of=d
            def __init__(self): self.meta={'as_of':str(d),'complete_through':'2020-01-29','train_mondays':['2019-10-14']}
        def train(*args,**kwargs): calls['train']+=1; return Model()
        def save(model,out_dir,run_id):
            p=out_dir/f'as_of={d}'/run_id; p.mkdir(parents=True); (p/'model.joblib').write_bytes(b'fake-test-model'); ev.json_write(p/'metadata.json',model.meta); return p
        def load(path): return Model()
        class Data:
            data_end=date(2020,9,22); con=None
            def __enter__(self): return self
            def __exit__(self,*a): pass
        def query(con,sql,params=None,frame=True):
            if sql==ev.HISTORY_SQL:
                return pd.DataFrame({'customer_id':['a','b'],'colour':colors,'last_purchase':['2020-01-10','2020-01-11'],'purchase_count':[3,1]})
            if sql==ev.LABEL_SQL: return pd.DataFrame({'customer_id':['a','b'],'colour':colors})
            raise AssertionError(sql)
        def features(*a,**kw): return types.SimpleNamespace(frame=pd.DataFrame({'customer_id':['a','b','c','d']}))
        def score(*a): calls['score']+=1; return pd.DataFrame({'customer_id':['a','b','c','d']})
        mod=types.ModuleType('modeling.purchase_model')
        for name,fn in dict(train_model=train,save_model=save,load_model=load,connect_hm=Data,connect_parquet=lambda _:Data(),build_features=features,score_model=score,supported_combos=lambda _:pd.DataFrame([(pt,c) for pt in ev.PRODUCTS for c in colors],columns=['product_type','colour'])).items(): setattr(mod,name,fn)
        original=Path.cwd()
        try:
            with tempfile.TemporaryDirectory() as td, patch.dict(sys.modules,{'modeling.purchase_model':mod,'modeling':types.ModuleType('modeling')}), patch.object(ev,'signature',return_value={'fixture':'synthetic'}), patch.object(ev,'query',side_effect=query), contextlib.redirect_stdout(io.StringIO()):
                root=Path(td); base=root/'evaluation_metrics'; args=['evaluate_baselines.py','--project',td,'--k','2','--repeats','2']
                with patch.object(sys,'argv',args): ev.main()
                out=next((base/'runs').iterdir()); s=json.loads((out/'summary.json').read_text()); self.assertEqual(s['cases'],16); self.assertEqual(s['status'],'complete')
                self.assertEqual(calls,{'train':1,'score':16}); self.assertEqual(len(list(base.glob('*_results.zip'))),1)
                with zipfile.ZipFile(next(base.glob('*_results.zip'))) as z:
                    self.assertTrue(any(n.endswith('/terminal.log') for n in z.namelist())); self.assertFalse(any(n.endswith('model.joblib') for n in z.namelist()))
                with patch.object(sys,'argv',args+['--resume',str(out)]): ev.main()
                self.assertEqual(calls,{'train':1,'score':16})
                with patch.object(sys,'argv',args): ev.main()
                self.assertEqual(calls,{'train':1,'score':32})
                # 캐시 내용 변경 검출
                next((base/'model_cache').rglob('model.joblib')).write_bytes(b'corrupt')
                with patch.object(sys,'argv',args), self.assertRaises(SystemExit): ev.main()
                self.assertEqual(calls['train'],1)
        finally:
            import os
            os.chdir(original)

if __name__=='__main__': unittest.main(verbosity=2)
