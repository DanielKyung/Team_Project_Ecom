
# 평가 모듈의 기존 import 이름 및 직접 실행 호환성 유지
import sys as _layout_sys
from pathlib import Path as _LayoutPath
_layout_root = _LayoutPath(__file__).resolve().parents[2]
for _layout_path in (_layout_root, _layout_root / "evaluation_metrics"):
    if str(_layout_path) not in _layout_sys.path:
        _layout_sys.path.insert(0, str(_layout_path))

import json
import unittest
from pathlib import Path
from types import SimpleNamespace

import evaluate_agent_performance as p


class TestAgentPerformance(unittest.TestCase):
    def test_transition(self):
        self.assertEqual(p.transition(False,True),'wrong_to_correct')
        self.assertEqual(p.transition(True,False),'correct_to_wrong')
        self.assertEqual(p.transition(None,True),'unjudged')
        self.assertEqual(p.rate([{'x':True},{'x':False},{'x':None}],'x'),{'pass':1,'n':2,'unjudged':1,'rate':.5})

    def test_paired(self):
        c={'id':'C','axis':'후속','request':'2020년','must_include':['니트']}
        r={'rep':1,'standalone_question':'2020년 니트','is_followup':False,'final_question':'2020년','checks':{'conditions':False},'effective_intent':'analysis'}
        ctx=SimpleNamespace(drop_inherited_conditions=lambda *a: ('2020년','되돌림'),keep_previous_chart_type=lambda q,*a:q)
        x=p.paired(c,r,ctx)
        self.assertFalse(x['on']); self.assertTrue(x['off']); self.assertTrue(x['replay_match']); self.assertEqual(x['transition'],'correct_to_wrong')
        self.assertEqual(p.pair_stats([x])['all_condition_checks']['on']['pass'],0)

    def test_intent_and_grounding(self):
        ir=p.intent_rows([{'raw_intent':'decision','effective_intent':'analysis','expected_intent':'analysis','case_pass':True}])
        self.assertEqual(p.intent_audit(ir)['transitions'],{'wrong_to_correct':1})
        g=p.grounding_stats([{'checks':{'value_match':False,'answered':True}}],[{'case_pass':True},{'case_pass':None}])
        self.assertEqual(g['combined']['pass'],1); self.assertEqual(g['combined']['n'],2); self.assertEqual(g['combined']['unjudged'],1)

    def test_dataset(self):
        data=json.loads(p.DATA.read_text()); cases=data['llm']; self.assertEqual(len(cases),30); self.assertEqual(len(set(c['id'] for c in cases)),30)
        self.assertEqual(set(c['intent'] for c in cases),set(p.ec.LABELS)); self.assertEqual(len(data['analysis']),6)
        for c in cases:
            self.assertIn(c['intent'],p.ec.LABELS)
            self.assertTrue(c['request'])
        self.assertEqual(len({x[0] for x in data['analysis']}),6)
        for _,_,mode,sql in data['analysis']:
            self.assertEqual(mode,'scalar'); self.assertTrue(sql.startswith('SELECT COUNT(*) FROM hm.transactions WHERE '))

if __name__=='__main__': unittest.main()
