"""개인 LLM API 키 연결 후 실행하는 실제 API 검증 스크립트."""

import argparse
import json
from pathlib import Path

import requests
from dotenv import dotenv_values


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000"
    )
    parser.add_argument("--user", required=True)
    parser.add_argument("--run-live", action="store_true")
    args = parser.parse_args()

    # 명시적으로 허용한 경우에만 실제 LLM 호출
    if not args.run_live:
        print("실제 실행에는 --run-live 옵션이 필요합니다.")
        return

    config = dotenv_values(".env")
    keys = json.loads(config["CART_SIGNAL_API_KEYS"])

    session = requests.Session()
    session.headers.update({
        "X-API-Key": keys[args.user]
    })

    base_url = args.base_url.rstrip("/")
    results = []
    thread_id = None

    cases = [
        ("LIVE-01", "안녕하세요. 어떤 기능을 사용할 수 있나요?"),
        ("LIVE-02", "2020년 1월 온라인 구매 건수를 알려줘"),
        ("LIVE-03", "그럼 매장 구매 건수는?"),
        ("LIVE-04", "무신사 아우터 리뷰에서 보온성 관련 평가를 분석해줘"),
    ]

    # 실제 Agent 요청 및 응답 확인
    for test_id, message in cases:
        payload = {"message": message}

        if thread_id:
            payload["thread_id"] = thread_id

        try:
            response = session.post(
                f"{base_url}/chat",
                json=payload,
                timeout=600
            )

            data = response.json()

            passed = (
                response.status_code == 200
                and not data.get("error")
                and bool(data.get("answer"))
            )

            results.append({
                "test_id": test_id,
                "question": message,
                "http_status": response.status_code,
                "response_ok": passed,
                "response": data
            })

            print(
                f"{test_id}: "
                f"{'PASS' if passed else 'FAIL'}"
            )

            # 실패 시 후속 LLM 호출 중단
            if not passed:
                break

            thread_id = data.get("thread_id", thread_id)

        except (requests.RequestException, ValueError) as exc:
            results.append({
                "test_id": test_id,
                "response_ok": False,
                "error_type": type(exc).__name__
            })
            break

    # 대화 저장 여부 확인
    if thread_id:
        response = session.get(
            f"{base_url}/conversations/{thread_id}",
            timeout=30
        )

        results.append({
            "test_id": "LIVE-05",
            "http_status": response.status_code,
            "response_ok": response.status_code == 200
        })

    # 실제 검증 결과 저장
    output = Path("results/live_api_validation")
    output.mkdir(parents=True, exist_ok=True)

    path = output / "results.json"
    path.write_text(
        json.dumps(results, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    print(f"결과 저장: {path}")


if __name__ == "__main__":
    main()
