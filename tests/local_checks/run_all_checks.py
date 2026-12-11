"""전체 점검 한 번에 실행 — pytest 테스트 + 직접 실행 점검 스크립트를 돌리고 결과를 표로 요약합니다.

실행 (프로젝트 루트 = SeSAC_Ecom_local 폴더에서)
    python tests/local_checks/run_all_checks.py            # 전체
    python tests/local_checks/run_all_checks.py -v         # 실패한 항목의 출력 끝부분도 표시

점검 범위
- tests/local_checks/ : 별도 로컬 검증
- tests/unit, regression, integration : 기본 회귀 검사

- OpenAI·Slack API를 호출하지 않습니다 (LLM 대신 고정 응답).
- H&M·Amazon DB는 읽기만 합니다. 대화 기억은 임시 파일을 써서 runtime/의 실제 기억을 건드리지 않습니다.
- 분석 흐름(e2e) 점검이 만든 그래프·CSV는 visualization_output/ · delivery_output/에 남습니다.
- 상품 이미지·보고서(PDF·Word) 테스트: tests/local_checks/test_images/ (+ test_kyung_market/test_agents/test_hm_images.py)
    · 가짜 DB·가짜 이미지로 항상 실행
    · test_real_hm_images.py는 실제 DB(hm.article_image_paths)와 h-and-m-parquet/images가 있을 때만 실행,
      없으면 '건너뜀'에 이유 표시. 확인용 보고서는 tests/local_checks/test_images/output/에 남습니다.
    · 이미지 전체(약 10만 장)가 열리는지까지 보려면: CART_SIGNAL_TEST_ALL_IMAGES=1 python tests/local_checks/run_all_checks.py
- 배치 데이터(database/musinsa·naver·youtube CSV) → 공통 분석 → Agent → 보고서(Word·PDF): tests/local_checks/test_batch_data/
    · 파일이 없는 출처의 테스트는 '건너뜀'에 이유 표시
- 필요한 파일이 아직 없는 테스트는 '제외'로 표시하고 실행하지 않습니다 (아래 REQUIRES).
  그 파일이 생기면 자동으로 다시 포함됩니다.
- 임시로 빼 둔 테스트는 TEMP_EXCLUDE에 있습니다. 그 줄을 주석 처리하면 다시 실행합니다.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent      # local_tests (이 파일이 있는 폴더)
ROOT = HERE.parents[1]                          # 프로젝트 루트
LOCAL = HERE.relative_to(ROOT).as_posix()                           # "local_tests" (폴더 이름이 바뀌어도 동작)
# pytest로 실행할 폴더 (pytest.ini의 testpaths=tests 대신 직접 지정)
PYTEST_DIRS = [LOCAL, "tests/unit", "tests/regression", "tests/integration"]
TIMEOUT_SEC = 900

# 테스트 경로 → 실행에 꼭 필요한 파일 (없으면 그 테스트는 제외)
REQUIRES = {
    f"{LOCAL}/test_modeling": ["run_modeling.py"],
}

# 임시로 실행하지 않는 테스트 (다시 실행하려면 그 줄을 # 으로 주석 처리)
TEMP_EXCLUDE = {
    f"{LOCAL}/test_backend": "백엔드 API 키 인증 추가 후 테스트 갱신 전 (백엔드 담당)",
    "tests/integration/database": "PostgreSQL 연결 정보(.env)가 있는 환경에서만 의미 있음",
}

# 직접 실행하는 점검 스크립트 (이름, 파일, 설명)
SCRIPTS = [
    ("멀티턴", f"{LOCAL}/multiturn_stub_test.py", "후속 질문 재작성·기억 유지·재시작 후 이어짐·대화 분리"),
    ("라우팅", f"{LOCAL}/orchestrator_stub_test.py", "Agent 선택·후속 질문·실패 대비·Agent 등록"),
    ("Orchestrator 흐름", f"{LOCAL}/orchestrator_flow_test.py", "확정값·승인(interrupt)·조건부 진행"),
    ("데이터 출처", f"{LOCAL}/data_source_registry_test.py", "H&M·Amazon·추가 출처 연결"),
    ("분석 흐름(e2e)", f"{LOCAL}/e2e_stub_test.py", "H&M·Amazon 조회·전처리·그래프·Slack 전달"),
]


def pad(text: str, width: int) -> str:
    """한글(두 칸 문자)을 고려해 표 칸을 맞춥니다."""
    text = str(text)
    used = sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)
    return text + " " * max(1, width - used)


def excluded_paths() -> dict[str, list[str]]:
    """필요한 파일이 없는 테스트 경로 → 없는 파일 목록"""
    out = {}
    for test_path, files in REQUIRES.items():
        missing = [f for f in files if not (ROOT / f).exists()]
        if missing and (ROOT / test_path).exists():
            out[test_path] = missing
    return out


def run(cmd: list[str]) -> tuple[int, str, float]:
    start = time.time()
    try:
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=TIMEOUT_SEC,
                              encoding="utf-8", errors="replace")
        return proc.returncode, (proc.stdout or "") + (proc.stderr or ""), time.time() - start
    except subprocess.TimeoutExpired as exc:
        return -1, f"시간 초과 ({TIMEOUT_SEC}초)\n{exc.stdout or ''}", time.time() - start


def run_pytest(excluded: dict) -> dict:
    cmd = [sys.executable, "-m", "pytest", "-q", "-rfEs", "-p", "no:cacheprovider",
           *[d for d in PYTEST_DIRS if (ROOT / d).exists()]]
    for path in list(excluded) + list(TEMP_EXCLUDE):
        cmd += ["--ignore", path]
    code, output, sec = run(cmd)
    counts = {key: 0 for key in ("passed", "failed", "skipped", "error")}
    summary = next((line for line in reversed(output.splitlines()) if re.search(r"\d+ (passed|failed|error)", line)), "")
    for number, word in re.findall(r"(\d+) (passed|failed|skipped|errors?)", summary):
        counts["error" if word.startswith("error") else word] += int(number)
    failed = re.findall(r"^(?:FAILED|ERROR) (\S+)", output, flags=re.M)
    skipped = re.findall(r"^SKIPPED \[\d+\] ([^:]+:\d+): (.*)$", output, flags=re.M)
    ok = code in (0, 5)   # 5 = 실행할 테스트 없음
    detail = f"통과 {counts['passed']} / 실패 {counts['failed'] + counts['error']} / 건너뜀 {counts['skipped']}"
    return {"name": "pytest (test_*.py)", "ok": ok, "detail": detail, "sec": sec, "output": output,
            "failed": failed, "skipped": skipped}


def run_script(name: str, path: str, desc: str) -> dict:
    if not (ROOT / path).exists():
        return {"name": name, "ok": None, "detail": f"파일 없음: {path}", "sec": 0, "output": "", "desc": desc}
    code, output, sec = run([sys.executable, path])
    match = re.search(r"==== (\d+)/(\d+) 통과 ====", output)
    if match:
        detail = f"{match.group(1)}/{match.group(2)} 통과"
    elif "e2e" in path:
        cases = len(re.findall(r'^\{"case"', output, flags=re.M))
        detail = f"사례 {cases}개 실행" + ("" if code == 0 else " (오류 종료)")
    else:
        detail = "완료" if code == 0 else "오류 종료"
    fails = re.findall(r"^FAIL \| (.+?)(?: \| .*)?$", output, flags=re.M)
    return {"name": name, "ok": code == 0, "detail": detail, "sec": sec, "output": output, "failed": fails, "desc": desc}


def main() -> int:
    parser = argparse.ArgumentParser(description="CART SIGNAL 전체 점검")
    parser.add_argument("-v", "--verbose", action="store_true", help="실패 항목의 출력 끝부분 표시")
    args = parser.parse_args()

    print(f"[전체 점검] 프로젝트: {ROOT}")
    print(f"[전체 점검] Python {sys.version.split()[0]}\n")
    excluded = excluded_paths()
    results = []

    print("실행 중: pytest ...", flush=True)
    results.append(run_pytest(excluded))
    for name, path, desc in SCRIPTS:
        print(f"실행 중: {name} ({path}) ...", flush=True)
        results.append(run_script(name, path, desc))

    print("\n" + "=" * 78)
    print(pad("항목", 22) + pad("결과", 8) + pad("내용", 38) + "시간")
    print("-" * 78)
    for r in results:
        mark = "통과" if r["ok"] else ("없음" if r["ok"] is None else "실패")
        print(pad(r["name"], 22) + pad(mark, 8) + pad(r["detail"], 38) + f"{r['sec']:.1f}s")
    print("=" * 78)

    for path, missing in excluded.items():
        print(f"제외: {path}  (필요한 파일 없음: {', '.join(missing)})")
    for path, reason in TEMP_EXCLUDE.items():
        print(f"제외(임시): {path}  ({reason})")
    for location, reason in results[0].get("skipped", []):
        print(f"건너뜀: {location}  ({reason.strip()})")
    for r in results:
        for item in r.get("failed") or []:
            print(f"실패: [{r['name']}] {item}")
        if args.verbose and r["ok"] is False:
            print(f"\n----- {r['name']} 출력 끝부분 -----")
            print("\n".join(r["output"].splitlines()[-40:]))

    failed = [r for r in results if r["ok"] is False]
    print("\n결과:", "모두 통과" if not failed else f"실패 {len(failed)}개 항목 (자세히: -v)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
