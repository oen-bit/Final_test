"""실제 LangGraph + 정해진 모의 응답 시험. API·RAG·모델 품질 검증이 아님."""
import asyncio
from types import SimpleNamespace

from langchain_core.runnables import RunnableLambda
from langgraph.types import Command

import config
from project import Log, build_graph

CHECK_OVERDUE = {"defect_id": "D-101", "status": "접수됨", "visit_date": None, "overdue": True,
                 "self_repair_claim_allowed": True, "escalate": False}
CHECK_SCHEDULED = {"defect_id": "D-101", "status": "기사 배정", "visit_date": "2026-12-11", "overdue": False,
                   "self_repair_claim_allowed": False, "escalate": False}


def analysis(emotion="중립", uncertain=False, handoff_type="없음", intent="문의", category="난방·온수", urgent=True):
    return RunnableLambda(lambda _: SimpleNamespace(
        emotion=emotion, uncertain=uncertain, evidence="모의 단서", handoff_type=handoff_type,
        intent=intent, category=category, summary="모의 요약", urgent=urgent))


class Recorder:
    """모의 조사·작성·서버 동작. 호출 여부와 작성 담당이 받은 프롬프트를 기록."""
    def __init__(self, checks=(CHECK_OVERDUE,), submit_result=None):
        self.prompts, self.submits, self.handoffs, self.researched = [], [], [], 0
        self.checks = list(checks)
        self.submit_result = submit_result or {"accepted": True, "defect_id": "D-901", "visit_deadline_days": 1}

    async def policy_worker(self, _):
        self.researched += 1
        return "[모의 문서 3.1·3.3] 긴급 1일, 기한 초과 시 자체 수리"

    async def system_worker(self, _):
        return "[모의 MCP] D-101 조회", self.checks

    async def writer(self, prompt):
        self.prompts.append(prompt)
        return "모의 답변. 실제 모델 결과 아님."

    async def submit(self, req):
        self.submits.append(req)
        return self.submit_result

    async def handoff(self, kind, summary):
        self.handoffs.append(kind)
        return {"handoff_id": "H-0001", "status": "매니저 확인 대기(가상)"}


def graph_for(analyzer, rec):
    return build_graph(analyzer, rec.policy_worker, rec.system_worker, rec.writer, rec, Log())


async def run(graph, message, decision=None, tid="t"):
    cfg = {"configurable": {"thread_id": tid}, "recursion_limit": 25}
    out = await graph.ainvoke({"message": message}, cfg)
    if decision and "__interrupt__" in out:
        out = await graph.ainvoke(Command(resume=decision), cfg)
    return out


async def main():
    n = 0
    # 1) 감정·불확실 → 응대 지침 선택, 근거·지침 분리 전달, 안내문 승인/거절
    for emotion, uncertain in [("중립", False), ("불안", False), ("분노", False), ("답답함", True)]:
        for decision in ["approve", "reject"]:
            rec = Recorder()
            out = await run(graph_for(analysis(emotion, uncertain), rec), "모의 문의", decision, f"{emotion}{decision}")
            expected = config.UNCERTAIN_STYLE if uncertain else config.STYLE_RULES[emotion]
            assert out["style"] == expected and expected in rec.prompts[0]
            assert "자체 수리" in rec.prompts[0] and '"overdue": true' in rec.prompts[0]
            assert out["status"] == ("approved_mock" if decision == "approve" else "rejected_mock")
            assert rec.submits == []  # 문의는 접수하지 않음
            n += 1

    # 2) 같은 사실, 감정만 다름 → 근거 구획은 같고 응대 지침만 달라짐
    a, b = Recorder(), Recorder()
    await run(graph_for(analysis("중립"), a), "같은 질문", "approve", "cmpA")
    await run(graph_for(analysis("불안"), b), "같은 질문", "approve", "cmpB")
    cut = lambda p: p.split("[응대 지침")[0]
    assert "[모의 MCP]" in a.prompts[0] and "[모의 문서" in a.prompts[0]  # 두 워커 결과가 모두 전달됨
    assert cut(a.prompts[0]) == cut(b.prompts[0]) and a.prompts[0] != b.prompts[0]
    n += 1

    # 3) 시스템 값이 바뀌면 작성 담당이 받는 확인값이 달라짐
    c = Recorder(checks=[CHECK_SCHEDULED])
    await run(graph_for(analysis("중립"), c), "같은 질문", "approve", "sys")
    assert '"visit_date": "2026-12-11"' in c.prompts[0] and '"overdue": false' in c.prompts[0]
    n += 1

    # 4) 모델이 안전위험 판단 → 조사·작성 생략, 감정별 첫 문장 + 안전 안내, 가상 이관 기록
    rec = Recorder()
    out = await run(graph_for(analysis("불안", handoff_type="안전위험"), rec), "가스 냄새")
    assert rec.researched == 0 and rec.prompts == [] and rec.handoffs == ["안전위험"]
    assert out["status"] == "handoff_안전위험" and out["reply"].startswith(config.HANDOFF_OPENERS["불안"])
    assert config.SAFETY_NOTICE in out["reply"] and "H-0001" in out["reply"]
    n += 1

    # 5) 모델이 이관을 놓쳐도 코드 안전망(키워드)이 법적분쟁으로 이관
    rec = Recorder()
    out = await run(graph_for(analysis("분노"), rec), "수리 안 해 주면 내용증명 보내겠습니다")
    assert out["handoff_type"] == "법적분쟁" and out["handoff_source"] == "keyword" and rec.researched == 0
    n += 1

    # 6) 서버가 반복 하자(escalate) 계산 → 작성 생략하고 이관
    rec = Recorder(checks=[{**CHECK_SCHEDULED, "defect_id": "D-103", "escalate": True}])
    out = await run(graph_for(analysis("답답함"), rec), "D-103 또 새요")
    assert out["status"] == "handoff_반복하자" and out["handoff_source"] == "server" and rec.prompts == []
    n += 1

    # 7) 수리 요청 + 승인 → 그래프 코드가 서버 접수 호출
    rec = Recorder()
    out = await run(graph_for(analysis("불안", intent="수리요청", category="출입·잠금"), rec), "도어락 수리 요청", "approve", "req")
    assert rec.submits == [{"category": "출입·잠금", "description": "모의 요약", "urgent": True}]
    assert out["status"] == "request_submitted_mock" and "D-901" in out["reply"]
    assert "요청 초안" in rec.prompts[0]
    n += 1

    # 8) 수리 요청 + 거절 → 접수 호출 없음
    rec = Recorder()
    out = await run(graph_for(analysis("중립", intent="수리요청"), rec), "수리 요청", "reject", "rej")
    assert rec.submits == [] and out["status"] == "rejected_mock"
    n += 1

    # 9) 승인했지만 서버가 중복·반복으로 판단 → 이관
    rec = Recorder(submit_result={"accepted": False, "duplicate_of": "D-103", "reports_count": 3, "escalate": True})
    out = await run(graph_for(analysis("답답함", intent="수리요청", category="누수·배관"), rec), "또 새요 접수", "approve", "dup")
    assert out["status"] == "handoff_반복하자" and rec.handoffs == ["반복하자"]
    n += 1

    # 10) 승인 중단 페이로드에 요청 초안·모사 안내 포함
    rec = Recorder()
    g = graph_for(analysis("중립", intent="수리요청"), rec)
    out = await g.ainvoke({"message": "x"}, {"configurable": {"thread_id": "p"}, "recursion_limit": 25})
    payload = out["__interrupt__"][0].value
    assert payload["repair_request"]["category"] == "난방·온수" and "모사" in payload["notice"]
    n += 1

    # 11) Log가 도구 이름·결과를 함께 보관(서버 확인값 추출의 기반)
    log = Log()
    await log.on_tool_start({"name": "get_defect"}, "{'defect_id': 'D-101'}", run_id="r1")
    await log.on_tool_end('{"defect_id": "D-101", "overdue": true}', run_id="r1")
    assert log.tool_results == [("get_defect", {"defect_id": "D-101", "overdue": True})]
    n += 1

    print(f"PASS {n}건: 감정별 지침·근거 분리·시스템 값 반영·안전/법적/반복 이관·키워드 안전망·요청 승인/거절/중복. 실제 API 검증 아님.")


if __name__ == "__main__":
    asyncio.run(main())
