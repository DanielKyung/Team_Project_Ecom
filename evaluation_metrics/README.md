# CART_SIGNAL 성능 평가 (통합본, RAG 제외)

이 폴더는 최종보고서 6장(6-1·6-3)에 넣을 수치를 만드는 평가 패키지다. v1~v3를 하나로 합쳤고, 너무 쉬운 문항은 뺐다.
- 빠진 문항: 인사, 키워드만 보면 정답이 보이는 결정·워크플로 문항.
- 이전 코드·문항: `_legacy/`에 보관했다.
- 이전 결과: `results/`에 그대로 남겼다.
- 운영 코드·DB·.env·대화 상태: 바꾸지 않는다.

## 구성
| 파일 | 역할 |
|---|---|
| `cart_eval.py` | 단일 실행 명령 (`llm` / `slack` / `regression` / `report`) |
| `eval_core.py` | 채점·통계·집계 로직 (API 없이 테스트 가능) |
| `cases/llm_cases.json` | LLM 대화 경로 평가 59문항 (독립 경계 질문 34개 + 맥락 질문 25개) |
| `cases/slack_main.csv` | Slack 메인 시나리오 34턴 (한 행 = 질문 1개 또는 버튼 1번) |
| `cases/slack_additional.csv` | Slack 추가 시험 17개 (연령 변경, 지칭, 주제 전환, 정보 부족, 근거 구분, PDF 보존, 발송 안전) |
| `eval_areas.py` | 기능 영역별 평가 (분석 실행·도구·고객 선정·문구 수정·PDF·메일·페이지) |
| `../tests/evaluation/test_core.py`, `../tests/evaluation/test_areas.py`, `../tests/evaluation/test_service_rules.py` | 도구 자체 검증 / 서비스 규칙 함수 검증 |
| `baseline_history.json` | 11/25 실측 기록 (회귀 536, 단일 관찰 시간) |

## 평가 3종과 보고서 반영 위치
| 평가 | 무엇을 재는가 | 보고서 |
|---|---|---|
| **Slack 실제 시나리오** (사람 판정) | 대화 조건 유지율, 수정 요청 반영률, 답변 근거 일치율, PDF 생성 성공률, PDF 내용 일치율, 전체 시나리오 완료율, 응답·PDF 생성 시간 | 6-1 본표, 6-3 질문별 표 |
| **LLM 대화 경로** (자동 채점) | orchestrator가 실제로 따르는 경로를 재현해 채점: 의도 판단 → 보정 → 조건 되돌림 규칙 → 그래프 형태 규칙 → 에이전트 라우팅 | 6-1 보조 지표, 6-3 멀티턴 검증·실패 분석 |
| **회귀 테스트** | 기존 비DB 테스트 통과 | 6-1 보조 지표 (LLM 정확도 아님) |

6-2 구매 예측 모델 Lift(5.20배 / 10.59배)는 기존 결과를 그대로 옮긴다(재학습 없음).

## 0. 준비
- 프로젝트 루트(SeSAC_Ecom_local)에서 CART_SIGNAL 가상환경으로 실행한다.
- `.env`에 LangSmith 추적이 켜져 있으면 LLM 평가 내용이 LangSmith로 전송된다. 실행 전에 확인한다.
- Slack 평가 전에 `runtime/conversation_memory.sqlite`를 백업한다.
- 외부 데이터 수집은 평가 기간 동안 멈추거나 스냅샷을 사용한다.
```
python -m pytest -q -p no:cacheprovider tests/evaluation/
```

## 1. LLM 대화 경로 평가 (유료 API)
```
python evaluation_metrics/cart_eval.py llm                          # 검토 모드: 문항 수·예상 호출 수만 표시
python evaluation_metrics/cart_eval.py llm --allow-api --repeat 3   # 59문항 × 3회 (analysis 문항은 라우팅 호출 포함, 약 270회)
```
문항별 필수 체크를 **모두** 통과해야 `case_pass`다.

| 체크 | 기준 |
|---|---|
| 의도(실제 경로) | LLM 판단에 orchestrator 보정을 적용한 실제 경로. decision인데 updates가 없으면 chitchat/analysis로, chitchat인데 답변이 없으면 analysis로 바뀐다 |
| 확정값(updates) | 키별 값 포함 여부(동의어 허용). 가리키는 말은 실제 대상 값이 들어갔는지 본다 |
| 워크플로 이름 | trend_planning 등 |
| 최종 질문 조건 유지 | 최종 분석 질문(LLM 재작성 → `drop_inherited_conditions` → `keep_previous_chart_type`)에 필수 조건이 포함되고 상속 금지 조건이 없는지. 동의어 허용(예: 매장·오프라인) |
| 담당 에이전트 | `route_request` 결과가 기대 에이전트 중 하나인지 |
| 맥락 답변 | 직전 결과·확정값을 묻는 잡담에 정답 단어가 포함됐는지 |

실패하면 **실패 단계**를 자동으로 분류한다.
- 의도 판단 / 확정값 추출 / 워크플로 선택
- LLM 질문 재작성 (LLM이 쓴 질문에 이미 조건이 빠짐)
- 조건 되돌림 규칙 (LLM은 맞게 썼으나 `drop_inherited_conditions`가 원문으로 되돌림)
- 그래프 형태 규칙 / 에이전트 라우팅 / 답변 내용 / 실행 오류

이 분류가 보고서 8-1 개선 과제의 근거가 된다.

**결과**: `results/llm_<시각>/`
- metrics.json: 체크별·평가 축별 통과율과 95% 신뢰구간, 실패 단계, 반복 일관성, 혼동행렬, 처리 시간
- results.json, observations.csv
- evidence/<문항>_r<반복>.json

## 2. Slack 실제 시나리오 (사람 판정)
```
python evaluation_metrics/cart_eval.py slack init --suite main          # 또는 --suite additional
python evaluation_metrics/cart_eval.py slack elapsed "<변환 안내 메시지 링크>" "<PDF 메시지 링크>"   # PDF 변환 시간
python evaluation_metrics/cart_eval.py slack compare <회차> "<Slack에서 받은 PDF>" "<Gmail 수신 PDF>"
python evaluation_metrics/cart_eval.py slack summary <회차>
python evaluation_metrics/cart_eval.py slack aggregate <회차1> <회차2> <회차3>   # E2E 완료율 합산
```

**실행 전**
- 기존 작업을 완료/취소한 뒤 전용 테스트 채널에서 `새 분석 시작`으로 신규 상태를 확인한다.
- 기억 범위가 채널·사용자 단위이므로 새 스레드만으로는 충분하지 않다.
- metadata.json에 실제 Run ID, 실행일(KST), 모델 설정을 기록한다.

**observations.csv 작성**
- 한 행 = 한 턴이다. `(…)` 행은 대조 작업이다.
- `status`: PASS / FAIL / UNJUDGED(증빙 부족) / NOT_RUN. FAIL이면 `error_type`을 적는다: A Slack 답변 / B 도구 조회 / C PDF 반영 / 기타.
- `actual`, `evidence`는 필수다. evidence/에 캡처·산출물을 둔다. 고객 개별 ID·CSV 원본은 복사하지 않는다.
- `seconds`
  - 일반 응답: Slack “요청 처리 완료(N초)” 값
  - PDF 변환: `slack elapsed`로 계산한다. Word 첨부 경로에는 처리 시간이 표시되지 않는다.

**PDF·메일**
- PDF는 서버 임시 폴더에서 삭제되므로 Slack에서 내려받은 파일을 기준으로 쓴다.
- 메일은 테스트 계정만 사용한다.

**권장 실행 수**: RAG 통합 전 메인 3회. 실패 회차도 지우지 않는다.

## 2-1. 기능 영역별 평가 (대화 판단 외 영역을 고르게 측정)
| 명령 | 영역 | 방식 | 문항 | API |
|---|---|---|---|---|
| `analysis --allow-api` | 분석 실행 정확도 | 일반 분석 에이전트 답의 수치·순위 vs 정답 SQL(DuckDB 읽기 전용) | 12 × 3회 | 사용 |
| `copy --allow-api` | 대표 문구 수정 | 지정한 안·필드만 바뀌고 나머지는 글자까지 동일, 정확 지정 문구, 금지 표현, 거부해야 할 요청 | 10 × 3회 | 사용 |
| `tools` | 도구 근거 정확도 | 상품 판매 집계·상품 속성 vs 원자료 SQL, 무신사 비율 일관성, 없는 키워드·상품은 ‘데이터 없음’ | 11 | 없음 |
| `target` | 고객 선정 규칙 | R40 정책을 품목·색상·연령 조건별로 실행: 연령 범위, 집계 합계, 상위 3%·10% 기준, **11/25 시연 수치 재현**, 재실행 결정성 | 9 (`--quick` 2) | 없음 |
| `pdf` | Word→PDF 보존 | 서비스 변환 함수로 한글·표·삽입 이미지·수정 본문·승인값 8개 보존 | 5 | 없음 |
| `mail` | 메일 안전장치 | 임시 폴더·가짜 SMTP: 고객 대상·조건 미충족·수신자 2명 차단, 승인 없는 발송 차단, PNG 첨부 검증 | 9 | 없음 |
| `page` | 페이지 수정 규칙 | 지정 문구·톤·카드 순서만 변경, 이미지 API는 재생성 요청 때만 호출, 모순·미지원 요청 거부 | 10 | 없음 |

```
python evaluation_metrics/cart_eval.py offline                       # tools·page·mail·pdf·target 한 번에 (API 없음, target 수 분 소요)
python evaluation_metrics/cart_eval.py analysis --allow-api          # 12문항 × 3회
python evaluation_metrics/cart_eval.py copy --allow-api              # 10문항 × 3회
python evaluation_metrics/cart_eval.py target --quick                # 시연 재현·결정성만 빠르게
```
- 결과: `results/<영역>_<시각>/` — metadata.json, results.json(문항별 체크·근거), metrics.json(통과율·95% CI·실패 문항), observations.csv, context.json.
- `pdf`의 텍스트 대조는 `pypdf`(또는 PyMuPDF·pdftotext)가 있어야 판정된다. 없으면 해당 체크는 ‘판정 불가’로 남는다(`pip install pypdf`로 설치 가능, 설치 여부는 팀 판단).
- `tools`·`mail`·`page`·`pdf`는 규칙·안전장치 검증이라 통과가 기대값이다. 실패하면 그 자체가 결함이다. 정확도 성격의 수치는 `analysis`·`copy`·`llm`·`target`(시연 재현)에서 나온다.
- 부수 파일: `pdf`는 시스템 임시 폴더에서만 변환한다. `mail`은 임시 폴더를 서비스 root로 써서 프로젝트의 발송 상태 파일을 건드리지 않는다. `target`은 점수 파일을 저장하지 않고 집계만 기록한다(고객 ID 미저장).

## 3. 회귀 테스트
```
python evaluation_metrics/cart_eval.py regression
```
junit XML로 통과·실패·오류·건너뜀을 집계한다. 이전 536개와 수집 범위를 비교한다.

## 4. 보고서 자료 생성
```
python evaluation_metrics/cart_eval.py report                                   # 최신 llm·slack_main·regression 회차 자동 선택
python evaluation_metrics/cart_eval.py report --llm <회차> --slack <회차1> <회차2> <회차3>
```
`results/report_<시각>/`에 아래 파일이 생긴다.

| 파일 | 내용 |
|---|---|
| report.md | 6-1 표 초안, 6-3 체크별·평가 축별 결과, 실패 단계, 실패 사례, **기능 영역별 결과표와 영역별 실패**, 이전 회차 기록 |
| table_areas.csv | 기능 영역별 결과 (영역마다 최신 회차) |
| table_6-1.csv | 6-1 표 (평가 대상·지표·목표값·측정값·평가 조건·결과 해석) |
| table_6-3_failures.csv | 실패 사례 |
| table_6-3_by_category.csv | 세부 유형별 결과 |
| fig_checks.png | 체크별 통과율과 95% 신뢰구간 |
| fig_confusion.png | 의도 혼동행렬 |
| history_legacy_runs.csv | v1~v3 회차 대표 수치 |

**표기 규칙** (팀 프롬프트)
- ‘통과/평가(%)’로 쓰고, 판정 불가는 건수를 따로 적는다.
- 그 밖의 표기: 미측정, 평가 대상 없음, ‘1/1회, 단일 시연’, 사전 목표 미설정.
- LLM 평가는 문항 수 × 반복 수와 95% 신뢰구간을 함께 적고, ‘격리 평가(Slack 실제 실행 아님)’로 표시한다.

## 이전 결과 해석 (보존용)
- **v2**(의도 60/60, 20/20): 의도 라벨만 채점했다. 그래서 조건 탈락을 잡지 못했다.
- **v3**(case 117/120, 52/60): 이전 기준이다.
  - 조건 실패 8건 중 2건(X01)은 ‘오프라인’을 ‘매장’의 동의어로 인정하지 않은 채점 오류다. 통합본에서 고쳤다.
  - 6건(X02 “2020년 기준으로 다시 봐줘”, X08 “그럼 2018년이랑 비교해줘”, 각 3회)은 실제 결함이다. LLM은 조건을 넣어 재작성했지만, `drop_inherited_conditions`가 원문으로 되돌리면서 여성·니트·온라인 조건이 빠졌다.
- 보고서 본문에는 통합본 회차를 쓰고, 이전 회차는 경과 기록으로만 둔다.
