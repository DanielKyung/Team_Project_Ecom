#!/usr/bin/env python3
"""CART_SIGNAL SQLite 기억 용량 진단 / 복사본 정리 실험. 원본에 쓰지 않음."""
from __future__ import annotations

import argparse
import csv
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import sys
import zipfile
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

MB = 1_000_000
TERMINAL = {"done", "cancelled"}
ANALYSIS_SUFFIX = re.compile(r":analysis:[0-9a-f]{32}$", re.I)
SLACK_USER = re.compile(r"[UW][A-Z0-9]+")
SLACK_CHANNEL = re.compile(r"[CGD][A-Z0-9]+")
SAFE_WORD = re.compile(r"[a-zA-Z0-9_\-]{1,80}")
ROOT = Path(__file__).resolve().parents[1]


def ro_connect(path):
    # WAL을 포함해 읽을 수 있도록 immutable 옵션은 사용하지 않음
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)


def backup_db(source, dest):
    if dest.exists() or source.resolve() == dest.resolve():
        raise RuntimeError("복사본 경로가 이미 있거나 원본과 같습니다.")
    with closing(ro_connect(source)) as src, closing(sqlite3.connect(dest)) as dst:
        src.backup(dst)
        dst.commit()
        dst.execute("PRAGMA journal_mode=DELETE").fetchone()
    os.chmod(dest, 0o600)


def source_stat(path):
    result = {}
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(path) + suffix)
        if p.exists():
            st = p.stat()
            result[suffix or "main"] = {"bytes": st.st_size, "mtime_ns": st.st_mtime_ns}
    return result


def parse_owner(thread_id):
    base = ANALYSIS_SUFFIX.sub("", thread_id)
    p = base.split(":")
    if len(p) == 2 and p[0] == "dm" and SLACK_USER.fullmatch(p[1]):
        return base, "slack:" + p[1]
    if (len(p) in (3, 4) and p[0] == "ch" and SLACK_CHANNEL.fullmatch(p[1])
            and SLACK_USER.fullmatch(p[-1])):
        if len(p) == 3 or re.fullmatch(r"\d+\.\d+", p[2]):
            return base, "slack:" + p[-1]
    if len(p) == 2 and p[0] == "cli" and p[1] and p[1] != "unknown":
        return base, "cli:" + p[1]
    return base, None


def token(secret, prefix, value):
    return prefix + hmac.new(secret, value.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def schema_check(conn):
    required = {
        "checkpoints": {"thread_id", "checkpoint_ns", "checkpoint_id", "parent_checkpoint_id", "type", "checkpoint", "metadata"},
        "writes": {"thread_id", "checkpoint_ns", "checkpoint_id", "task_id", "idx", "channel", "type", "value"},
    }
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    for table, expected in required.items():
        if table not in tables:
            raise RuntimeError(f"필수 테이블 없음: {table}")
        actual = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if not expected <= actual:
            raise RuntimeError(f"지원하지 않는 스키마: {table}")
    # 알려지지 않은 별도 저장소가 있다면 자동 삭제를 하지 않음
    extras = sorted(tables - set(required))
    return extras


def load_active(path):
    if not path.exists():
        return {}, False
    with closing(ro_connect(path)) as conn:
        rows = conn.execute("SELECT base_thread_id, active_thread_id FROM active_sessions").fetchall()
    if any(not isinstance(b, str) or not isinstance(a, str) or parse_owner(a)[0] != b for b, a in rows):
        raise RuntimeError("활성 세션 매핑 형식이 예상과 다릅니다.")
    return dict(rows), True


def size_map(conn):
    # 논리 크기: 직렬화된 체크포인트·메타데이터·writes.value 바이트 합계
    # 파일의 인덱스·빈 페이지·키/페이지 오버헤드는 별도
    cp = {}
    for tid, ns, cid, parent, size in conn.execute("""SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
        COALESCE(length(CAST(checkpoint AS BLOB)),0)+COALESCE(length(CAST(metadata AS BLOB)),0) FROM checkpoints"""):
        cp[(tid, ns, cid)] = {"checkpoint_bytes": int(size), "write_bytes": 0, "write_count": 0, "parent": parent}
    orphan = defaultdict(lambda: {"bytes": 0, "count": 0})
    for tid, ns, cid, size, count in conn.execute("""SELECT thread_id, checkpoint_ns, checkpoint_id,
        SUM(COALESCE(length(CAST(value AS BLOB)),0)), COUNT(*) FROM writes GROUP BY thread_id, checkpoint_ns, checkpoint_id"""):
        key = (tid, ns, cid)
        if key in cp:
            cp[key].update(write_bytes=int(size), write_count=int(count))
        else:
            orphan[tid]["bytes"] += int(size)
            orphan[tid]["count"] += int(count)
    return cp, orphan


def safe_label(value):
    return value if isinstance(value, str) and SAFE_WORD.fullmatch(value) else "unknown"


def get_state_info(conn, decode, cp):
    latest = {}
    for tid, ns, cid in cp:
        k = (tid, ns)
        if k not in latest or cid > latest[k]:
            latest[k] = cid
    info = defaultdict(lambda: {"turns": set(), "root_count": 0, "decode_errors": 0,
                                "first_ts": "", "last_ts": "", "latest_values": None,
                                "latest_valid": False})
    for tid, cid, kind, blob in conn.execute("SELECT thread_id, checkpoint_id, type, checkpoint FROM checkpoints WHERE checkpoint_ns='' ORDER BY thread_id, checkpoint_id"):
        i = info[tid]
        i["root_count"] += 1
        try:
            checkpoint = decode(kind, blob)
            values = checkpoint["channel_values"]
            if not isinstance(values, dict):
                raise ValueError("channel_values")
            # 원문, 메시지 내용, 고객 정보 등은 출력하지 않음
            turn = values.get("turn_id")
            if isinstance(turn, str) and turn:
                i["turns"].add(turn)
            stamp = checkpoint.get("ts")
            if isinstance(stamp, str):
                try:
                    stamp = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
                    if not i["first_ts"] or stamp < i["first_ts"]: i["first_ts"] = stamp
                    if not i["last_ts"] or stamp > i["last_ts"]: i["last_ts"] = stamp
                except ValueError:
                    pass
            if latest.get((tid, "")) == cid:
                # 필요한 상태만 메모리에 남김
                run = values.get("workflow_run") or {}
                i["latest_values"] = {
                    "workflow_run": {"status": run.get("status"), "workflow": run.get("workflow")} if isinstance(run, dict) else None,
                    "pending_approval": bool(values.get("pending_approval")),
                    "has_campaign": bool(values.get("campaign")),
                    "has_pending_channel": any(bool(values.get(x)) for x in ("__interrupt__", "__tasks__", "__error__", "__resume__")),
                }
                i["latest_valid"] = True
        except Exception:
            i["decode_errors"] += 1
    return latest, info


def analyze(conn, decode, active, active_known, secret):
    cp, orphan = size_map(conn)
    latest, infos = get_state_info(conn, decode, cp)
    threads = defaultdict(list)
    for key in cp: threads[key[0]].append(key)
    for tid in orphan: threads.setdefault(tid, [])
    rows = {}
    for tid, keys in threads.items():
        base, owner = parse_owner(tid)
        i = infos[tid]
        values = i["latest_values"] or {}
        run = values.get("workflow_run")
        status = run.get("status") if isinstance(run, dict) else None
        workflow = run.get("workflow") if isinstance(run, dict) else None
        # 세션 선택 DB에서 현재 활성 ID가 확인된 경우에만 비활성이라고 판단
        is_inactive = active_known and base in active and active[base] != tid
        current = not is_inactive
        latest_keys = [k for k in keys if latest[(k[0], k[1])] == k[2]]
        pending_latest = any(cp[k]["write_count"] for k in latest_keys)
        # 최신 상태의 직전 checkpoint/writes도 보존해 부모 의존성 위험을 줄임
        keep_keys = set(latest_keys) | { (k[0], k[1], cp[k]["parent"]) for k in latest_keys if (k[0], k[1], cp[k]["parent"]) in cp }
        # 안전을 우선: 활성/불명/진행중/승인대기/최신 writes 존재/고아 writes 보유 시 보존
        if not owner: protection = "unassigned_or_shared"
        elif current: protection = "active_or_unknown_session"
        elif not i["latest_valid"] or i["decode_errors"]: protection = "state_decode_unknown"
        elif orphan[tid]["count"]: protection = "orphan_writes"
        elif values.get("pending_approval") or values.get("has_pending_channel") or pending_latest: protection = "pending_or_latest_writes"
        elif not isinstance(run, dict) or (status not in TERMINAL and (status is not None or workflow is not None or values.get("has_campaign"))): protection = "ongoing_or_unknown_workflow"
        else: protection = "eligible_inactive"
        total = sum(cp[k]["checkpoint_bytes"] + cp[k]["write_bytes"] for k in keys) + orphan[tid]["bytes"]
        latest_bytes = sum(cp[k]["checkpoint_bytes"] + cp[k]["write_bytes"] for k in latest_keys)
        scenario = safe_label(workflow) if workflow else ("campaign_state" if values.get("has_campaign") else "no_workflow")
        rows[tid] = {
            "thread": token(secret, "T_", tid), "user": token(secret, "U_", owner) if owner else "UNASSIGNED",
            "scenario": scenario if i["latest_valid"] else "unknown", "workflow_status": safe_label(status) if status is not None else "none",
            "session_state": "inactive" if is_inactive else "active_or_unknown",
            "protection": protection, "checkpoint_count": len(keys), "root_checkpoints": i["root_count"],
            "observed_graph_turn_ids": len(i["turns"]), "decode_errors": i["decode_errors"],
            "first_checkpoint_utc": i["first_ts"], "last_checkpoint_utc": i["last_ts"],
            "logical_bytes": total, "latest_per_namespace_bytes": latest_bytes,
            "history_bytes": max(0, total-latest_bytes-orphan[tid]["bytes"]), "orphan_write_bytes": orphan[tid]["bytes"],
            "_owner": owner, "_latest_keys": set(latest_keys), "_keep_keys": keep_keys, "_keys": keys,
            "_full_delete_ok": protection == "eligible_inactive" and status in TERMINAL,
        }
    return rows, cp


def public_row(row):
    result = {k: v for k, v in row.items() if not k.startswith("_")}
    result["logical_mb"] = round(row["logical_bytes"]/MB, 4)
    result["logical_mb_per_observed_turn"] = round(row["logical_bytes"]/MB/row["observed_graph_turn_ids"], 4) if row["observed_graph_turn_ids"] else None
    return result


def nearest_rank(values, p):
    return sorted(values)[max(0, math.ceil(len(values)*p)-1)] if values else None


def recommend_quota(rows, keep_scenarios, margin):
    samples = [r["logical_bytes"] for r in rows.values() if r["_owner"] and r["observed_graph_turn_ids"] > 0 and not r["decode_errors"]]
    p95 = nearest_rank(samples, .95)
    # 완주 업무의 크기가 아닌 관찰된 대화 세션 크기 기반의 실험 후보
    quota = max(5, math.ceil(p95 * keep_scenarios * (1 + margin/100) / (5*MB))*5)*MB if p95 is not None else None
    return quota, {"observed_session_samples": len(samples), "observed_session_p95_bytes": p95,
                   "retained_session_assumption": keep_scenarios, "headroom_percent_assumption": margin,
                   "candidate_quota_bytes": quota, "basis": "observed_session_size_not_verified_full_mail_workflow"}


def user_totals(rows):
    users = defaultdict(lambda: {"user": "", "sessions": 0, "logical_bytes": 0, "checkpoints": 0, "protected_sessions": 0})
    for r in rows.values():
        k = r["user"]
        u = users[k]
        u["user"] = k; u["sessions"] += 1; u["logical_bytes"] += r["logical_bytes"]
        u["checkpoints"] += r["checkpoint_count"]
        u["protected_sessions"] += int(r["protection"] != "eligible_inactive")
    return dict(users)


def plan_cleanup(rows, cp, quota, compact_history, drop_completed):
    remaining = {u: r["logical_bytes"] for u, r in user_totals(rows).items()}
    actions = {}
    def mark(key, why):
        if key in actions: return
        r = rows[key[0]]
        size = cp[key]["checkpoint_bytes"] + cp[key]["write_bytes"]
        remaining[r["user"]] -= size
        actions[key] = (why, size)
    # 체크포인트 ID는 실제 프로젝트와 같은 시간순 정렬 규칙 사용
    eligible = sorted((k for k in cp if rows[k[0]]["protection"] == "eligible_inactive" and k not in rows[k[0]]["_keep_keys"]), key=lambda k: (k[2], k[0], k[1]))
    for k in eligible:
        u = rows[k[0]]["user"]
        if compact_history or remaining[u] > quota:
            mark(k, "history_compaction" if compact_history else "quota_old_history")
    # 완료/취소가 명시된 비활성 세션만 전체 정리 가능. 기본은 비활성.
    if drop_completed:
        for tid, r in sorted(rows.items(), key=lambda pair: (pair[1]["last_checkpoint_utc"] or "9999", pair[0])):
            if r["_full_delete_ok"] and remaining[r["user"]] > quota:
                for k in r["_keys"]: mark(k, "quota_completed_session")
    return actions, remaining


def fingerprints(conn):
    # 실제 직렬화 값과 키를 모두 해시하여 삭제 대상 이외 행이 변경되지 않았음을 검사
    result = {}
    for table, key_len, query in [
        ("checkpoints", 3, "SELECT thread_id,checkpoint_ns,checkpoint_id,parent_checkpoint_id,type,checkpoint,metadata FROM checkpoints"),
        ("writes", 5, "SELECT thread_id,checkpoint_ns,checkpoint_id,task_id,idx,channel,type,value FROM writes"),
    ]:
        rows = {}
        for row in conn.execute(query):
            h = hashlib.sha256()
            for value in row:
                if value is None: data = b'N'
                elif isinstance(value, bytes): data = b'B' + value
                else: data = b'T' + str(value).encode("utf-8")
                h.update(len(data).to_bytes(8,"big")); h.update(data)
            rows[tuple(row[:key_len])] = h.digest()
        result[table] = rows
    return result


def latest_tuple_hashes(saver, rows):
    # 실제 체크포인터로 최신 상태와 pending_writes를 읽어 복사본 정리 전후 비교
    result = {}
    for tid, r in rows.items():
        if r["decode_errors"]:
            continue
        for key in sorted(r["_latest_keys"]):
            t = saver.get_tuple({"configurable":{"thread_id":tid,"checkpoint_ns":key[1]}})
            if t is None or t.checkpoint.get("id") != key[2]:
                raise RuntimeError("최신 체크포인트 조회 불일치")
            # 메타데이터·부모 config·pending writes 포함, 결과물에는 해시도 원문도 출력하지 않음
            digest = hashlib.sha256()
            for obj in (t.checkpoint,t.metadata,t.parent_config,t.pending_writes):
                kind, data = saver.serde.dumps_typed(obj)
                digest.update(str(kind).encode()); digest.update(len(data).to_bytes(8,"big")); digest.update(data)
            result[key] = digest.digest()
    return result


def execute_cleanup(conn, actions):
    conn.execute("PRAGMA secure_delete=ON")
    with conn:
        for key in actions:
            conn.execute("DELETE FROM writes WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=?", key)
            conn.execute("DELETE FROM checkpoints WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=?", key)


def verify(before, after, actions):
    for table in before:
        expected = {k: v for k,v in before[table].items() if k[:3] not in actions}
        if expected != after[table]:
            raise RuntimeError(f"보존 검증 실패: {table}")
    return True


def csv_write(path, rows, empty_fields=()):
    rows = list(rows)
    fields = list(rows[0]) if rows else list(empty_fields)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader(); writer.writerows(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=Path(os.getenv("CART_SIGNAL_MEMORY_DB", str(ROOT/"runtime/conversation_memory.sqlite"))))
    p.add_argument("--sessions-db", type=Path, default=ROOT/"runtime/analysis_sessions.sqlite")
    p.add_argument("--simulate", action="store_true", help="복사본에서만 정리 실행")
    p.add_argument("--quota-mb", type=float, help="사용자별 실험 논리 용량 한도, 1MB=1,000,000 bytes")
    p.add_argument("--keep-scenarios", type=int, default=3, help="자동 후보 산정용 관찰 세션 수 가정")
    p.add_argument("--headroom-percent", type=float, default=25)
    p.add_argument("--compact-history", action="store_true", help="한도 이하라도 안전한 비활성 세션의 이전 체크포인트 정리")
    p.add_argument("--drop-completed-sessions", action="store_true", help="한도 초과 시 완료/취소된 비활성 세션 전체 정리(복사본만)")
    p.add_argument("--reference-thread-suffix", help="이미 알려진 시연 스레드 끝자리와 일치하는 세션을 별도 표시")
    p.add_argument("--keep-copy", action="store_true", help="실험 DB 복사본 보관(민감정보 포함, ZIP에는 제외)")
    a = p.parse_args()
    if a.quota_mb is not None and (not math.isfinite(a.quota_mb) or a.quota_mb <= 0 or a.quota_mb*MB < 1): p.error("--quota-mb는 양의 유한 값이어야 합니다.")
    if a.keep_scenarios < 1 or not math.isfinite(a.headroom_percent) or a.headroom_percent < 0: p.error("세션 수/여유율 설정 오류")
    if (a.compact_history or a.drop_completed_sessions) and not a.simulate: p.error("정리 옵션은 --simulate와 함께 사용하세요.")
    source = a.db.expanduser().resolve(); session_source = a.sessions_db.expanduser().resolve()
    if not source.is_file(): p.error("원본 SQLite 파일이 없습니다. --db 경로 확인")
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
    except ImportError:
        p.error("현재 프로젝트 가상환경의 langgraph-checkpoint-sqlite가 필요합니다.")
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + secrets.token_hex(3)
    output = ROOT/"runtime"/"memory_quota_experiments"/run_id
    output.mkdir(parents=True, mode=0o700)
    db = output/"memory_experiment.sqlite"; session_copy = output/"sessions_experiment.sqlite"
    secret = secrets.token_bytes(32)
    original_stat = source_stat(source); original_sessions_stat = source_stat(session_source)
    print("[BACKUP] 원본은 읽기 전용, 실험 파일로 복사")
    backup_db(source, db)
    if session_source.exists(): backup_db(session_source, session_copy)
    active, active_known = load_active(session_copy)
    with closing(sqlite3.connect(db)) as conn:
        extras = schema_check(conn)
        if a.simulate and extras: raise RuntimeError("알 수 없는 추가 테이블이 있어 삭제 실험 중단: " + ",".join(extras))
        saver = SqliteSaver(conn)
        def decode(kind, blob): return saver.serde.loads_typed((kind, blob))
        before, cp = analyze(conn, decode, active, active_known, secret)
        if not cp: raise RuntimeError("체크포인트 없음")
        if a.simulate and not active_known: raise RuntimeError("활성 세션 DB 없음: 삭제 실험 중단. --sessions-db 확인")
        candidate, basis = recommend_quota(before, a.keep_scenarios, a.headroom_percent)
        quota = int(a.quota_mb*MB) if a.quota_mb is not None else candidate
        if a.simulate and quota is None: raise RuntimeError("한도 산정 불가. 실제 상태 해석 및 --quota-mb 확인")
        print(f"[AUDIT] 스레드 {len(before)}개 / 체크포인트 {len(cp)}개 / 배정 사용자 {len(set(r['user'] for r in before.values())-{'UNASSIGNED'})}명")
        print(f"[QUOTA] 실험용 사용자별 논리 한도: {quota/MB:.2f} MB" if quota is not None else "[QUOTA] 산정 불가")
        references = []
        if a.reference_thread_suffix:
            references = [public_row(r) for tid,r in before.items() if tid.endswith(a.reference_thread_suffix)]
        before_users = user_totals(before)
        actions = {}; remaining = {u:r['logical_bytes'] for u,r in before_users.items()}
        if a.simulate:
            latest_before = latest_tuple_hashes(saver, before)
            # SqliteSaver.setup()이 WAL을 활성화할 수 있으므로 실험 복사본만 정리
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
            conn.execute("PRAGMA journal_mode=DELETE").fetchone()
        db_before = db.stat().st_size
        if a.simulate:
            actions, remaining = plan_cleanup(before, cp, quota, a.compact_history, a.drop_completed_sessions)
            fingerprint_before = fingerprints(conn)
            execute_cleanup(conn, actions)
            db_after_delete = db.stat().st_size
            print(f"[DELETE] 복사본 체크포인트 {len(actions)}개 정리")
            conn.execute("VACUUM")
            db_after_vacuum = db.stat().st_size
            print(f"[VACUUM] {db_before/MB:.2f} → {db_after_vacuum/MB:.2f} MB")
            fingerprint_after = fingerprints(conn)
            verify(fingerprint_before, fingerprint_after, actions)
            for tid,r in before.items():
                if r["protection"] != "eligible_inactive" and any(k in actions for k in r["_keys"]): raise RuntimeError("보호 세션 삭제 발견")
            integrity = conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            if not integrity: raise RuntimeError("SQLite integrity_check 실패")
            after, _ = analyze(conn, decode, active, active_known, secret)
            if any(user_totals(after).get(u, {}).get("logical_bytes",0) != v for u,v in remaining.items()): raise RuntimeError("정리 후 사용자 합계 불일치")
            latest_after = latest_tuple_hashes(saver, after)
            expected_latest = {k:v for k,v in latest_before.items() if k not in actions}
            if expected_latest != latest_after:
                raise RuntimeError("최신 상태/관련 pending writes 정리 전후 불일치")
            checked = sum(k[1] == "" for k in latest_after)
            print(f"[VERIFY] 보존 행 해시 일치 / 무결성 통과 / 최신 루트 상태 조회 {checked}개")
        else:
            after = before; db_after_delete = db_after_vacuum = db_before
            integrity = conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            checked = None
        after_users = user_totals(after)
    # DB 파일 자체의 크기는 사용자별 payload 합계와 별개
    users = []
    for u,b in sorted(before_users.items(), key=lambda x: -x[1]["logical_bytes"]):
        aft = after_users.get(u, {"logical_bytes":0,"sessions":0,"checkpoints":0})
        users.append({"user":u,"sessions_before":b["sessions"],"sessions_after":aft["sessions"],
                      "protected_sessions_before":b["protected_sessions"],"checkpoints_before":b["checkpoints"],"checkpoints_after":aft["checkpoints"],
                      "logical_bytes_before":b["logical_bytes"],"logical_bytes_after":aft["logical_bytes"],
                      "logical_bytes_reclaimed":b["logical_bytes"]-aft["logical_bytes"],
                      "logical_mb_before":round(b["logical_bytes"]/MB,4),"logical_mb_after":round(aft["logical_bytes"]/MB,4),
                      "quota_bytes":quota if u!="UNASSIGNED" else None,
                      "over_quota_before":b["logical_bytes"]>quota if quota is not None and u!="UNASSIGNED" else None,
                      "over_quota_after":aft["logical_bytes"]>quota if quota is not None and u!="UNASSIGNED" else None})
    source_after = source_stat(source); sessions_after = source_stat(session_source)
    source_unchanged = {k:v for k,v in original_stat.items() if k!="-shm"} == {k:v for k,v in source_after.items() if k!="-shm"}
    session_unchanged = {k:v for k,v in original_sessions_stat.items() if k!="-shm"} == {k:v for k,v in sessions_after.items() if k!="-shm"}
    summary = {"status":"complete" if integrity and source_unchanged and session_unchanged else "check_required", "mode":"copy_simulation" if a.simulate else "audit_only",
               "source_main_bytes":original_stat.get("main",{}).get("bytes"),"source_wal_bytes":original_stat.get("-wal",{}).get("bytes",0),
               "source_main_wal_size_mtime_unchanged":source_unchanged,"session_main_wal_size_mtime_unchanged":session_unchanged,
               "active_mapping_available":active_known,"quota_bytes":quota,"quota_source":"explicit" if a.quota_mb is not None else "exploratory_observed_sessions_p95",
               "quota_basis":basis,"known_users":len(set(before_users)-{"UNASSIGNED"}),"threads_before":len(before),"threads_after":len(after),
               "checkpoints_before":len(cp),"checkpoints_deleted":len(actions),"checkpoints_after":sum(r["checkpoint_count"] for r in after.values()),
               "logical_bytes_before":sum(r["logical_bytes"] for r in before.values()),"logical_bytes_after":sum(r["logical_bytes"] for r in after.values()),
               "copy_file_bytes_before":db_before,"copy_file_bytes_after_delete":db_after_delete,"copy_file_bytes_after_vacuum":db_after_vacuum,
               "copy_file_bytes_reclaimed":db_before-db_after_vacuum,"integrity_check_ok":integrity,"retained_rows_hash_verified":True if a.simulate else None,
               "latest_root_read_verified_count":checked,"protected_threads_all_rows_preserved":True if a.simulate else None,
               "over_quota_users_before":sum(u["over_quota_before"] is True for u in users),"over_quota_users_after":sum(u["over_quota_after"] is True for u in users),
               "reference_matches":references,"compact_history":a.compact_history,"drop_completed_sessions":a.drop_completed_sessions,
               "limitations":["논리 용량은 checkpoint+metadata+writes.value 직렬화 페이로드 합계이며 디스크 할당량 아님", "turn_id는 관찰된 그래프 실행 ID로 전체 Slack 입력 횟수와 다를 수 있음", "메일/PDF/외부 파일은 범위 밖", "기존 기록의 완주 업무 여부 미확정", "복사본 실험이며 운영 자동 정리·실제 승인 재개 미검증", "비활성 세션의 최신 체크포인트와 직전 부모를 보존하며 과거 재생 기능은 보장하지 않음", "원본 확인은 읽기 전용 연결 및 파일 크기/mtime 비교이며 원본 전체 해시 비교 아님", "활성 세션과 불명확 상태는 보존하므로 한도 초과가 남을 수 있음"]}
    csv_write(output/"users.csv", users)
    csv_write(output/"threads_before.csv", [public_row(r) for r in before.values()])
    csv_write(output/"threads_after.csv", [public_row(r) for r in after.values()])
    csv_write(output/"deletions.csv", [{"user":before[k[0]]["user"],"thread":before[k[0]]["thread"],"reason":why,"logical_bytes":size} for k,(why,size) in actions.items()], ("user","thread","reason","logical_bytes"))
    (output/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
    # 결과 ZIP에는 ID 원문, 메시지, DB 복사본을 절대로 넣지 않음
    result_zip = output.parent / f"memory_quota_{run_id}_results.zip"
    with zipfile.ZipFile(result_zip,"w",zipfile.ZIP_DEFLATED) as z:
        for name in ("summary.json","users.csv","threads_before.csv","threads_after.csv","deletions.csv"):
            z.write(output/name,name)
    if not a.keep_copy:
        for base in (db,session_copy):
            for suffix in ("", "-wal", "-shm", "-journal"):
                Path(str(base)+suffix).unlink(missing_ok=True)
    print("[SCENARIOS] 저장량 상위 10개 대화 (전체 보관 이력 기준)")
    for r in sorted(before.values(),key=lambda r:-r["logical_bytes"])[:10]:
        print(f"  {r['thread']} {r['scenario']}/{r['workflow_status']} | graph_turn_ids={r['observed_graph_turn_ids']} | checkpoints={r['checkpoint_count']} | {r['logical_bytes']/MB:.2f} MB | {r['protection']}")
    if a.reference_thread_suffix:
        print(f"[REFERENCE] 지정한 시연 세션 일치 {len(references)}개 (세션 전체 보관 이력, 28회 입력만 분리한 측정 아님)")
        for r in references:
            print(f"  {r['thread']} | graph_turn_ids={r['observed_graph_turn_ids']} | checkpoints={r['checkpoint_count']} | {r['logical_mb']:.2f} MB")
    print("[USER TOTALS] 논리 용량 (MB)")
    for u in users:
        print(f"  {u['user']}  {u['logical_bytes_before']/MB:.2f} → {u['logical_bytes_after']/MB:.2f}  세션 {u['sessions_before']} → {u['sessions_after']}  한도초과={u['over_quota_after']}")
    print(f"[COMPLETE] {summary['status']} | {result_zip}")
    if summary['status'] != 'complete': return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
