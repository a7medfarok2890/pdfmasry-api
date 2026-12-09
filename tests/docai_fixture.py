"""Rebuild Document AI responses from a JSON page/block description.

Lets the DOCX builder in docai.py run without Google credentials. The JSON
fixtures were extracted from real production output, and test_docai_direction
checks that the pre-change builder reproduces that output's document.xml
exactly, so the fixtures are known to be faithful.

JSON shape: {"pages": [[block, ...], ...]} where a block is
{"paragraph": "text"} or {"table": [[cell, ...], ...]} (first row = header;
a null cell is one Document AI never returned, i.e. a short row).
"""
from __future__ import annotations

import json
import os

from google.cloud import documentai

Doc = documentai.Document
FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
_BAND = 0.02  # each block gets its own vertical band, so none overlap


def _layout(text_parts: list[str], text: str, y: float) -> Doc.Page.Layout:
    start = sum(len(p) for p in text_parts)
    text_parts.append(text + "\n")
    return Doc.Page.Layout(
        text_anchor=Doc.TextAnchor(
            text_segments=[Doc.TextAnchor.TextSegment(start_index=start, end_index=start + len(text))]
        ),
        bounding_poly=documentai.BoundingPoly(
            normalized_vertices=[
                documentai.NormalizedVertex(x=0.1, y=y),
                documentai.NormalizedVertex(x=0.9, y=y),
                documentai.NormalizedVertex(x=0.9, y=y + _BAND / 2),
                documentai.NormalizedVertex(x=0.1, y=y + _BAND / 2),
            ]
        ),
    )


def load(name: str) -> tuple[Doc, Doc]:
    with open(os.path.join(FIXTURES, f"docai_{name}.json"), encoding="utf-8") as fh:
        spec = json.load(fh)

    ocr_text: list[str] = []
    form_text: list[str] = []
    ocr_pages, form_pages = [], []
    for blocks in spec["pages"]:
        paragraphs, tables = [], []
        for index, block in enumerate(blocks):
            y = index * _BAND
            if "paragraph" in block:
                paragraphs.append(Doc.Page.Paragraph(layout=_layout(ocr_text, block["paragraph"], y)))
            else:
                rows = []
                for row in block["table"]:
                    cells = [
                        Doc.Page.Table.TableCell(layout=_layout(form_text, cell, y))
                        for cell in row
                        if cell is not None
                    ]
                    rows.append(Doc.Page.Table.TableRow(cells=cells))
                tables.append(
                    Doc.Page.Table(
                        layout=_layout([], "", y),
                        header_rows=rows[:1],
                        body_rows=rows[1:],
                    )
                )
        ocr_pages.append(Doc.Page(paragraphs=paragraphs))
        form_pages.append(Doc.Page(tables=tables))

    return (
        Doc(text="".join(ocr_text), pages=ocr_pages),
        Doc(text="".join(form_text), pages=form_pages),
    )
