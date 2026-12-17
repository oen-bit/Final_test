"""data/repair_manual_source.md 를 RAG용 PDF로 변환한다. (한 번만 실행)
조항(1.1 등)은 반드시 줄 맨 앞에서 시작하도록 줄바꿈한다.
실행: python tools/make_manual_pdf.py
"""
from pathlib import Path
import textwrap

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data/repair_manual_source.md"
OUT = ROOT / "data/repair_manual.pdf"

WIDTH = 44          # 한 줄 글자 수(한글 기준)
FONT_SIZE = 10.5
LINE_H = 17
MARGIN_X, MARGIN_Y = 56, 64


def main():
    lines = []
    for raw in SRC.read_text(encoding="utf-8").splitlines():
        raw = raw.rstrip()
        if not raw:
            continue
        if raw.startswith("제") and "장" in raw[:4]:
            lines.append("")  # 장 앞 빈 줄
        lines.extend(textwrap.wrap(raw, WIDTH) or [""])

    doc = pymupdf.open()
    page = None
    y = 0
    for ln in lines:
        if page is None or y > 842 - MARGIN_Y:
            page = doc.new_page(width=595, height=842)
            y = MARGIN_Y
        page.insert_text((MARGIN_X, y), ln, fontname="korea", fontsize=FONT_SIZE)
        y += LINE_H
    doc.save(OUT)
    print(f"saved {OUT} ({doc.page_count} pages)")


if __name__ == "__main__":
    main()
