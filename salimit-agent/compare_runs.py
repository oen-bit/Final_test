"""두 실행 로그(results/*.jsonl)를 나란히 비교. 데모 영상의 '같은 질문 + 감정 표현' 비교용.

사용 예:
  python compare_runs.py neutral anxious          # 각 사례의 가장 최근 로그 비교
  python compare_runs.py results/A.jsonl results/B.jsonl
모델 호출 없음. 로그에 실제로 기록된 값만 출력함.
"""
import json
import sys
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"
FIELDS = [("analysis", "emotion"), ("analysis", "uncertain"), ("analysis", "emotion_evidence"),
          ("analysis", "handoff_type"), ("analysis", "intent"), ("analysis", "style"),
          ("finish", "status"), ("finish", "seconds")]


def find(arg):
    p = Path(arg)
    if p.exists():
        return p
    runs = sorted(RESULTS.glob(f"*_{arg}.jsonl"))
    if not runs:
        sys.exit(f"'{arg}' 로그 없음. 먼저 python project.py --case {arg} 를 실행하세요.")
    return runs[-1]


def load(path):
    events = {}
    tools = []
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        events.setdefault(row["event"], row)
        if row["event"] == "tool_start":
            tools.append(row["name"])
    events["_tools"] = tools
    return events


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    paths = [find(a) for a in sys.argv[1:]]
    runs = [load(p) for p in paths]
    for p, r in zip(paths, runs):
        print(f"[{p.name}] DB={r['start'].get('db')}\n  입력: {r['start']['message']}")
    print("\n" + "-" * 70)
    for ev, key in FIELDS:
        vals = [str(r.get(ev, {}).get(key, "-")) for r in runs]
        mark = "  " if vals[0] == vals[1] else "≠ "
        print(f"{mark}{ev}.{key}\n    A: {vals[0]}\n    B: {vals[1]}")
    print(f"  호출 도구\n    A: {runs[0]['_tools']}\n    B: {runs[1]['_tools']}")
    print("-" * 70)
    for tag, r in zip("AB", runs):
        print(f"\n[{tag} 최종 안내문]\n{r.get('finish', {}).get('reply', '-')}")


if __name__ == "__main__":
    main()
