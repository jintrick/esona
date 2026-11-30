"""PDF の各ページを JPEG にする（スキル print-css-handoff の道具）。

生成AIの Web 画面は PDF を文字として読み、画像として見ないことがあるため、お手本は JPEG で渡す。
使い方: python pdf_to_jpeg.py <PDF> <出力フォルダ>   （PyMuPDF が要る: pip install pymupdf）
出力: <PDF名>-p1.jpg, <PDF名>-p2.jpg, ...
"""
from __future__ import annotations

import sys
from pathlib import Path

import fitz  # PyMuPDF


def main() -> int:
    pdf, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    with fitz.open(pdf) as doc:
        for number, page in enumerate(doc, 1):
            path = out / f"{pdf.stem}-p{number}.jpg"
            page.get_pixmap(dpi=150).save(str(path), jpg_quality=90)
            print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
