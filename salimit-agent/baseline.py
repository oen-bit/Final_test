"""비교 실험용 기준(Baseline): RAG·MCP·감정 분석 없이 같은 모델에 질문만 넣은 일반 챗봇.

사용 예:  python baseline.py --case neutral   /   python baseline.py --case anxious
모델 호출 1회. 결과는 results/실행ID_baseline_사례.jsonl 에 저장.
"""
import argparse
import json
from datetime import datetime, timezone
from time import perf_counter

import config


def main():
    from langchain_google_genai import ChatGoogleGenerativeAI

    p = argparse.ArgumentParser()
    p.add_argument("--case", choices=list(config.CASES), default="neutral")
    a = p.parse_args()
    message = config.CASES[a.case]
    model = ChatGoogleGenerativeAI(model=config.MODEL, temperature=0.0, max_retries=config.MODEL_RETRIES)
    start = perf_counter()
    reply = model.invoke([("system", "당신은 임대주택 하자·수리 상담 챗봇입니다. 다섯 문장 이내로 답하세요."),
                          ("human", message)]).text
    row = {"event": "baseline", "case": a.case, "model": config.MODEL, "message": message,
           "reply": reply, "seconds": round(perf_counter() - start, 3)}
    out = config.ROOT / "results"
    out.mkdir(exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    (out / f"{run_id}_baseline_{a.case}.jsonl").write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(row, ensure_ascii=False, indent=1))
    print("\n===== 일반 챗봇(Baseline) 답변 =====\n" + reply)


if __name__ == "__main__":
    main()
