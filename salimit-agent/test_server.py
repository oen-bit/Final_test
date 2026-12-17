"""실제 별도 MCP 서버(stdio)에 연결해 도구를 직접 시험. 모델·키·임베딩은 사용하지 않음."""
import asyncio
from datetime import date
from pathlib import Path

from fastmcp.client.transports import PythonStdioTransport
from langchain.mcp import MCPAdapter

from project import unpack

ROOT = Path(__file__).parent


def adapter(db):
    return MCPAdapter(PythonStdioTransport(ROOT / "mcp_server.py", args=["--db", str(ROOT / "data" / db)]))


async def main():
    async with adapter("system_db.json") as a:
        tools = {t.name: t for t in await a.list_tools()}
        assert set(tools) == {"get_contract", "list_defects", "get_defect", "create_repair_request", "record_handoff"}
        c = unpack(await tools["get_contract"].ainvoke({}))
        assert c["contract_id"] == "C-301" and "tenant_id" not in c
        listed = str(await tools["list_defects"].ainvoke({}))
        assert "D-101" in listed and "D-201" not in listed            # 다른 세대 건은 목록에 없음
        d101 = unpack(await tools["get_defect"].ainvoke({"defect_id": "d-101"}))
        assert d101["days_since_report"] == 2 and d101["overdue"] is True and d101["self_repair_claim_allowed"] is True
        d103 = unpack(await tools["get_defect"].ainvoke({"defect_id": "D-103"}))
        assert d103["overdue"] is False and d103["escalate"] is False
        assert "error" in unpack(await tools["get_defect"].ainvoke({"defect_id": "D-999"}))
        assert "다른 세대" in unpack(await tools["get_defect"].ainvoke({"defect_id": "D-201"}))["error"]
        # 승인 후 그래프가 호출하는 요청 도구
        new = unpack(await tools["create_repair_request"].ainvoke({"category": "출입·잠금", "description": "현관 도어락 잠김 불가"}))
        assert new["accepted"] is True and new["urgent"] is True and new["visit_deadline_days"] == 1
        dup = unpack(await tools["create_repair_request"].ainvoke({"category": "누수·배관", "description": "싱크대 누수 재발"}))
        assert dup["accepted"] is False and dup["duplicate_of"] == "D-103" and dup["reports_count"] == 3 and dup["escalate"] is True
        bad = unpack(await tools["create_repair_request"].ainvoke({"category": "전기", "description": "  "}))
        assert bad["accepted"] is False
        h = unpack(await tools["record_handoff"].ainvoke({"reason": "안전위험", "summary": "가스 냄새"}))
        assert h["handoff_id"] == "H-0001" and "가상" in h["status"]
        print("PASS: 실제 MCP 도구 목록·계약·목록·단건(기한 초과)·없는 ID·다른 세대 거절·신규 접수·중복 재접수→반복 이관·빈 설명 거절·이관 기록")

    # 같은 질문이라도 시스템 데이터가 바뀌면 조회 결과가 달라짐 (시연용 변경본)
    async with adapter("system_db_after.json") as a:
        tools = {t.name: t for t in await a.list_tools()}
        d101 = unpack(await tools["get_defect"].ainvoke({"defect_id": "D-101"}))
        assert d101["status"] == "기사 배정" and d101["visit_date"] == "2026-12-11" and d101["overdue"] is False
        assert unpack(await tools["get_defect"].ainvoke({"defect_id": "D-103"}))["escalate"] is True
        print("PASS: 변경본 DB에서 D-101 기한 초과 해제(방문 일정 있음)·D-103 반복 이관(3회)")

    # 기한 경계는 계산 함수를 직접 시험 (MCP 전송 시험과 구분)
    import mcp_server as server
    base = {"contract_id": "C-301", "category": "기타", "summary": "가상", "status": "접수됨", "visit_date": None, "reports_count": 1}
    today = date(2026, 12, 10)
    cases = [
        (dict(urgent=True, reported_at="2026-12-09"), False),   # 긴급 1일: 기한 내
        (dict(urgent=True, reported_at="2026-12-08"), True),    # 긴급 2일: 초과
        (dict(urgent=False, reported_at="2026-12-03"), False),  # 일반 7일: 기한 내
        (dict(urgent=False, reported_at="2026-12-02"), True),   # 일반 8일: 초과
        (dict(urgent=False, reported_at="2026-11-01", visit_date="2026-12-20"), False),  # 일정 있으면 초과 아님
        (dict(urgent=False, reported_at="2026-11-01", status="수리 완료"), False),        # 완료 건 제외
    ]
    for extra, expected in cases:
        assert server.evaluate("T", {**base, **extra}, today)["overdue"] is expected, extra
    assert server.evaluate("T", {**base, "urgent": False, "reported_at": "2026-12-09", "reports_count": 3}, today)["escalate"] is True
    assert server.evaluate("T", {**base, "urgent": False, "reported_at": "2026-12-09", "reports_count": 3, "status": "수리 완료"}, today)["escalate"] is False
    print("PASS: 서버 규칙 단독 시험 8건(긴급 1·2일, 일반 7·8일, 일정 있음, 완료 건, 반복 3회, 완료 건 반복). 모델 시험 아님.")


if __name__ == "__main__":
    asyncio.run(main())
