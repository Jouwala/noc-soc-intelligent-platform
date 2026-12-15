# -*- coding: utf-8 -*-
"""服务端 UNIFIED_EXCEL_V1 工作簿写出器（样式与 docs/EXCEL_EXPORT_STANDARD.md 同源）。

本模块只负责「一套 sheet 规格 → 一个 xlsx」的渲染，不碰数据/网络。日常邮件附件
（transmission_link_report）复用这一份样式；不再每张表各写一套颜色字号。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# 与 frontend/src/utils/excelReport.ts、docs/EXCEL_EXPORT_STANDARD.md 完全一致的视觉常量
C_TITLE_TEXT = "1F3864"
C_SUBTITLE_TEXT = "808080"
C_HEADER_TEXT = "FFFFFF"
C_HEADER_FILL = "2F5496"
C_ZEBRA_FILL = "F2F2F2"
C_ZERO_TEXT = "C0C0C0"
C_POS_TEXT = "006100"
C_NEG_TEXT = "9C0006"
C_THIN = "B4C6E7"
C_MEDIUM = "4472C4"
FONT = "Calibri"
TAB_COLOR = "2F5496"


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _fill(color: str) -> PatternFill:
    return PatternFill("solid", fgColor=color)


def _sheet_name(raw: str) -> str:
    """Excel sheet 名净化：非法字符替换 _、截断 31 字。本报表内部名固定无冲突。"""
    clean = "".join("_" if ch in "*?:\\/[]" else ch for ch in str(raw or "Sheet1"))[:31]
    return clean or "Sheet1"


def write_workbook(path: str | Path, sheets: list[dict[str, Any]], generated_at: str) -> Path:
    """按 UNIFIED_EXCEL_V1 写出多 sheet 工作簿并返回路径。

    每个 sheet 规格：
      name/title（可选，默认 name）/subtitle（可选，默认 Generated: ... | Sheet: name）
      columns: list[str]；rows: list[list[Any]]
      number_formats: {0-based col: '0.00'}（不传：int → #,##0，float → #,##0.00）
      widths: list[float]（可选覆盖自动列宽；自动列宽同规范 min(max(最长+2,10),42)）
      wrap_columns: set[int]（0-based；用于说明文字列，表头始终居中换行）
      auto_filter: bool（默认 True）
    """
    wb = Workbook()
    wb.remove(wb.active)
    used: set[str] = set()
    thin = Side(style="thin", color=C_THIN)
    medium = Side(style="medium", color=C_MEDIUM)
    border_header = Border(left=thin, right=thin, top=thin, bottom=medium)
    border_cell = Border(left=thin, right=thin, top=thin, bottom=thin)

    for spec in sheets:
        name = _sheet_name(spec["name"])
        base = name
        i = 2
        while name in used:
            suffix = f"_{i}"
            name = base[:31 - len(suffix)] + suffix
            i += 1
        used.add(name)
        ws = wb.create_sheet(name)
        ws.sheet_properties.tabColor = TAB_COLOR
        ws.sheet_view.showGridLines = True
        cols = [str(c) for c in spec.get("columns", [])]
        rows = spec.get("rows", [])
        ncol = max(len(cols), 1)
        title = spec.get("title") or name
        subtitle = spec.get("subtitle") or f"Generated: {generated_at}    |    Sheet: {name}"

        # 行 1：标题（Calibri 14 bold #1F3864，横向合并整表，左对齐）
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncol)
        c = ws.cell(1, 1, title)
        c.font = Font(name=FONT, size=14, bold=True, color=C_TITLE_TEXT)
        c.alignment = Alignment(horizontal="left", vertical="center")
        ws.row_dimensions[1].height = 22

        # 行 2：副标题（Calibri 9 #808080）
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=ncol)
        c = ws.cell(2, 1, subtitle)
        c.font = Font(name=FONT, size=9, color=C_SUBTITLE_TEXT)
        c.alignment = Alignment(horizontal="left", vertical="center")
        ws.row_dimensions[2].height = 16

        # 行 3：表头（Calibri 11 bold 白字 / #2F5496 底纹，居中换行，边框）
        header_row = 3
        for j, h in enumerate(cols, 1):
            cell = ws.cell(header_row, j, h)
            cell.font = Font(name=FONT, size=11, bold=True, color=C_HEADER_TEXT)
            cell.fill = _fill(C_HEADER_FILL)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border_header
        ws.row_dimensions[header_row].height = spec.get("header_height", 34)

        number_formats = spec.get("number_formats") or {}
        wrap_cols = set(spec.get("wrap_columns") or ())
        rowh = spec.get("row_height")
        for ri, row in enumerate(rows, start=header_row + 1):
            zebra = (ri % 2 == 0)  # 隔行底纹按工作表绝对行号奇偶判断（偶数 #F2F2F2）
            for ci in range(1, ncol + 1):
                val = row[ci - 1] if ci - 1 < len(row) else None
                cell = ws.cell(ri, ci, val)
                cell.font = Font(name=FONT, size=10)
                cell.fill = _fill(C_ZEBRA_FILL if zebra else "FFFFFF")
                cell.border = border_cell
                if _is_num(val):
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                    fmt = number_formats.get(ci - 1)
                    if fmt is None:
                        fmt = "#,##0" if isinstance(val, int) else "#,##0.00"
                    cell.number_format = fmt
                elif ci - 1 in wrap_cols:
                    cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
                else:
                    cell.alignment = Alignment(horizontal="left", vertical="center")
            if rowh:
                ws.row_dimensions[ri].height = rowh(ri, row) if callable(rowh) else rowh

        # 列宽：用户可覆盖；否则 min(max(最长内容+2,10),42)，最多扫描前 200 行
        widths = spec.get("widths")
        for j in range(1, ncol + 1):
            if widths and j - 1 < len(widths) and widths[j - 1]:
                w = widths[j - 1]
            else:
                w = len(cols[j - 1]) if j - 1 < len(cols) else 0
                for row in rows[:200]:
                    if j - 1 < len(row):
                        v = row[j - 1]
                        if v is not None:
                            # 中文按 2 个宽度估，避免说明/链路列被截
                            txt = str(v)
                            w = max(w, sum(2 if ord(ch) > 127 else 1 for ch in txt))
                w = min(max(w + 2, 10), 42)
            ws.column_dimensions[get_column_letter(j)].width = w

        # 冻结表头下方 + 自动筛选覆盖表头→末行
        ws.freeze_panes = ws.cell(header_row + 1, 1)
        if spec.get("auto_filter", True) and cols:
            last = max(header_row, header_row + len(rows))
            ws.auto_filter.ref = f"A{header_row}:{get_column_letter(ncol)}{last}"

        # 页面：横向、按宽度缩放到 1 页，页边距同规范
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_margins.left = 0.4
        ws.page_margins.right = 0.4
        ws.page_margins.top = 0.5
        ws.page_margins.bottom = 0.5
        ws.page_margins.header = 0.3
        ws.page_margins.footer = 0.3

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out
