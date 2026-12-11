"""합성 DB로 삭제 안전성과 저장량을 검사. 실제 서비스 측정이 아님."""

# 평가 모듈의 기존 import 이름 및 직접 실행 호환성 유지
import sys as _layout_sys
from pathlib import Path as _LayoutPath
_layout_root = _LayoutPath(__file__).resolve().parents[2]
for _layout_path in (_layout_root, _layout_root / "evaluation_metrics"):
    if str(_layout_path) not in _layout_sys.path:
        _layout_sys.path.insert(0, str(_layout_path))

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import diagnose_memory_quota as m


def make_db(path):
    c=sqlite3.connect(path)
    c.executescript('''CREATE TABLE checkpoints(thread_id TEXT,checkpoint_ns TEXT,checkpoint_id TEXT,parent_checkpoint_id TEXT,type TEXT,checkpoint BLOB,metadata BLOB,PRIMARY KEY(thread_id,checkpoint_ns,checkpoint_id));
    CREATE TABLE writes(thread_id TEXT,checkpoint_ns TEXT,checkpoint_id TEXT,task_id TEXT,idx INTEGER,channel TEXT,type TEXT,value BLOB,PRIMARY KEY(thread_id,checkpoint_ns,checkpoint_id,task_id,idx));''')
    return c


def add_thread(c, tid, status=None, pending=False, count=5, extra_write=False):
    for i in range(count):
        cid=f'{i:03}'
        data={'id':cid,'ts':f'2026-11-{i+1:02}T00:00:00+00:00','channel_values':{'turn_id':f'turn-{i//2}', 'workflow_run':{'workflow':'trend_planning','status':status} if status else {},'pending_approval':{'a':1} if pending else {},'payload':'x'*12000}}
        c.execute('INSERT INTO checkpoints VALUES(?,?,?,?,?,?,?)',(tid,'',cid,f'{i-1:03}' if i else None,'json',json.dumps(data).encode(),b'{}'))
        if i<count-1 or extra_write:
            c.execute('INSERT INTO writes VALUES(?,?,?,?,?,?,?,?)',(tid,'',cid,'task',0,'sample','bytes',b'y'*1000))
    c.commit()


class QuotaTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.path=Path(self.tmp.name)/'copy.sqlite'; self.c=make_db(self.path)
        self.base='ch:C123:U123'; self.old=self.base+':analysis:'+'a'*32; self.current=self.base+':analysis:'+'b'*32
        self.pending=self.base+':analysis:'+'c'*32; self.done=self.base+':analysis:'+'d'*32; self.latestwrites=self.base+':analysis:'+'e'*32
        self.shared='ch:C123'; self.dm='dm:U123'; self.other='dm:U456'
        for tid in (self.old,self.current,self.shared,self.dm,self.other): add_thread(self.c,tid)
        add_thread(self.c,self.pending,'waiting_approval',True)
        add_thread(self.c,self.done,'done')
        add_thread(self.c,self.latestwrites,extra_write=True)
        self.active={self.base:self.current}
        self.decode=lambda k,b: json.loads(b)
    def tearDown(self):
        self.c.close();self.tmp.cleanup()
    def get(self): return m.analyze(self.c,self.decode,self.active,True,b'test')
    def test_same_owner_across_dm_and_channel(self):
        r,_=self.get(); self.assertEqual(r[self.dm]['user'],r[self.old]['user']); self.assertNotEqual(r[self.other]['user'],r[self.dm]['user']); self.assertEqual(r[self.shared]['user'],'UNASSIGNED')
    def test_owner_shared_and_cli(self):
        self.assertIsNone(m.parse_owner('ch:C123:123.45')[1]);self.assertEqual(m.parse_owner('ch:C123:123.45:U123')[1],'slack:U123');self.assertEqual(m.parse_owner('cli:sample')[1],'cli:sample')
    def test_protection(self):
        r,_=self.get();self.assertEqual(r[self.old]['protection'],'eligible_inactive');self.assertNotEqual(r[self.pending]['protection'],'eligible_inactive');self.assertNotEqual(r[self.current]['protection'],'eligible_inactive');self.assertNotEqual(r[self.latestwrites]['protection'],'eligible_inactive')
    def test_compaction_and_vacuum(self):
        r,cp=self.get(); initial=self.path.stat().st_size; fingerprints=m.fingerprints(self.c)
        actions,remaining=m.plan_cleanup(r,cp,1,True,False)
        self.assertEqual(len(actions),6); self.assertTrue(all(k[0] in {self.old,self.done} for k in actions)); self.assertTrue(all(k[2] in {'000','001','002'} for k in actions))
        m.execute_cleanup(self.c,actions); self.c.execute('VACUUM')
        self.assertTrue(m.verify(fingerprints,m.fingerprints(self.c),actions)); self.assertLess(self.path.stat().st_size,initial)
        after,_=self.get();self.assertEqual(remaining,{k:v['logical_bytes'] for k,v in m.user_totals(after).items()});self.assertEqual(self.c.execute('PRAGMA integrity_check').fetchone(),('ok',))
    def test_only_terminal_full_deletion(self):
        r,cp=self.get();actions,_=m.plan_cleanup(r,cp,1,True,True)
        self.assertEqual(sum(k[0]==self.done for k in actions),5);self.assertEqual(sum(k[0]==self.old for k in actions),3);self.assertFalse(any(k[0]==self.pending for k in actions))
    def test_missing_active_mapping_protects_everything(self):
        r,cp=m.analyze(self.c,self.decode,{},False,b'test');actions,_=m.plan_cleanup(r,cp,1,True,True);self.assertEqual(actions,{})
    def test_backup_source_unchanged(self):
        before=self.path.read_bytes();dst=Path(self.tmp.name)/'backup.sqlite';m.backup_db(self.path,dst)
        with sqlite3.connect(dst) as c:c.execute('DELETE FROM checkpoints')
        self.assertEqual(self.path.read_bytes(),before)
    def test_candidate_is_explicit_assumption(self):
        r,_=self.get();quota,basis=m.recommend_quota(r,3,25);self.assertGreater(quota,0);self.assertEqual(basis['observed_session_samples'],7);self.assertEqual(basis['basis'],'observed_session_size_not_verified_full_mail_workflow')
    def test_orphan_writes_protected(self):
        self.c.execute('INSERT INTO writes VALUES(?,?,?,?,?,?,?,?)',(self.old,'','999','task',0,'sample','bytes',b'orphan'));self.c.commit()
        r,_=self.get();self.assertEqual(r[self.old]['protection'],'orphan_writes')

if __name__=='__main__':unittest.main(verbosity=2)
