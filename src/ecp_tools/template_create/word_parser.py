from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Any, Iterable
from xml.etree import ElementTree as ET


WORD_NAMESPACE = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": WORD_NAMESPACE}
RANGE_RE = re.compile(
    r"[（(]\s*(-?\d+(?:\.\d+)?)\s*[-~至]\s*(-?\d+(?:\.\d+)?)\s*[）)]\s*$"
)


def _cell_text(cell: ET.Element) -> str:
    lines: list[str] = []
    for paragraph in cell.findall(".//w:p", NS):
        text = "".join(node.text or "" for node in paragraph.findall(".//w:t", NS))
        if text:
            lines.append(text)
    return "\n".join(lines).strip()


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _split_range(name: str) -> tuple[str, str, str]:
    match = RANGE_RE.search(name)
    if match is None:
        return name.strip(), "", ""
    return name[: match.start()].strip(), match.group(1), match.group(2)


def _score_fields(low: str, high: str) -> dict[str, Any]:
    is_minus = (bool(low) and float(low) < 0) or (bool(high) and float(high) < 0)
    if is_minus:
        maximum = abs(min(float(low or 0), float(high or 0)))
        maximum = int(maximum) if maximum.is_integer() else maximum
        highest, lowest, minus = str(maximum), "0", "是"
    else:
        highest, lowest, minus = high, low, "否"
    return {
        "评分细则": "是",
        "扣分项": minus,
        "可改默认分": "是",
        "默认分": highest,
        "要素分类": "其他",
        "分数类型": "级差",
        "最高分": highest,
        "最低分": lowest,
        "级差": "0.1",
        "分数序列": "",
        "AI分数类型": "主观分",
    }


def _read_first_table(path: Path) -> list[list[str]]:
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml")
    table = ET.fromstring(xml).find(".//w:tbl", NS)
    if table is None:
        raise ValueError("Word 里没找到表格")
    rows: list[list[str]] = []
    for table_row in table.findall("w:tr", NS):
        cells = [_cell_text(cell) for cell in table_row.findall("w:tc", NS)]
        rows.append((cells + ["", "", ""])[:3])
    if rows and ("项目" in rows[0][0] or "评审" in rows[0][1]):
        rows = rows[1:]
    return rows


def _build_tree_rows(table_rows: Iterable[list[str]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    last_project: str | None = None
    for project, element, content in table_rows:
        project, element, content = map(_normalize, (project, element, content))
        if not (project or element or content):
            continue
        if project and project != last_project:
            output.append({"层级": 1, "要素名称": project, "评分细则": "否"})
            last_project = project
        _, low, high = _split_range(element)
        if content and element:
            output.append({"层级": 2, "要素名称": element, "评分细则": "否"})
            row: dict[str, Any] = {"层级": 3, "要素名称": content}
            row.update(_score_fields(low, high))
            output.append(row)
        elif element or content:
            row = {"层级": 2, "要素名称": element or content}
            row.update(_score_fields(low, high))
            output.append(row)
    return output


def parse_review_docx(path: Path) -> list[dict[str, Any]]:
    return _build_tree_rows(_read_first_table(Path(path)))
