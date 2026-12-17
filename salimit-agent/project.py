"""살림잇 하자·수리 상담 인지감성 멀티 에이전트 (LangGraph + RAG + MCP).

흐름: analyze(감정·불확실·이관·요청 의도) → [이관] handoff
                                         → policy_research(문서 워커, RAG) ┐ 병렬
                                         → system_research(시스템 워커, MCP) ┘
      → collect → [서버가 반복 하자 escalate=true] handoff
      → write(근거 + 시스템 확인값 + 감정별 응대 지침) → approve(interrupt, 임차인 승인 모사)
      → [수리 요청 + 승인] submit(MCP create_repair_request 가상 접수) → END

감정 분석은 추정임. 이 코드는 상태 전달과 실행 이벤트를 기록하며 정확성·사용자 효과를 보장하지 않음.
실행 방법은 README 참조.
"""
import argparse
import asyncio
import json
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Literal
from uuid import uuid4

from dotenv import load_dotenv
from typing_extensions import TypedDict

import config


class State(TypedDict, total=False):
    message: str
    emotion: str
    uncertain: bool
    emotion_evidence: str
    handoff_type: str        # 없음 / 안전위험 / 법적분쟁 / 반복하자
    handoff_source: str      # model / keyword / model+keyword / server
    intent: str              # 문의 / 수리요청
    request: dict            # 수리 요청 초안(분류·설명·긴급)
    category: str            # 분석된 하자 분류(워커 검색·조회에 사용)
    defect_summary: str
    style: str
    policy_facts: str        # 문서 워커(RAG) 결과
    system_facts: str        # 시스템 워커(MCP) 결과
    checks: list             # 서버가 계산한 get_defect 결과(코드가 로그에서 추출)
    reply: str
    status: str
    record: dict             # 서버 가상 기록(접수번호·이관번호)


def unpack(result):
    """MCP 도구 결과(문자열 JSON / 텍스트 블록 목록 / dict)를 파이썬 값으로."""
    if isinstance(result, (dict, list)) and not (isinstance(result, list) and result and isinstance(result[0], dict) and result[0].get("type") == "text"):
        return result
    if isinstance(result, str):
        try:
            return json.loads(result)
        except json.JSONDecodeError:
            return result
    if isinstance(result, tuple):
        return unpack(result[0])
    if isinstance(result, list):
        texts = [b.get("text", "") for b in result if isinstance(b, dict) and b.get("type") == "text"]
        if len(texts) == 1:
            return unpack(texts[0])
        return [unpack(t) for t in texts]
    return result


def handoff_keyword(message):
    """규정 6.1·6.2 코드 안전망. 모델 판단과 별개로 원문 키워드를 검사."""
    for kind, words in config.HANDOFF_KEYWORDS.items():
        if any(w in message for w in words):
            return kind
    return None


def summarize_checks(checks):
    if not checks:
        return "(이번 조사에서 하자 단건 조회 결과 없음)"
    keys = ["defect_id", "category", "summary", "status", "visit_date", "today", "days_since_report",
            "visit_deadline_days", "overdue", "self_repair_claim_allowed", "self_repair_limit_won", "reports_count"]
    return "\n".join(json.dumps({k: c.get(k) for k in keys}, ensure_ascii=False) for c in checks)


def build_graph(analyzer, policy_worker, system_worker, writer, actions, log):
    """분석·조사·작성·서버 동작을 인자로 받아 실제 모델 없이도 흐름을 시험할 수 있음.

    policy_worker(state) -> str                         문서 워커(RAG). 모델 호출 없음
    system_worker(state) -> (text:str, checks:list)     시스템 워커(MCP). 모델 호출 없음
    actions.submit(request:dict) -> dict / actions.handoff(kind:str, summary:str) -> dict
    """
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import interrupt

    async def analyze(s):
        start = perf_counter()
        r = await analyzer.ainvoke(s["message"])
        if r.emotion not in config.STYLE_RULES:
            raise ValueError("분석 감정에 대응하는 STYLE_RULES가 없음")
        style = config.UNCERTAIN_STYLE if r.uncertain else config.STYLE_RULES[r.emotion]
        kw = handoff_keyword(s["message"])
        model_kind = r.handoff_type if r.handoff_type != "없음" else None
        kind = model_kind or kw or "없음"
        source = "+".join(x for x, ok in [("model", model_kind), ("keyword", kw)] if ok) or "-"
        request = ({"category": r.category, "description": r.summary, "urgent": r.urgent}
                   if r.intent == "수리요청" else {})
        values = dict(emotion=r.emotion, uncertain=r.uncertain, emotion_evidence=r.evidence,
                      category=r.category, defect_summary=r.summary,
                      handoff_type=kind, handoff_source=source, intent=r.intent, request=request, style=style)
        log.emit("analysis", seconds=round(perf_counter()-start, 3), **values)
        return values

    async def policy_research(s):
        start = perf_counter()
        facts = await policy_worker(s)
        log.emit("policy_research", seconds=round(perf_counter()-start, 3), facts=facts)
        return {"policy_facts": facts}

    async def system_research(s):
        start = perf_counter()
        text, checks = await system_worker(s)
        log.emit("system_research", seconds=round(perf_counter()-start, 3), facts=text, checks=checks)
        return {"system_facts": text, "checks": checks}

    async def collect(s):
        """두 워커 결과가 모두 모인 뒤 실행. 규정 6.3: 서버가 계산한 escalate로 코드가 분기."""
        if any(c.get("escalate") for c in s.get("checks") or []):
            log.emit("collect", escalate=True)
            return {"handoff_type": "반복하자", "handoff_source": "server"}
        log.emit("collect", escalate=False)
        return {}

    async def write(s):
        start = perf_counter()
        req = s.get("request") or {}
        prompt = (f"[조사 근거 1: 운영 규정 검색 결과(RAG, 관련 없는 조항이 섞일 수 있음)]\n{s['policy_facts']}"
                  f"\n\n[조사 근거 2: 하자 관리 시스템 조회 결과(MCP)]\n{s['system_facts']}"
                  f"\n\n[시스템 확인값: MCP 서버가 계산한 값. 판단은 이 값을 따름]\n{summarize_checks(s.get('checks'))}"
                  f"\n\n[요청 의도]\n{s['intent']}" + (f" / 요청 초안: {json.dumps(req, ensure_ascii=False)}" if req else "") +
                  f"\n\n[응대 지침: 말투·순서에만 적용. 사실·자격·기한을 바꾸는 근거가 아님]\n{s['style']}"
                  f"\n감정 추정={s['emotion']}, 불확실={s['uncertain']}, 근거 표현=\"{s.get('emotion_evidence', '')}\""
                  f"\n\n[임차인 원문]\n{s['message']}")
        reply = await writer(prompt)
        log.emit("write", seconds=round(perf_counter()-start, 3), emotion=s["emotion"], style=s["style"], reply=reply)
        return {"reply": reply}

    async def approve(s):
        req = s.get("request") or None
        decision = interrupt({
            "draft": s["reply"], "repair_request": req,
            "notice": ("수리 요청 접수 승인 모사: approve 시 가상 서버에 접수 기록만 남음(실제 임대인 통보·기사 배정 없음)"
                       if req else "안내문 승인 모사: 실제 발송 없음"),
        })
        if decision not in ("approve", "reject"):
            raise ValueError("승인값은 approve 또는 reject")
        log.emit("approval", decision=decision, target="repair_request" if req else "reply_only")
        if decision == "reject":
            return {"status": "rejected_mock"}
        return {"status": "approved_pending_submit" if req else "approved_mock"}

    async def submit(s):
        res = await actions.submit(s["request"])
        log.emit("submit", result=res)
        if res.get("accepted"):
            line = (f"\n\n[접수 결과] 수리 요청이 {res['defect_id']}(으)로 가상 접수되었습니다. "
                    f"규정상 {res['visit_deadline_days']}일 안에 방문 일정이 잡혀야 하며, 실제 기사 배정·임대인 통보는 이 실습에서 일어나지 않습니다.")
            return {"status": "request_submitted_mock", "record": res, "reply": s["reply"] + line}
        if res.get("escalate"):
            return {"handoff_type": "반복하자", "handoff_source": "server", "record": res}
        if res.get("duplicate_of"):
            line = f"\n\n[접수 결과] 처리 중인 {res['duplicate_of']} 건이 있어 새 건 대신 재접수 횟수({res['reports_count']}회)로 기록했습니다(가상)."
        else:
            line = f"\n\n[접수 결과] 접수되지 않았습니다: {res.get('note', '서버 조건 불충족')}"
        return {"status": "request_not_created", "record": res, "reply": s["reply"] + line}

    async def handoff(s):
        kind = s["handoff_type"]
        rec = await actions.handoff(kind, s["message"])
        reply = f"{config.HANDOFF_OPENERS[s['emotion']]} {config.HANDOFF_MESSAGES[kind]}"
        if rec.get("handoff_id"):
            reply += f" (이관번호 {rec['handoff_id']})"
        log.emit("handoff", kind=kind, source=s.get("handoff_source"), record=rec, reply=reply)
        return {"status": f"handoff_{kind}", "reply": reply, "record": {**(s.get("record") or {}), **rec}}

    b = StateGraph(State)
    for name, fn in [("analyze", analyze), ("handoff", handoff), ("policy_research", policy_research),
                     ("system_research", system_research), ("collect", collect), ("write", write),
                     ("approve", approve), ("submit", submit)]:
        b.add_node(name, fn)
    b.add_edge(START, "analyze")
    b.add_conditional_edges(  # 이관이 아니면 문서 워커와 시스템 워커를 병렬 실행
        "analyze", lambda s: "handoff" if s["handoff_type"] != "없음" else ["policy_research", "system_research"],
        ["handoff", "policy_research", "system_research"])
    b.add_edge(["policy_research", "system_research"], "collect")  # 둘 다 끝나야 collect 실행
    b.add_conditional_edges("collect", lambda s: "handoff" if s.get("handoff_type") == "반복하자" else "write",
                            ["handoff", "write"])
    b.add_edge("write", "approve")
    b.add_conditional_edges("approve", lambda s: "submit" if s["status"] == "approved_pending_submit" else END,
                            ["submit", END])
    b.add_conditional_edges("submit", lambda s: "handoff" if s.get("handoff_type") == "반복하자" else END,
                            ["handoff", END])
    b.add_edge("handoff", END)
    return b.compile(checkpointer=InMemorySaver())  # 종료하면 소멸. 재개 시 중단 노드 처음부터 실행


def make_log_class():
    from langchain_core.callbacks import AsyncCallbackHandler

    class Log(AsyncCallbackHandler):
        """모델의 설명이 아닌 실제 실행 이벤트 기록. 도구 이름·결과를 함께 보관해 서버 확인값을 코드가 추출."""
        def __init__(self, path=None):
            self.path = path
            self.events = []
            self.started = {}
            self.tool_results = []  # (도구 이름, 파싱된 결과)

        def emit(self, event, **fields):
            row = {"event": event, **fields}
            self.events.append(row)
            print(json.dumps(row, ensure_ascii=False, default=str))
            if self.path:
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

        async def on_tool_start(self, serialized, input_str, *, run_id, **kwargs):
            name = (serialized or {}).get("name")
            self.started[str(run_id)] = (perf_counter(), name)
            self.emit("tool_start", call_id=str(run_id), name=name, arguments=input_str)

        async def on_tool_end(self, output, *, run_id, **kwargs):
            started, name = self.started.pop(str(run_id), (perf_counter(), None))
            content = getattr(output, "content", output)
            self.tool_results.append((name, unpack(content)))
            self.emit("tool_end", call_id=str(run_id), name=name, seconds=round(perf_counter()-started, 3), result=str(content))

        async def on_tool_error(self, error, *, run_id, **kwargs):
            _, name = self.started.pop(str(run_id), (None, None))
            self.emit("tool_error", call_id=str(run_id), name=name, error_type=type(error).__name__)

    return Log


Log = make_log_class()


@asynccontextmanager
async def create_runtime(log, db_path):
    from fastmcp.client.transports import PythonStdioTransport
    from langchain.agents import create_agent
    from langchain.mcp import MCPAdapter
    from langchain_core.runnables import RunnableLambda
    from langchain_google_genai import ChatGoogleGenerativeAI
    from pydantic import Field, create_model

    from rag_tools import search_manual

    load_dotenv(config.ROOT / ".env")
    from langchain_core.rate_limiters import InMemoryRateLimiter
    # 무료 등급 분당 호출 한도(RPM)를 넘지 않도록 모든 담당의 모델 호출을 한 줄로 조절
    limiter = InMemoryRateLimiter(requests_per_second=config.MODEL_RPM / 60, check_every_n_seconds=0.2, max_bucket_size=1)
    model = ChatGoogleGenerativeAI(model=config.MODEL, temperature=0.0, rate_limiter=limiter, max_retries=config.MODEL_RETRIES)
    Analysis = create_model(
        "Analysis",
        emotion=(Literal[tuple(config.EMOTIONS)], Field(description="텍스트에 나타난 감정의 작업용 분류. 중립=명확한 감정 표현 없음, 답답함=반복·지연에 대한 답답함")),
        uncertain=(bool, Field(description="문맥이 부족하거나 단서가 상충해 감정 추정이 불확실하면 true. 중립과 별개")),
        evidence=(str, Field(description="원문에서 짧게 인용한 감정 표현. 없으면 빈 문자열")),
        handoff_type=(Literal[tuple(config.HANDOFF_TYPES)], Field(description=config.HANDOFF_RULE)),
        intent=(Literal["문의", "수리요청"], Field(description="임차인이 수리 접수·요청을 명시적으로 원하면 수리요청, 상태·규정을 묻기만 하면 문의")),
        category=(Literal[tuple(config.DEFECT_CATEGORIES)], Field(description="언급된 하자의 분류. 하자 언급이 없으면 기타")),
        summary=(str, Field(description="하자 위치와 증상을 40자 이내로 요약. 원문에 없는 내용은 쓰지 않음")),
        urgent=(bool, Field(description="동절기 난방·온수 불가, 누수 피해 확산, 현관문 잠금 불가면 true")),
    )
    analyzer = RunnableLambda(lambda m: "감정, 이관 조건, 요청 의도를 서로 구분해 분석하세요.\n\n" + m) | model.with_structured_output(Analysis)

    transport = PythonStdioTransport(config.ROOT / "mcp_server.py", args=["--db", str(db_path)])
    async with MCPAdapter(transport) as adapter:
        all_tools = {t.name: t for t in await adapter.list_tools()}
        system_tools = [t for n, t in all_tools.items() if n in config.SYSTEM_READ_TOOLS]
        if len(system_tools) != len(config.SYSTEM_READ_TOOLS):
            raise ValueError("허용한 MCP 조회 도구가 서버에 없음. 서버 도구명과 SYSTEM_READ_TOOLS를 맞추세요.")
        log.emit("mcp_connected", read_tools=[t.name for t in system_tools],
                 graph_only_tools=["create_repair_request", "record_handoff"], db=str(db_path))

        writer_agent = create_agent(model, tools=[], system_prompt=(
            f"당신은 {config.SERVICE} 답변 담당입니다. 문서의 응대 예문을 그대로 복사할 의무는 없습니다. "
            "관찰된 표현에만 근거해 응대 지침을 적용하고 사실·규정 조건은 바꾸지 마세요.\n" + "\n".join(config.WRITER_RULES)))

        async def policy_worker(s):
            """문서 워커(RAG): 원문과 분석된 하자 요약으로 규정 조항을 검색. 모델 호출 없음."""
            query = f"{s['message']} (하자 분류: {s.get('category', '')})"
            return await search_manual.ainvoke({"query": query}, config={"callbacks": [log]})

        async def call(name, args):
            return unpack(await all_tools[name].ainvoke(args, config={"callbacks": [log]}))

        async def system_worker(s):
            """시스템 워커(MCP): 원문의 접수번호를 조회하고, 번호가 없으면 목록에서 같은 분류의 처리 중 건을 조회. 모델 호출 없음."""
            ids = sorted({m.upper() for m in re.findall(r"[Dd]-\d{3}", s["message"])})
            lines = []
            if not ids:
                listed = await call("list_defects", {})
                lines.append("내 접수 목록: " + json.dumps(listed, ensure_ascii=False))
                cat = s.get("category")
                ids = [d["defect_id"] for d in listed if isinstance(d, dict) and d.get("category") == cat
                       and d.get("status") != "수리 완료"]
            checks = []
            for did in ids:
                r = await call("get_defect", {"defect_id": did})
                lines.append(f"{did} 조회: " + json.dumps(r, ensure_ascii=False))
                if isinstance(r, dict) and "error" not in r:
                    checks.append(r)
            return "\n".join(lines) or "(조회 대상 없음)", checks

        async def writer(prompt):
            result = await writer_agent.ainvoke({"messages": [{"role": "user", "content": prompt}]},
                                                config={"callbacks": [log], "recursion_limit": config.AGENT_LIMIT})
            return result["messages"][-1].text

        class Actions:
            """승인·이관 이후 그래프 코드가 직접 호출하는 서버 동작(모델에게 주지 않음)."""
            async def submit(self, req):
                out = await all_tools["create_repair_request"].ainvoke(req, config={"callbacks": [log]})
                return unpack(out)

            async def handoff(self, kind, summary):
                out = await all_tools["record_handoff"].ainvoke({"reason": kind, "summary": summary},
                                                                config={"callbacks": [log]})
                return unpack(out)

        yield build_graph(analyzer, policy_worker, system_worker, writer, Actions(), log)


async def run(args):
    from langgraph.types import Command

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid4().hex[:6]
    output = config.ROOT / "results"
    output.mkdir(exist_ok=True)
    tag = args.case if not args.message else "custom"
    log = Log(output / f"{run_id}_{tag}.jsonl")
    message = args.message if args.message else config.CASES[args.case]
    db = Path(args.db).resolve()
    log.emit("start", mode="real_api", run_id=run_id, case=tag, model=config.MODEL, db=db.name, message=message)
    start = perf_counter()
    async with create_runtime(log, db) as graph:
        cfg = {"configurable": {"thread_id": run_id}, "recursion_limit": config.GRAPH_LIMIT}
        out = await graph.ainvoke({"message": message}, cfg)
        if "__interrupt__" in out:
            payload = out["__interrupt__"][0].value
            log.emit("paused", draft=payload["draft"], repair_request=payload["repair_request"], notice=payload["notice"])
            if args.decision == "pause":
                log.emit("finish", status="paused_memory_only", seconds=round(perf_counter()-start, 3))
                return
            out = await graph.ainvoke(Command(resume=args.decision), cfg)
        log.emit("finish", status=out["status"], emotion=out.get("emotion"), reply=out["reply"],
                 record=out.get("record"), seconds=round(perf_counter()-start, 3))
        print("\n===== 최종 안내문 =====\n" + out["reply"] + f"\n(상태: {out['status']})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=list(config.CASES), default="neutral")
    parser.add_argument("--message", help="가상 임차인 문장 직접 입력")
    parser.add_argument("--decision", choices=["approve", "reject", "pause"], default="approve")
    parser.add_argument("--db", default=str(config.DB_FILE), help="MCP 서버가 읽을 가상 시스템 데이터(JSON)")
    asyncio.run(run(parser.parse_args()))
