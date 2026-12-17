"""설정 ④: 살림잇 가상 하자 관리 시스템 MCP 서버.
직접 실행하지 않음. project.py / test_server.py 가 실제 MCP(stdio) 연결로 띄움.

- 데이터: data/system_db.json (실행 인자 --db 로 다른 파일 지정 가능). 도구 호출마다 파일을 다시 읽으므로
  시연 중 JSON 값을 바꾸면 다음 조회부터 결과가 달라짐.
- 기한·기한 초과·자체 수리 가능·반복 이관 판단은 모델이 아니라 이 서버 코드가 계산함.
- 조회 도구(get_contract, list_defects, get_defect)만 조사 담당에게 제공.
- create_repair_request, record_handoff 는 그래프 코드가 '임차인 승인' 또는 '이관' 뒤에만 직접 호출.
  기록은 서버 프로세스 메모리에만 남는 가상 기록이며 실제 임대인 통보·기사 배정·연락은 없음.
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

from fastmcp import FastMCP

ROOT = Path(__file__).resolve().parent
DEFAULT_DB = ROOT / "data/system_db.json"
URGENT_DAYS, NORMAL_DAYS = 1, 7   # 규정 3.1·3.2 와 일치. 문서를 바꾸면 함께 수정
SELF_REPAIR_LIMIT = 300_000       # 규정 3.3
REPEAT_LIMIT = 3                  # 규정 6.3
URGENT_CATEGORIES = {"난방·온수", "출입·잠금"}  # 3.1 (누수 피해 확산은 설명에 따라 판단하므로 요청 시 urgent 인자로 받음)
CATEGORIES = ["난방·온수", "누수·배관", "전기", "출입·잠금", "곰팡이·결로", "기타"]

mcp = FastMCP("salimit-repair")
DB_PATH = DEFAULT_DB
NEW_DEFECTS = {}   # 승인 후 접수된 가상 요청 (프로세스 종료 시 소멸)
EXTRA_REPORTS = {}  # 중복 접수로 늘어난 재접수 횟수
HANDOFFS = []


def load_db():
    db = json.loads(Path(DB_PATH).read_text(encoding="utf-8"))
    db["defects"].update(NEW_DEFECTS)
    return db


def session_contract(db):
    """서버가 정한 가상 로그인 임차인의 계약. 모델 인자로 바꾸지 않음."""
    for cid, c in db["contracts"].items():
        if c["tenant_id"] == db["session_tenant"]:
            return cid, c
    return None, None


def evaluate(defect_id, d, today):
    """하자 한 건의 기한·기한 초과·자체 수리 가능·반복 이관 여부를 계산."""
    days = (today - date.fromisoformat(d["reported_at"])).days
    deadline = URGENT_DAYS if d["urgent"] else NORMAL_DAYS
    count = d["reports_count"] + EXTRA_REPORTS.get(defect_id, 0)
    open_ = d["status"] != "수리 완료"
    overdue = open_ and d["visit_date"] is None and days > deadline
    return {
        "defect_id": defect_id, **{k: v for k, v in d.items() if k != "reports_count"},
        "reports_count": count, "today": today.isoformat(), "days_since_report": days,
        "visit_deadline_days": deadline, "overdue": overdue,
        "self_repair_claim_allowed": overdue,  # 규정 3.3: 기한 내 방문 일정 미정 → 사전 통지 후 자체 수리·청구 가능
        "self_repair_limit_won": SELF_REPAIR_LIMIT if overdue else None,
        "escalate": open_ and count >= REPEAT_LIMIT,  # 규정 6.3
    }


def defect_view(defect_id):
    db = load_db()
    key = defect_id.strip().upper()
    d = db["defects"].get(key)
    if d is None:
        return {"error": "없는 하자 접수번호", "defect_id": key}
    cid, _ = session_contract(db)
    if d["contract_id"] != cid:
        return {"error": "조회할 수 없는 접수 건(다른 세대)", "defect_id": key}
    return evaluate(key, d, date.fromisoformat(db["today"]))


@mcp.tool
def get_contract() -> dict:
    """로그인한 임차인의 계약 정보(호실·임대인·담당 매니저·계약 기간)를 조회한다."""
    db = load_db()
    cid, c = session_contract(db)
    if cid is None:
        return {"error": "계약 정보 없음"}
    return {"contract_id": cid, **{k: v for k, v in c.items() if k != "tenant_id"}, "today": db["today"]}


@mcp.tool
def list_defects() -> list[dict]:
    """로그인한 임차인의 하자 접수 목록(접수번호·분류·요약·상태)을 조회한다."""
    db = load_db()
    cid, _ = session_contract(db)
    return [{"defect_id": k, "category": v["category"], "summary": v["summary"], "status": v["status"]}
            for k, v in db["defects"].items() if v["contract_id"] == cid]


@mcp.tool
def get_defect(defect_id: str) -> dict:
    """하자 접수번호(D-000)로 상태·방문 일정·접수 후 일수·방문 기한·기한 초과·자체 수리 청구 가능·반복 이관 여부를 조회한다. 날짜 계산은 서버가 한다."""
    return defect_view(defect_id)


def repair_rules(category: str, description: str, urgent: bool) -> dict:
    """수리 요청 접수 처리. 모델 없이도 조건을 시험할 수 있게 분리함."""
    if category not in CATEGORIES:
        return {"accepted": False, "note": f"분류는 {CATEGORIES} 중 하나여야 함"}
    if not description.strip():
        return {"accepted": False, "note": "증상 설명 필요(규정 1.1)"}
    db = load_db()
    cid, _ = session_contract(db)
    if cid is None:
        return {"accepted": False, "note": "계약 정보 없음"}
    today = date.fromisoformat(db["today"])
    for k, d in db["defects"].items():  # 규정 1.3 중복 접수
        if d["contract_id"] == cid and d["category"] == category and d["status"] != "수리 완료":
            EXTRA_REPORTS[k] = EXTRA_REPORTS.get(k, 0) + 1
            view = evaluate(k, d, today)
            return {"accepted": False, "duplicate_of": k, "reports_count": view["reports_count"],
                    "escalate": view["escalate"], "note": "처리 중인 같은 분류 하자가 있어 재접수 횟수만 늘림(가상)"}
    new_id = f"D-{900 + len(NEW_DEFECTS) + 1}"
    urgent = bool(urgent) or category in URGENT_CATEGORIES
    NEW_DEFECTS[new_id] = {"contract_id": cid, "category": category, "summary": description.strip()[:60],
                           "urgent": urgent, "reported_at": db["today"], "status": "접수됨",
                           "visit_date": None, "reports_count": 1}
    return {"accepted": True, "defect_id": new_id, "urgent": urgent,
            "visit_deadline_days": URGENT_DAYS if urgent else NORMAL_DAYS,
            "status": "접수됨(가상 기록, 실제 임대인 통보·기사 배정 없음)"}


@mcp.tool
def create_repair_request(category: str, description: str, urgent: bool = False) -> dict:
    """[그래프 전용] 임차인이 승인한 수리 요청을 가상 접수한다. 중복·분류·설명 조건은 서버가 확인한다. 실제 수리 배정은 없다."""
    return repair_rules(category, description, urgent)


@mcp.tool
def record_handoff(reason: str, summary: str) -> dict:
    """[그래프 전용] 담당 매니저 이관을 가상 기록한다. 실제 연락·알림은 없다."""
    db = load_db()
    _, c = session_contract(db)
    hid = f"H-{len(HANDOFFS)+1:04d}"
    HANDOFFS.append({"handoff_id": hid, "reason": reason, "summary": summary[:200]})
    return {"handoff_id": hid, "manager": (c or {}).get("manager"), "status": "매니저 확인 대기(가상)"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(DEFAULT_DB))
    args = parser.parse_args()
    DB_PATH = Path(args.db)
    if not DB_PATH.exists():
        print(f"DB 파일 없음: {DB_PATH}", file=sys.stderr)
        sys.exit(1)
    mcp.run(show_banner=False)
