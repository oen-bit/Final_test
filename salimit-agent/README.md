# 살림잇 하자·수리 상담 인지감성 멀티 에이전트

청년 1인 가구 임차인이 자취방 하자(보일러·누수·도어락 등)를 겪을 때, **운영 규정 문서(RAG)** 와 **하자 관리 시스템(MCP)** 에서 확인한 사실을 바탕으로, **임차인의 감정 표현에 맞춘 말투·안내 순서**로 답하는 LangGraph 멀티 에이전트입니다. 수업 9장 `ch9_starter` 뼈대를 기반으로 주제·문서·서버·그래프를 바꿨습니다.

> 모든 데이터(계약·하자·규정)는 **실습용 가상 데이터**입니다. 실제 임대인 통보·수리기사 배정·연락·결제는 일어나지 않습니다.

## 1. 구성

| 파일 | 역할 |
|---|---|
| `config.py` | 역할·감정 범주·감정별 응대 지침·이관 조건(키워드 안전망)·예문 |
| `rag_tools.py` | `data/repair_manual.pdf`를 조항(1.1 등) 단위로 분할·임베딩, `search_manual` 검색 도구 |
| `mcp_server.py` | 별도 프로세스 MCP 서버. 계약·하자 조회, 기한/기한초과/자체수리/반복이관 **서버 계산**, 승인 후 가상 접수·이관 기록 |
| `project.py` | LangGraph: 분석 → (이관) / 문서 워커(RAG)·시스템 워커(MCP) 병렬 조사 → 작성 → 승인(interrupt) → 접수 |
| `baseline.py` | 비교 실험용 일반 챗봇(RAG·MCP·감정 분석 없이 같은 모델에 질문만 전달) |
| `compare_runs.py` | 두 실행 로그를 나란히 비교(감정만 다른 입력, DB만 다른 실행) |
| `data/repair_manual.pdf` | 가상 운영 규정(7장 23조항). 원문은 `repair_manual_source.md`, 생성은 `tools/make_manual_pdf.py` |
| `data/system_db.json` | 가상 시스템 데이터(기본) |
| `data/system_db_after.json` | 시연용 변경본: D-101에 방문 일정 생김, D-103 재접수 3회 |
| `test_server.py` / `test_graph.py` | 키 없이 실행하는 실제 MCP 서버 시험 / 모의 응답 그래프 시험 |
| `구조도.md` | 실제 구현 구조(mermaid) |
| `데모_시나리오.md` | 데모 영상 촬영 순서 |

## 2. 실행 준비

```bash
python -m pip install -r requirements.txt
cp .env.example .env     # .env에 본인 키 입력. 깃허브에 올리지 않음(.gitignore 포함)
```

## 3. 키 없이 먼저 확인

```bash
python test_server.py    # 실제 MCP 연결, 가상 데이터만 사용
python test_graph.py     # 실제 LangGraph + 정해진 모의 응답(모델 품질 검증 아님)
```

## 4. 실제 모델로 한 사례씩 실행 (요금 발생 가능)

```bash
python project.py --case neutral                 # 같은 질문(중립)
python project.py --case anxious                 # 같은 질문 + 불안 표현
python project.py --case angry                   # 같은 질문 + 분노 표현
python compare_runs.py neutral anxious           # 두 실행 나란히 비교

python project.py --case neutral --db data/system_db_after.json   # 시스템 정보 변경 후 같은 질문

python project.py --case request                 # 수리 요청 → 승인 → 가상 접수(D-901)
python project.py --case request --decision reject   # 승인 거절 → 접수 안 됨
python project.py --case duplicate               # 중복 재접수 → 3회 → 반복 하자 이관
python project.py --case safety                  # 가스 냄새 → 안전위험 이관
python project.py --case legal                   # 내용증명·소송 → 법적분쟁 이관
python project.py --case policy | missing | unknown
python project.py --message "가상 문장" --decision approve
```

로그: 터미널과 `results/실행ID_사례.jsonl`.

한 번에 모두 실행(Windows): `run_all.bat` — 실험 환경 정보(`results/env.txt`)와 사례별 터미널 출력(`results/console_*.txt`)을 저장함.

## 5. 핵심 설계

- **조사 워커**: 문서 워커(RAG)와 시스템 워커(MCP)는 모델 호출 없이 도구를 직접 실행하며 LangGraph에서 병렬로 돈다. 질문 1건의 모델 호출은 분석 1회 + 작성 1회(이관 시 1회)로, 무료 등급 한도(하루 20회) 안에서 실험할 수 있게 했다.
- **인지(사실)**: 규정은 RAG(조항 번호 보존), 현재 상태는 MCP 서버. 기한·기한 초과·자체 수리 가능·반복 이관은 **서버 코드가 계산**하고, 시스템 워커가 받은 `get_defect` 결과를 작성 담당에게 `[시스템 확인값]`으로 별도 전달.
- **감성(응대)**: 분석 담당이 `emotion`(분노/불안/답답함/만족/중립)·`uncertain`·근거 구절을 구조화 출력 → 코드가 `STYLE_RULES`에서 지침 선택 → 작성 담당 프롬프트의 **별도 구획**으로 전달. 감정은 말투·순서에만 반영하고 사실·기한·책임은 바꾸지 않음.
- **이관**: (1) 모델 판단 `handoff_type`, (2) 원문 키워드 안전망, (3) 서버의 `escalate`(같은 하자 3회↑). 이관 시 조사·작성을 생략하고 감정별 고정 첫 문장 + 고정 안내문, 서버에 가상 이관 기록(H-0001).
- **승인**: `interrupt`로 멈추고 `--decision`으로 재개(사람 입력 모사). 수리 요청 의도가 있을 때만 승인 후 그래프 코드가 `create_repair_request`를 호출해 가상 접수. 접수·이관 도구는 모델에게 주지 않음.

## 6. 실제 기능 / 모사 구분

| 항목 | 구분 |
|---|---|
| 문서 검색(RAG), MCP 서버 연결·조회·서버 계산 | 실제 동작 (가상 데이터) |
| 승인 | **모사**: 사람 대신 CLI 인자 `--decision`이 값을 넣음 |
| 수리 요청 접수 | **가상 기록**: MCP 서버 메모리에만 저장, 프로세스 종료 시 소멸. 임대인 통보·기사 배정 없음 |
| 담당 매니저 이관 | **가상 기록**: H-번호만 생성, 실제 연락·알림 없음 |
| 로그인·권한 | `session_tenant` 고정 가상 사용자. 실제 인증 없음 |

## 7. 한계

- 감정 분류·공감 품질·사실 준수는 모델에 달려 있으며 보장되지 않음. 결과를 직접 확인해야 함.
- 서버 `escalate` 분기는 시스템 워커가 해당 건을 조회했을 때만 동작함(원문의 접수번호, 또는 번호가 없을 때 같은 분류의 처리 중 건).
- 조사 워커는 판단 없이 항상 검색·조회하므로 질문과 무관한 조항이 섞일 수 있고, 걸러 내는 일은 작성 담당이 함.
- 승인 대기 상태는 메모리 체크포인터라 프로세스 종료 시 사라짐. UI·영구 저장·실제 발송 없음.
- 모델 ID(`config.MODEL`)는 수업 기본값. 계정에서 쓸 수 없으면 허용된 ID로 바꿈.
