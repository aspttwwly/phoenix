"""Phoenix 6-Format Bidirectional Scientific Document Codec (MD / JSON / DOCX / XLSX / PPTX / PDF).

Inbound (`decode_document`):
  Parses `.md`, `.txt`, `.json`, `.docx` (including native Word `<m:oMath>` equations!),
  `.xlsx` / `.csv` (including live Excel formulas + numeric tables), `.pptx`, and `.pdf`
  into a unified canonical representation enriched by `collaboration.math_engine`.

Outbound (`encode_exchange_document`):
  Generates high-fidelity deliverables from a Phoenix Research Exchange packet in all 6 formats:
  - `md`: YAML frontmatter + KaTeX/LaTeX math + GFM tables (ideal for Alibaba Bermuda `shared/`)
  - `json`: Canonical machine-readable schema with `equations[]`, `daily_diff`, `spec`, SHA-256
  - `docx`: Native Word report with editable `<m:oMath>` OMML equations, tables & 300-DPI chart
  - `xlsx`: Multi-sheet Excel workbook with live formulas, equations sheet & native BarChart
  - `pptx`: 16:9 scientific review deck with rendered LaTeX equation images & verification chart
  - `pdf`: Multi-page Chinese-safe PDF with rendered LaTeX formulas, tables & embedded chart
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path
from typing import Any

from .math_engine import (
    M_PREFIX,
    analyze_equation,
    extract_latex_equations,
    latex_to_omml_element,
    omml_element_to_latex,
    render_latex_png_bytes,
    render_verification_chart_png,
)

SUPPORTED_IMPORT_EXTENSIONS = {
    ".md",
    ".markdown",
    ".txt",
    ".py",
    ".log",
    ".json",
    ".html",
    ".htm",
    ".docx",
    ".xlsx",
    ".xlsm",
    ".csv",
    ".pptx",
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
}
SUPPORTED_EXPORT_FORMATS = {"md", "json", "docx", "xlsx", "pptx", "pdf"}

EXPORT_MIME_TYPES: dict[str, str] = {
    "md": "text/markdown; charset=utf-8",
    "json": "application/json; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
}


def _safe_decode_text(raw_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _extract_markdown_tables(md_text: str) -> list[dict[str, Any]]:
    tables: list[dict[str, Any]] = []
    lines = md_text.splitlines()
    i = 0
    while i < len(lines) - 1:
        line = lines[i].strip()
        nxt = lines[i + 1].strip()
        if "|" in line and re.match(r"^\|?[\s:-]+\|[\s|:-]+$", nxt):
            headers = [c.strip() for c in line.strip("|").split("|")]
            rows: list[list[str]] = []
            i += 2
            while i < len(lines) and "|" in lines[i]:
                row_cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if any(row_cells):
                    rows.append(row_cells)
                i += 1
            tables.append({"name": f"Table_{len(tables) + 1}", "headers": headers, "rows": rows[:80]})
            continue
        i += 1
    return tables[:20]


def _tables_to_markdown(tables: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for tbl in tables[:8]:
        headers = tbl.get("headers") or []
        rows = tbl.get("rows") or []
        if not headers and not rows:
            continue
        if not headers and rows:
            headers = [f"Col{j+1}" for j in range(len(rows[0]))]
        parts.append(f"\n### 表格：{tbl.get('name', 'Data')}\n")
        parts.append("| " + " | ".join(str(h).replace("|", "/")[:48] for h in headers) + " |")
        parts.append("| " + " | ".join("---" for _ in headers) + " |")
        for r in rows[:25]:
            padded = list(r) + [""] * max(0, len(headers) - len(r))
            parts.append("| " + " | ".join(str(c).replace("|", "/")[:64] for c in padded[: len(headers)]) + " |")
    return "\n".join(parts)


def _infer_spec_from_kv_tables(tables: list[dict[str, Any]], filename: str) -> list[dict[str, Any]]:
    """Detect simple 2-column metric/parameter tables (e.g. from Excel/Word) and propose a verifiable spec."""
    metrics: dict[str, float] = {}
    for tbl in tables:
        headers = [str(h or "").strip().lower() for h in (tbl.get("headers") or [])]
        rows = tbl.get("rows") or []
        if len(headers) >= 2 and any(k in headers[0] for k in ("metric", "param", "key", "指标", "参数", "字段", "变量")):
            for r in rows:
                if len(r) < 2:
                    continue
                k = str(r[0] or "").strip()
                v_raw = str(r[1] or "").strip().replace(",", "").replace("%", "")
                if not k or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{1,48}", k):
                    continue
                try:
                    metrics[k] = float(v_raw)
                except ValueError:
                    continue
    if len(metrics) >= 2:
        return [
            {
                "name": f"表格参数提取 · {Path(filename).stem[:40]}",
                "hypothesis": f"从上传文档 `{filename}` 的参数/指标表自动提取的量化规格",
                "spec": {"metrics": metrics},
            }
        ]
    return []


# ── INBOUND DECODERS (6 Formats) ─────────────────────────────────────


def _decode_docx(raw_bytes: bytes, filename: str) -> dict[str, Any]:
    from docx import Document

    doc = Document(io.BytesIO(raw_bytes))
    md_lines: list[str] = []
    omml_equations: list[dict[str, Any]] = []
    seen_omml: set[str] = set()

    for para in doc.paragraphs:
        # Walk paragraph XML children in exact order so inline <m:oMath> stays in place
        chunks: list[str] = []
        p_el = para._p
        for child in p_el:
            tag_local = str(child.tag).rsplit("}", 1)[-1]
            if tag_local in {"oMath", "oMathPara"}:
                tex = omml_element_to_latex(child).strip()
                if tex:
                    chunks.append(f" $${tex}$$ " if tag_local == "oMathPara" else f" ${tex}$ ")
                    key = re.sub(r"\s+", "", tex)
                    if key not in seen_omml:
                        seen_omml.add(key)
                        omml_equations.append(
                            analyze_equation(tex, context=(para.text or tex)[:180], source="docx_omml", display=(tag_local == "oMathPara"))
                        )
            else:
                txt = "".join(child.itertext())
                if txt:
                    chunks.append(txt)
        line = "".join(chunks).strip()
        if not line:
            continue
        style_name = str(para.style.name if para.style else "").lower()
        if "heading 1" in style_name or "title" in style_name:
            md_lines.append(f"# {line}")
        elif "heading 2" in style_name:
            md_lines.append(f"## {line}")
        elif "heading 3" in style_name:
            md_lines.append(f"### {line}")
        else:
            md_lines.append(line)

    tables: list[dict[str, Any]] = []
    for t_idx, tbl in enumerate(doc.tables, 1):
        raw_rows = [[cell.text.strip().replace("\n", " ") for cell in row.cells] for row in tbl.rows]
        if not raw_rows:
            continue
        tables.append({"name": f"WordTable_{t_idx}", "headers": raw_rows[0], "rows": raw_rows[1:80]})

    full_text = "\n\n".join(md_lines)
    if tables:
        full_text += "\n" + _tables_to_markdown(tables)

    # Also extract any plain-text LaTeX equations in paragraphs, deduplicated with OMML ones
    text_eqs = extract_latex_equations(full_text, source="docx_text")
    merged_eqs = list(omml_equations)
    for eq in text_eqs:
        key = re.sub(r"\s+", "", eq["latex"])
        if key not in seen_omml:
            seen_omml.add(key)
            merged_eqs.append(eq)

    return {
        "format": "docx",
        "raw_text": full_text,
        "equations": merged_eqs[:40],
        "tables": tables,
        "extra_proposals": _infer_spec_from_kv_tables(tables, filename),
        "stats": {"paragraphs": len(md_lines), "tables": len(tables), "omml_equations": len(omml_equations)},
    }


def _decode_xlsx(raw_bytes: bytes, filename: str) -> dict[str, Any]:
    import openpyxl

    wb_f = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=False)
    wb_v = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)

    tables: list[dict[str, Any]] = []
    excel_formulas: list[dict[str, Any]] = []
    md_parts: list[str] = [f"# Excel 数据与公式导入：{Path(filename).stem}"]

    for sheet_name in wb_f.sheetnames[:12]:
        ws_f = wb_f[sheet_name]
        ws_v = wb_v[sheet_name]
        rows_str: list[list[str]] = []
        for r_idx in range(1, min(ws_f.max_row or 0, 120) + 1):
            row_vals: list[str] = []
            non_empty = False
            for c_idx in range(1, min(ws_f.max_column or 0, 24) + 1):
                raw_cell = ws_f.cell(r_idx, c_idx).value
                val_cell = ws_v.cell(r_idx, c_idx).value
                if isinstance(raw_cell, str) and raw_cell.startswith("="):
                    coord = ws_f.cell(r_idx, c_idx).coordinate
                    excel_formulas.append(
                        {
                            "latex": f"{coord} = {raw_cell[1:]}",
                            "display": False,
                            "relation": "=",
                            "lhs_sympy": coord,
                            "rhs_sympy": raw_cell[1:],
                            "simplified": raw_cell,
                            "variables": sorted(set(re.findall(r"\b[A-Z]{1,3}\d+\b", raw_cell))),
                            "parse_ok": True,
                            "parse_note": f"Excel 工作表 `{sheet_name}` 单元格公式",
                            "complexity": "moderate",
                            "source": f"xlsx:{sheet_name}!{coord}",
                            "context": f"{sheet_name}!{coord} => {val_cell}",
                            "verification": {"status": "SYMBOLIC_ONLY", "detail": f"当前缓存值: {val_cell}"},
                        }
                    )
                display_val = val_cell if val_cell is not None else raw_cell
                s = "" if display_val is None else str(display_val).strip()
                if s:
                    non_empty = True
                row_vals.append(s)
            if non_empty:
                rows_str.append(row_vals)
        if rows_str:
            tables.append({"name": sheet_name, "headers": rows_str[0], "rows": rows_str[1:80]})

    md_parts.append(_tables_to_markdown(tables))
    full_text = "\n\n".join(md_parts)
    text_eqs = extract_latex_equations(full_text, source="xlsx_text")
    all_eqs = (text_eqs + excel_formulas)[:40]

    return {
        "format": "xlsx",
        "raw_text": full_text,
        "equations": all_eqs,
        "tables": tables,
        "extra_proposals": _infer_spec_from_kv_tables(tables, filename),
        "stats": {"sheets": len(wb_f.sheetnames), "tables": len(tables), "excel_formulas": len(excel_formulas)},
    }


def _decode_csv(raw_bytes: bytes, filename: str) -> dict[str, Any]:
    text = _safe_decode_text(raw_bytes)
    reader = csv.reader(io.StringIO(text))
    rows = [r for r in reader if any(c.strip() for c in r)]
    tables = [{"name": Path(filename).stem, "headers": rows[0], "rows": rows[1:100]}] if rows else []
    md = f"# CSV 数据导入：{Path(filename).stem}\n" + _tables_to_markdown(tables)
    return {
        "format": "csv",
        "raw_text": md,
        "equations": extract_latex_equations(text, source="csv"),
        "tables": tables,
        "extra_proposals": _infer_spec_from_kv_tables(tables, filename),
        "stats": {"rows": len(rows), "tables": len(tables)},
    }


def _decode_pptx(raw_bytes: bytes, filename: str) -> dict[str, Any]:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(raw_bytes))
    md_parts: list[str] = [f"# PPT 汇报导入：{Path(filename).stem}"]
    tables: list[dict[str, Any]] = []

    for s_idx, slide in enumerate(prs.slides, 1):
        slide_lines: list[str] = []
        title_txt = ""
        if slide.shapes.title and slide.shapes.title.text:
            title_txt = slide.shapes.title.text.strip()
        md_parts.append(f"## Slide {s_idx}: {title_txt or '无标题'}")
        for shape in slide.shapes:
            if shape.has_text_frame:
                txt = shape.text_frame.text.strip()
                if txt and txt != title_txt:
                    for ln in txt.splitlines():
                        ln_c = ln.strip()
                        if ln_c:
                            slide_lines.append(f"- {ln_c}")
            if shape.has_table:
                tbl = shape.table
                raw_rows = [[c.text.strip().replace("\n", " ") for c in row.cells] for row in tbl.rows]
                if raw_rows:
                    tables.append({"name": f"Slide{s_idx}_Table", "headers": raw_rows[0], "rows": raw_rows[1:50]})
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            note_txt = slide.notes_slide.notes_text_frame.text.strip()
            if note_txt:
                slide_lines.append(f"> 演讲备注：{note_txt}")
        if slide_lines:
            md_parts.append("\n".join(slide_lines))

    if tables:
        md_parts.append(_tables_to_markdown(tables))
    full_text = "\n\n".join(md_parts)
    eqs = extract_latex_equations(full_text, source="pptx")
    return {
        "format": "pptx",
        "raw_text": full_text,
        "equations": eqs,
        "tables": tables,
        "extra_proposals": _infer_spec_from_kv_tables(tables, filename),
        "stats": {"slides": len(prs.slides), "tables": len(tables), "equations": len(eqs)},
    }


def _decode_pdf(raw_bytes: bytes, filename: str) -> dict[str, Any]:
    pages_text: list[str] = []
    tables: list[dict[str, Any]] = []
    page_count = 0

    try:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
            page_count = len(pdf.pages)
            for p_idx, page in enumerate(pdf.pages[:60], 1):
                txt = (page.extract_text() or "").strip()
                if txt:
                    pages_text.append(f"## 第 {p_idx} 页\n{txt}")
                for t_idx, raw_tbl in enumerate(page.extract_tables() or [], 1):
                    clean_rows = [
                        [str(c or "").strip().replace("\n", " ") for c in r]
                        for r in raw_tbl
                        if r and any(str(c or "").strip() for c in r)
                    ]
                    if len(clean_rows) >= 2:
                        tables.append({"name": f"PDF_P{p_idx}_T{t_idx}", "headers": clean_rows[0], "rows": clean_rows[1:60]})
    except Exception:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw_bytes))
        page_count = len(reader.pages)
        for p_idx, page in enumerate(reader.pages[:60], 1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages_text.append(f"## 第 {p_idx} 页\n{txt}")

    full_text = f"# PDF 科研文档导入：{Path(filename).stem}\n\n" + "\n\n".join(pages_text)
    if tables:
        full_text += "\n" + _tables_to_markdown(tables)
    eqs = extract_latex_equations(full_text, source="pdf")
    return {
        "format": "pdf",
        "raw_text": full_text,
        "equations": eqs,
        "tables": tables,
        "extra_proposals": _infer_spec_from_kv_tables(tables, filename),
        "stats": {"pages": page_count, "tables": len(tables), "equations": len(eqs)},
    }


def _decode_html(raw_bytes: bytes, filename: str) -> dict[str, Any]:
    """Decode an HTML page (including saved Alibaba Bermuda consensus/report pages) into structured text & tables."""
    from html.parser import HTMLParser

    html_src = _safe_decode_text(raw_bytes)

    class _StructuredHTMLParser(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self._skip_depth = 0
            self.blocks: list[str] = []
            self._cur: list[str] = []
            self._heading_level = 0
            self._in_li = False
            self.tables: list[dict[str, Any]] = []
            self._in_table = False
            self._cur_rows: list[list[str]] = []
            self._cur_row: list[str] = []
            self._in_cell = False
            self._cur_cell: list[str] = []

        def _flush_block(self) -> None:
            txt = " ".join("".join(self._cur).split()).strip()
            self._cur = []
            if not txt:
                return
            if self._heading_level > 0:
                self.blocks.append(f"{'#' * min(4, self._heading_level)} {txt}")
            elif self._in_li:
                self.blocks.append(f"- {txt}")
            else:
                self.blocks.append(txt)

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            t = tag.lower()
            if t in {"script", "style", "noscript", "svg", "template"}:
                self._skip_depth += 1
                return
            if self._skip_depth > 0:
                return
            if t == "table":
                self._flush_block()
                self._in_table = True
                self._cur_rows = []
            elif self._in_table and t == "tr":
                self._cur_row = []
            elif self._in_table and t in {"td", "th"}:
                self._in_cell = True
                self._cur_cell = []
            elif t in {"h1", "h2", "h3", "h4"}:
                self._flush_block()
                self._heading_level = int(t[1])
            elif t == "li":
                self._flush_block()
                self._in_li = True
            elif t in {"p", "div", "section", "article", "header", "footer", "blockquote", "pre", "tr"}:
                self._flush_block()
            elif t == "br":
                if self._in_cell:
                    self._cur_cell.append(" ")
                else:
                    self._flush_block()

        def handle_endtag(self, tag: str) -> None:
            t = tag.lower()
            if t in {"script", "style", "noscript", "svg", "template"}:
                self._skip_depth = max(0, self._skip_depth - 1)
                return
            if self._skip_depth > 0:
                return
            if self._in_table and t in {"td", "th"}:
                self._cur_row.append(" ".join("".join(self._cur_cell).split()).strip())
                self._cur_cell = []
                self._in_cell = False
            elif self._in_table and t == "tr":
                if any(self._cur_row):
                    self._cur_rows.append(self._cur_row)
                self._cur_row = []
            elif t == "table" and self._in_table:
                if len(self._cur_rows) >= 2:
                    self.tables.append(
                        {
                            "name": f"HTML_Table_{len(self.tables) + 1}",
                            "headers": self._cur_rows[0],
                            "rows": self._cur_rows[1:80],
                        }
                    )
                self._in_table = False
                self._cur_rows = []
            elif t in {"h1", "h2", "h3", "h4"}:
                self._flush_block()
                self._heading_level = 0
            elif t == "li":
                self._flush_block()
                self._in_li = False
            elif t in {"p", "div", "section", "article", "blockquote", "pre"}:
                self._flush_block()

        def handle_data(self, data: str) -> None:
            if self._skip_depth > 0 or not data:
                return
            if self._in_cell:
                self._cur_cell.append(data)
            else:
                self._cur.append(data)

    parser = _StructuredHTMLParser()
    parser.feed(html_src)
    parser._flush_block()

    # Keep KaTeX annotation LaTeX if present in exported web pages
    annotations = [m.strip() for m in re.findall(r"<annotation[^>]*encoding=[\"']application/x-tex[\"'][^>]*>(.*?)</annotation>", html_src, flags=re.DOTALL | re.IGNORECASE) if m.strip()]
    full_text = "\n\n".join(parser.blocks)
    if parser.tables:
        full_text += "\n" + _tables_to_markdown(parser.tables)

    eqs = extract_latex_equations(full_text, source="html")
    seen_eq = {re.sub(r"\s+", "", str(e.get("latex") or "")) for e in eqs}
    for tex in annotations[:25]:
        k = re.sub(r"\s+", "", tex)
        if k and k not in seen_eq:
            seen_eq.add(k)
            eqs.append(analyze_equation(tex, source="html_katex_annotation"))

    return {
        "format": "html",
        "raw_text": full_text or Path(filename).stem,
        "equations": eqs[:40],
        "tables": parser.tables[:20],
        "extra_proposals": _infer_spec_from_kv_tables(parser.tables, filename),
        "stats": {"blocks": len(parser.blocks), "tables": len(parser.tables), "equations": len(eqs)},
    }


def _clean_ocr_text(raw: str) -> str:
    """Clean Windows zh-Hans OCR output (removes artificial spaces inserted between adjacent CJK glyphs)."""
    lines: list[str] = []
    for ln in str(raw or "").replace("\r\n", "\n").splitlines():
        s = ln.strip()
        if not s:
            continue
        # Collapse single spaces between adjacent CJK characters & CJK punctuation
        for _ in range(3):
            s = re.sub(r"(?<=[\u4e00-\u9fff，。；：、（）《》【】？！·])\s+(?=[\u4e00-\u9fff，。；：、（）《》【】？！·])", "", s)
        s = re.sub(r"\s{2,}", " ", s)
        lines.append(s)
    return "\n".join(lines).strip()


def _run_windows_native_ocr(img_bytes: bytes, suffix: str = ".png") -> tuple[str, str]:
    """Run local offline Windows WinRT OCR (`Windows.Media.Ocr.OcrEngine`) via Windows PowerShell 5.1.

    Returns (ocr_text, engine_status). Never raises; falls back gracefully on non-Windows or timeout.
    """
    import base64
    import os
    import subprocess
    import tempfile

    if os.name != "nt":
        return "", "unavailable_non_windows"

    safe_ext = suffix if suffix in {".png", ".jpg", ".jpeg", ".bmp"} else ".png"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="phoenix_ocr_", suffix=safe_ext, delete=False) as tf:
            tf.write(img_bytes)
            tmp_path = Path(tf.name)

        path_literal = str(tmp_path).replace("'", "''")
        ps_script = (
            "$ProgressPreference = 'SilentlyContinue'\n"
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
            "Add-Type -AssemblyName System.Runtime.WindowsRuntime\n"
            "$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]\n"
            "$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]\n"
            "$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]\n"
            "$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]\n"
            "function Await($WinRtTask, $ResultType) {\n"
            "  $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)\n"
            "  $netTask = $asTask.Invoke($null, @($WinRtTask))\n"
            "  $netTask.Wait(-1) | Out-Null\n"
            "  $netTask.Result\n"
            "}\n"
            f"$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{path_literal}')) ([Windows.Storage.StorageFile])\n"
            "$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])\n"
            "$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])\n"
            "$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])\n"
            "$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()\n"
            "if ($null -eq $engine) { exit 2 }\n"
            "$res = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])\n"
            "($res.Lines | ForEach-Object { $_.Text }) -join \"`n\"\n"
        )
        encoded = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True,
            timeout=18,
        )
        if proc.returncode == 0:
            raw_out = proc.stdout.decode("utf-8", errors="replace")
            return _clean_ocr_text(raw_out), "windows_winrt_ocr"
        return "", f"windows_ocr_rc_{proc.returncode}"
    except Exception:
        return "", "ocr_fallback_metadata_only"
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _decode_image(raw_bytes: bytes, filename: str) -> dict[str, Any]:
    """Decode JPG/PNG screenshots (e.g., Bermuda Consensus Pool cards) with PIL metadata + offline Windows OCR."""
    ext = Path(filename or "image.png").suffix.lower()
    fmt = "jpg" if ext in {".jpg", ".jpeg"} else "png"
    width = 0
    height = 0
    mode = ""
    ocr_bytes = raw_bytes
    ocr_ext = ".jpg" if fmt == "jpg" else ".png"

    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw_bytes)) as im:
            width, height = im.size
            mode = str(im.mode or "")
            # Upscale small screenshots gently so Windows OCR reads fine math/Chinese crisply
            if max(width, height) > 0 and max(width, height) < 1200:
                scale = min(2.0, 1400.0 / max(width, height))
                im_up = im.convert("RGB").resize((int(width * scale), int(height * scale)))
                buf = io.BytesIO()
                im_up.save(buf, format="PNG")
                ocr_bytes = buf.getvalue()
                ocr_ext = ".png"
    except Exception:
        pass

    ocr_text, ocr_engine = _run_windows_native_ocr(ocr_bytes, suffix=ocr_ext)
    if ocr_text:
        full_text = ocr_text
    else:
        full_text = (
            f"# 图片共识截图导入：{Path(filename).stem}\n\n"
            f"- 文件：`{filename}`（{fmt.upper()} · {width}×{height} px · OCR 状态 `{ocr_engine}`）\n"
            f"- 提示：图片已留底，可在共识卡片中补充或校对文字摘要与公式。"
        )
    eqs = extract_latex_equations(full_text, source=f"image_ocr_{fmt}")
    return {
        "format": fmt,
        "raw_text": full_text,
        "equations": eqs[:30],
        "tables": [],
        "extra_proposals": [],
        "image_meta": {
            "width": width,
            "height": height,
            "mode": mode,
            "ocr_engine": ocr_engine,
            "ocr_chars": len(ocr_text),
        },
        "stats": {
            "width": width,
            "height": height,
            "ocr_chars": len(ocr_text),
            "ocr_engine": ocr_engine,
            "equations": len(eqs),
        },
    }


def decode_document(raw_bytes: bytes, filename: str) -> dict[str, Any]:
    """Decode any supported file format (MD/HTML/JSON/DOCX/XLSX/CSV/PPTX/PDF/JPG/PNG) into text, tables, and math equations."""
    ext = Path(filename or "document.md").suffix.lower()
    sha = hashlib.sha256(raw_bytes).hexdigest()

    if ext == ".docx":
        decoded = _decode_docx(raw_bytes, filename)
    elif ext in {".html", ".htm"}:
        decoded = _decode_html(raw_bytes, filename)
    elif ext in {".jpg", ".jpeg", ".png"}:
        decoded = _decode_image(raw_bytes, filename)
    elif ext in {".xlsx", ".xlsm"}:
        decoded = _decode_xlsx(raw_bytes, filename)
    elif ext == ".csv":
        decoded = _decode_csv(raw_bytes, filename)
    elif ext == ".pptx":
        decoded = _decode_pptx(raw_bytes, filename)
    elif ext == ".pdf":
        decoded = _decode_pdf(raw_bytes, filename)
    elif ext == ".json":
        text = _safe_decode_text(raw_bytes)
        eqs = extract_latex_equations(text, source="json")
        try:
            obj = json.loads(text)
            if isinstance(obj, dict) and isinstance(obj.get("equations"), list):
                for item in obj["equations"]:
                    if isinstance(item, dict) and item.get("latex"):
                        eqs.append(analyze_equation(str(item["latex"]), source="json_field"))
        except ValueError:
            pass
        decoded = {
            "format": "json",
            "raw_text": text,
            "equations": eqs[:40],
            "tables": [],
            "extra_proposals": [],
            "stats": {"bytes": len(raw_bytes), "equations": len(eqs)},
        }
    else:
        text = _safe_decode_text(raw_bytes)
        tables = _extract_markdown_tables(text)
        eqs = extract_latex_equations(text, source="code" if ext == ".py" else "markdown")
        fmt_tag = "py" if ext == ".py" else ("txt" if ext in {".txt", ".log"} else "md")
        decoded = {
            "format": fmt_tag,
            "raw_text": text,
            "equations": eqs,
            "tables": tables,
            "extra_proposals": _infer_spec_from_kv_tables(tables, filename),
            "stats": {"chars": len(text), "tables": len(tables), "equations": len(eqs)},
        }

    decoded["filename"] = filename
    decoded["file_sha256"] = sha
    decoded["size_bytes"] = len(raw_bytes)
    return decoded


# ── OUTBOUND ENCODERS (6 Formats) ────────────────────────────────────


def _extract_packet_views(export_packet: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    jp = export_packet.get("json_packet") or {}
    quest_meta = jp.get("quest") or jp.get("project") or {}
    invariants = jp.get("hard_invariants") or {
        "objective": (jp.get("project") or {}).get("objective"),
        "hard_constraints": (jp.get("project") or {}).get("hard_constraints") or [],
        "acceptance_criteria": (jp.get("project") or {}).get("acceptance_criteria") or [],
    }
    focus = jp.get("focus_candidate") or jp.get("focus_node") or {}
    if focus and "evaluation" not in focus and focus.get("metrics"):
        focus = {**focus, "evaluation": {"metrics": focus.get("metrics") or {}, "summary": ""}}
    return quest_meta, invariants, focus


def _collect_chart_rows(export_packet: dict[str, Any]) -> list[dict[str, Any]]:
    _, invariants, cand = _extract_packet_views(export_packet)
    ev = cand.get("evaluation") or {}
    rows: list[dict[str, Any]] = []
    # 1) Prefer numeric evaluation metrics
    m = ev.get("metrics") or {}
    for k, v in list(m.items())[:8]:
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            rows.append({"label": str(k), "value": float(v), "passed": float(v) >= 0})
    if rows:
        return rows
    # 2) Fallback: checkpoint counts
    cps = export_packet.get("ledger") or []
    if cps:
        by_state: dict[str, int] = {}
        for c in cps:
            st = str(c.get("verdict_state") or "PENDING")
            by_state[st] = by_state.get(st, 0) + 1
        return [{"label": k, "value": float(v), "passed": k == "CONFIRMED"} for k, v in by_state.items()]
    return [{"label": "Hard Constraints", "value": float(len(invariants.get("hard_constraints") or [])), "passed": True}]


def _encode_docx(export_packet: dict[str, Any], stem: str) -> tuple[bytes, str]:
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor

    jp = export_packet.get("json_packet") or {}
    day_num = int(export_packet.get("day_number") or 1)
    quest_meta, invariants, focus = _extract_packet_views(export_packet)
    equations = export_packet.get("equations") or []
    daily_diff = export_packet.get("daily_diff") or {}
    questions = jp.get("questions_for_forward_platform") or []

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Microsoft YaHei"
    normal.font.size = Pt(10.5)

    h = doc.add_heading(f"Phoenix × 百慕大 日频互证简报（Day {day_num}）", level=0)
    for run in h.runs:
        run.font.color.rgb = RGBColor(0x02, 0x64, 0x99)

    p_meta = doc.add_paragraph()
    p_meta.add_run(f"项目：{quest_meta.get('title', '—')}\n").bold = True
    p_meta.add_run(
        f"领域：{quest_meta.get('domain', '—')}  |  验真引擎：{quest_meta.get('verifier_id', '—')}  |  "
        f"SHA-256：{(export_packet.get('content_sha256') or '')[:16]}"
    )

    doc.add_heading("1. 研究目标与不可妥协硬边界（Hard Invariants）", level=1)
    doc.add_paragraph(str(invariants.get("objective") or "—"))
    for hc in invariants.get("hard_constraints") or []:
        doc.add_paragraph(str(hc), style="List Bullet")

    if focus:
        doc.add_heading(f"2. 焦点节点逆向验真：{focus.get('name', '—')}", level=1)
        ev = focus.get("evaluation") or {}
        doc.add_paragraph(f"判定：{focus.get('verdict', 'PENDING')}（Score {focus.get('score', 0)}） · {ev.get('summary', '')}")
        gates = ev.get("gates") or []
        if gates:
            tbl = doc.add_table(rows=1, cols=4)
            tbl.style = "Table Grid"
            for i, txt in enumerate(("核验项", "结果", "实测值", "硬边界门槛")):
                tbl.rows[0].cells[i].text = txt
            for g in gates[:12]:
                row = tbl.add_row().cells
                row[0].text = str(g.get("name") or g.get("label") or g.get("id") or "")
                passed = g.get("passed") is True or str(g.get("status", "")).lower() == "pass"
                row[1].text = "PASS" if passed else "FAIL"
                row[2].text = str(g.get("actual") or g.get("detail") or "—")
                row[3].text = str(g.get("threshold") or "—")

    # Embed 300-DPI Verification Chart
    chart_png = render_verification_chart_png(f"Day {day_num} 逆向验真指标概览", _collect_chart_rows(export_packet))
    if chart_png:
        doc.add_picture(io.BytesIO(chart_png), width=Inches(5.8))

    # Native Editable Word OMML Equations (<m:oMath>)
    if equations:
        doc.add_heading("3. 核心数学表达式与 SymPy 符号审计（Word 原生可编辑公式）", level=1)
        for idx, eq in enumerate(equations[:15], 1):
            p_eq = doc.add_paragraph()
            p_eq.add_run(f"({idx}) ").bold = True
            p_eq._p.append(latex_to_omml_element(eq.get("latex") or ""))
            ver = eq.get("verification") or {}
            v_list = ", ".join(eq.get("variables") or [])
            p_note = doc.add_paragraph()
            run_n = p_note.add_run(f"    变量: [{v_list or '—'}]  |  审计状态: {ver.get('status', 'SYMBOLIC_ONLY')} · {ver.get('detail', eq.get('parse_note', ''))}")
            run_n.font.size = Pt(9)
            run_n.font.color.rgb = RGBColor(0x47, 0x55, 0x69)

    if daily_diff and (daily_diff.get("summary") or daily_diff.get("drift_alerts")):
        doc.add_heading(f"4. 跨日差分（Day {max(1, day_num - 1)} → Day {day_num}）", level=1)
        if daily_diff.get("summary"):
            doc.add_paragraph(str(daily_diff["summary"]))
        for alert in daily_diff.get("drift_alerts") or []:
            doc.add_paragraph(f"[口径漂移预警] {alert.get('message', '')}", style="List Bullet")

    doc.add_heading(f"5. 明日（Day {day_num + 1}）发往百慕大 shared/ 的优先攻坚清单", level=1)
    for idx, q_txt in enumerate(questions[:8], 1):
        doc.add_paragraph(f"{idx}. {q_txt}")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue(), f"{stem}.docx"


def _encode_xlsx(export_packet: dict[str, Any], stem: str) -> tuple[bytes, str]:
    import openpyxl
    from openpyxl.chart import BarChart, Reference
    from openpyxl.styles import Alignment, Font, PatternFill

    jp = export_packet.get("json_packet") or {}
    day_num = int(export_packet.get("day_number") or 1)
    quest_meta, invariants, focus = _extract_packet_views(export_packet)
    equations = export_packet.get("equations") or []
    ledger = export_packet.get("ledger") or []

    wb = openpyxl.Workbook()
    hdr_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    hdr_font = Font(color="FFFFFF", bold=True, size=10.5)

    def _style_header(ws, row_idx: int, ncols: int) -> None:
        for c in range(1, ncols + 1):
            cell = ws.cell(row_idx, c)
            cell.fill = hdr_fill
            cell.font = hdr_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

    # Sheet 1: Daily_Summary
    ws1 = wb.active
    ws1.title = "1_Daily_Summary"
    ws1.append(["字段", "内容"])
    _style_header(ws1, 1, 2)
    summary_rows = [
        ("协议版本", jp.get("schema", "phoenix-research-exchange/v1")),
        ("交接轮次", f"Day {day_num}"),
        ("项目名称", quest_meta.get("title", "")),
        ("研究领域 / 验真引擎", f"{quest_meta.get('domain', '')} / {quest_meta.get('verifier_id', '')}"),
        ("核心目标", invariants.get("objective", "")),
        ("焦点候选", focus.get("name", "项目全景")),
        ("逆向裁决", f"{focus.get('verdict', '—')} (Score {focus.get('score', '—')})"),
        ("内容指纹 SHA-256", export_packet.get("content_sha256", "")),
    ]
    for idx, hc in enumerate(invariants.get("hard_constraints") or [], 1):
        summary_rows.append((f"硬约束 #{idx}", hc))
    for k, v in summary_rows:
        ws1.append([k, str(v)])
    ws1.column_dimensions["A"].width = 24
    ws1.column_dimensions["B"].width = 78

    # Sheet 2: Metrics_and_Gates (with live Excel formulas & BarChart)
    ws2 = wb.create_sheet("2_Metrics_and_Gates")
    ws2.append(["指标 / 门禁", "实测值", "硬边界门槛", "达标标记 (1=PASS)"])
    _style_header(ws2, 1, 4)
    ev = focus.get("evaluation") or {}
    row_cursor = 2
    for k, v in (ev.get("metrics") or {}).items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            ws2.append([str(k), float(v), "—", 1 if float(v) >= 0 else 0])
            row_cursor += 1
    for g in (ev.get("gates") or []):
        passed = 1 if (g.get("passed") is True or str(g.get("status", "")).lower() == "pass") else 0
        ws2.append([str(g.get("name") or g.get("label") or g.get("id") or ""), str(g.get("actual") or "—"), str(g.get("threshold") or "—"), passed])
        row_cursor += 1
    if row_cursor == 2:
        ws2.append(["Hard Constraints Count", len(invariants.get("hard_constraints") or []), ">=1", 1])
        row_cursor += 1
    # Add live Excel summary formulas
    ws2.append(["汇总：通过项数", f"=SUM(D2:D{row_cursor - 1})", "通过率", f"=IF(COUNTA(D2:D{row_cursor - 1})>0, SUM(D2:D{row_cursor - 1})/COUNTA(D2:D{row_cursor - 1}), 0)"])
    ws2.column_dimensions["A"].width = 30
    ws2.column_dimensions["B"].width = 18
    ws2.column_dimensions["C"].width = 22
    ws2.column_dimensions["D"].width = 20

    # Add native Excel BarChart for numeric metrics if >= 2 numeric rows
    num_rows = sum(1 for r in range(2, row_cursor) if isinstance(ws2.cell(r, 2).value, (int, float)))
    if num_rows >= 1:
        chart = BarChart()
        chart.title = f"Day {day_num} Metrics Overview"
        data_ref = Reference(ws2, min_col=2, min_row=1, max_row=1 + num_rows)
        cats_ref = Reference(ws2, min_col=1, min_row=2, max_row=1 + num_rows)
        chart.add_data(data_ref, titles_from_data=True)
        chart.set_categories(cats_ref)
        chart.width = 14
        chart.height = 8
        ws2.add_chart(chart, "F2")

    # Sheet 3: Equations_SymPy
    ws3 = wb.create_sheet("3_Equations_SymPy")
    ws3.append(["编号", "LaTeX 公式", "关系", "SymPy 化简", "识别变量", "审计状态", "审计说明"])
    _style_header(ws3, 1, 7)
    for idx, eq in enumerate(equations[:40], 1):
        ver = eq.get("verification") or {}
        ws3.append([
            eq.get("eq_id", f"eq_{idx:02d}"),
            eq.get("latex", ""),
            eq.get("relation", ""),
            eq.get("simplified", ""),
            ", ".join(eq.get("variables") or []),
            ver.get("status", "SYMBOLIC_ONLY"),
            ver.get("detail", eq.get("parse_note", "")),
        ])
    for col, w in (("A", 14), ("B", 42), ("C", 8), ("D", 32), ("E", 24), ("F", 22), ("G", 44)):
        ws3.column_dimensions[col].width = w

    # Sheet 4: Exchange_Ledger
    ws4 = wb.create_sheet("4_Exchange_Ledger")
    ws4.append(["Day", "方向", "来源", "目标", "四态裁决", "标题", "SHA-256", "时间"])
    _style_header(ws4, 1, 8)
    for cp in ledger[:80]:
        ws4.append([
            f"Day {cp.get('day_number', 1)}",
            cp.get("direction", ""),
            cp.get("source_platform", ""),
            cp.get("target_platform", ""),
            cp.get("verdict_state", ""),
            cp.get("title", ""),
            (cp.get("content_sha256") or "")[:12],
            cp.get("created_at", ""),
        ])
    for col, w in (("A", 10), ("B", 22), ("C", 20), ("D", 20), ("E", 22), ("F", 38), ("G", 15), ("H", 24)):
        ws4.column_dimensions[col].width = w

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), f"{stem}.xlsx"


def _encode_pptx(export_packet: dict[str, Any], stem: str) -> tuple[bytes, str]:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt

    jp = export_packet.get("json_packet") or {}
    day_num = int(export_packet.get("day_number") or 1)
    quest_meta, invariants, focus = _extract_packet_views(export_packet)
    equations = export_packet.get("equations") or []
    daily_diff = export_packet.get("daily_diff") or {}
    questions = jp.get("questions_for_forward_platform") or []

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank_layout = prs.slide_layouts[6]

    def _add_slide_header(slide, kicker: str, title: str) -> None:
        tb = slide.shapes.add_textbox(Inches(0.65), Inches(0.4), Inches(12.0), Inches(1.0))
        tf = tb.text_frame
        tf.word_wrap = True
        p0 = tf.paragraphs[0]
        r0 = p0.add_run()
        r0.text = kicker
        r0.font.size = Pt(11)
        r0.font.bold = True
        r0.font.color.rgb = RGBColor(0x02, 0x84, 0xC7)
        p1 = tf.add_paragraph()
        r1 = p1.add_run()
        r1.text = title
        r1.font.size = Pt(24)
        r1.font.bold = True
        r1.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)

    # Slide 1: Cover
    s1 = prs.slides.add_slide(blank_layout)
    bg1 = s1.background.fill
    bg1.solid()
    bg1.fore_color.rgb = RGBColor(0x0B, 0x12, 0x20)
    tb1 = s1.shapes.add_textbox(Inches(0.9), Inches(1.9), Inches(11.5), Inches(3.8))
    tf1 = tb1.text_frame
    tf1.word_wrap = True
    p = tf1.paragraphs[0]
    r = p.add_run()
    r.text = f"PHOENIX × ALIBABA BERMUDA · DAY {day_num} RELAY BRIEF"
    r.font.size = Pt(14)
    r.font.bold = True
    r.font.color.rgb = RGBColor(0x38, 0xBD, 0xF8)
    p2 = tf1.add_paragraph()
    p2.space_before = Pt(16)
    r2 = p2.add_run()
    r2.text = str(quest_meta.get("title") or "Phoenix 逆向科研互证阶段汇报")
    r2.font.size = Pt(34)
    r2.font.bold = True
    r2.font.color.rgb = RGBColor(0xF8, 0xFA, 0xFC)
    p3 = tf1.add_paragraph()
    p3.space_before = Pt(18)
    r3 = p3.add_run()
    r3.text = (
        f"领域：{quest_meta.get('domain', '—')}  |  验真器：{quest_meta.get('verifier_id', '—')}  |  "
        f"焦点裁决：{focus.get('verdict', 'PENDING')}  |  SHA {(export_packet.get('content_sha256') or '')[:12]}"
    )
    r3.font.size = Pt(14)
    r3.font.color.rgb = RGBColor(0x9F, 0xB0, 0xC8)

    # Slide 2: Hard Constraints + Verification Chart
    s2 = prs.slides.add_slide(blank_layout)
    _add_slide_header(s2, f"DAY {day_num} · TARGET LOCK & INVERSE VERIFICATION", "硬边界约束与逆向实证概览")
    tb2 = s2.shapes.add_textbox(Inches(0.65), Inches(1.55), Inches(5.6), Inches(5.2))
    tf2 = tb2.text_frame
    tf2.word_wrap = True
    p = tf2.paragraphs[0]
    r = p.add_run()
    r.text = "不可妥协硬边界"
    r.font.size = Pt(15)
    r.font.bold = True
    for hc in (invariants.get("hard_constraints") or [])[:6]:
        ph = tf2.add_paragraph()
        ph.space_before = Pt(6)
        rh = ph.add_run()
        rh.text = f"• {hc}"
        rh.font.size = Pt(12.5)
    chart_png = render_verification_chart_png(f"Day {day_num} 逆向验真指标", _collect_chart_rows(export_packet))
    if chart_png:
        s2.shapes.add_picture(io.BytesIO(chart_png), Inches(6.55), Inches(1.6), width=Inches(6.1))

    # Slide 3: Mathematical Equations & SymPy Audit (High-DPI rendered formulas!)
    s3 = prs.slides.add_slide(blank_layout)
    _add_slide_header(s3, f"DAY {day_num} · SYMBOLIC MATH AUDIT", "核心数学表达式与边界反例校验")
    if equations:
        top_in = 1.55
        for idx, eq in enumerate(equations[:4], 1):
            eq_png = render_latex_png_bytes(eq.get("latex") or "", fontsize=15, dpi=220, dark=False)
            if eq_png:
                s3.shapes.add_picture(io.BytesIO(eq_png), Inches(0.75), Inches(top_in), height=Inches(0.78))
            tb_n = s3.shapes.add_textbox(Inches(6.6), Inches(top_in), Inches(6.1), Inches(1.1))
            tf_n = tb_n.text_frame
            tf_n.word_wrap = True
            pn = tf_n.paragraphs[0]
            rn = pn.add_run()
            ver = eq.get("verification") or {}
            rn.text = f"[{ver.get('status', 'SYMBOLIC_ONLY')}] $${eq.get('latex', '')}$$\n变量: {', '.join(eq.get('variables') or []) or '—'} · {ver.get('detail', eq.get('parse_note', ''))}"
            rn.font.size = Pt(11.5)
            top_in += 1.38
    else:
        tb3 = s3.shapes.add_textbox(Inches(0.75), Inches(2.0), Inches(11.5), Inches(1.5))
        tb3.text_frame.paragraphs[0].text = "本轮尚未附带结构化数学表达式，导入含 LaTeX / Word OMML 公式的百慕大报告后将自动在此渲染并执行符号审计。"

    # Slide 4: Daily Diff & Next-Day Steering
    s4 = prs.slides.add_slide(blank_layout)
    _add_slide_header(s4, f"DAY {day_num} → DAY {day_num + 1} STEERING", f"跨日差分与明日百慕大（Day {day_num + 1}）推进指令")
    tb4 = s4.shapes.add_textbox(Inches(0.65), Inches(1.6), Inches(11.8), Inches(5.3))
    tf4 = tb4.text_frame
    tf4.word_wrap = True
    p_d = tf4.paragraphs[0]
    r_d = p_d.add_run()
    r_d.text = str(daily_diff.get("summary") or f"Day {day_num} 阶段总结已冻结，以下为次日 100 万 Token 最高杠杆攻坚问题：")
    r_d.font.size = Pt(14)
    r_d.font.bold = True
    for alert in (daily_diff.get("drift_alerts") or [])[:3]:
        pa = tf4.add_paragraph()
        pa.space_before = Pt(8)
        ra = pa.add_run()
        ra.text = f"⚠ [符号口径漂移] {alert.get('message', '')}"
        ra.font.size = Pt(12.5)
        ra.font.color.rgb = RGBColor(0xE1, 0x1D, 0x48)
    for idx, q_txt in enumerate(questions[:6], 1):
        pq = tf4.add_paragraph()
        pq.space_before = Pt(10)
        rq = pq.add_run()
        rq.text = f"{idx}. {q_txt}"
        rq.font.size = Pt(13.5)

    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue(), f"{stem}.pptx"


def _register_chinese_pdf_font() -> str:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    font_name = "PhoenixCJK"
    if font_name in pdfmetrics.getRegisteredFontNames():
        return font_name
    for cand_path in (
        Path(r"C:\Windows\Fonts\simhei.ttf"),
        Path(r"C:\Windows\Fonts\msyh.ttc"),
        Path(r"C:\Windows\Fonts\simsun.ttc"),
    ):
        if cand_path.is_file():
            try:
                if cand_path.suffix.lower() == ".ttc":
                    pdfmetrics.registerFont(TTFont(font_name, str(cand_path), subfontIndex=0))
                else:
                    pdfmetrics.registerFont(TTFont(font_name, str(cand_path)))
                return font_name
            except Exception:
                continue
    return "Helvetica"


def _encode_pdf(export_packet: dict[str, Any], stem: str) -> tuple[bytes, str]:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    jp = export_packet.get("json_packet") or {}
    day_num = int(export_packet.get("day_number") or 1)
    quest_meta, invariants, focus = _extract_packet_views(export_packet)
    equations = export_packet.get("equations") or []
    daily_diff = export_packet.get("daily_diff") or {}
    questions = jp.get("questions_for_forward_platform") or []

    cjk_font = _register_chinese_pdf_font()
    styles = getSampleStyleSheet()
    s_title = ParagraphStyle("PhTitle", parent=styles["Title"], fontName=cjk_font, fontSize=17, leading=22, textColor=colors.HexColor("#026499"))
    s_h2 = ParagraphStyle("PhH2", parent=styles["Heading2"], fontName=cjk_font, fontSize=12.5, leading=17, spaceBefore=10, spaceAfter=4, textColor=colors.HexColor("#0f172a"))
    s_body = ParagraphStyle("PhBody", parent=styles["Normal"], fontName=cjk_font, fontSize=9.5, leading=14.5, textColor=colors.HexColor("#1e293b"))
    s_small = ParagraphStyle("PhSmall", parent=styles["Normal"], fontName=cjk_font, fontSize=8.5, leading=12.5, textColor=colors.HexColor("#475569"))

    def _esc(val: Any) -> str:
        return str(val or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=15 * mm, bottomMargin=15 * mm)
    story: list[Any] = []

    story.append(Paragraph(_esc(f"Phoenix × 阿里百慕大 日频互证报告（Day {day_num}）"), s_title))
    story.append(Paragraph(_esc(f"项目：{quest_meta.get('title', '—')} | 领域：{quest_meta.get('domain', '—')} | 验真器：{quest_meta.get('verifier_id', '—')} | SHA {(export_packet.get('content_sha256') or '')[:14]}"), s_small))
    story.append(Spacer(1, 5 * mm))

    story.append(Paragraph("1. 目标锁定与不可妥协硬边界", s_h2))
    story.append(Paragraph(_esc(invariants.get("objective") or "—"), s_body))
    for hc in (invariants.get("hard_constraints") or [])[:8]:
        story.append(Paragraph(_esc(f"• {hc}"), s_body))

    if focus:
        ev = focus.get("evaluation") or {}
        story.append(Paragraph(_esc(f"2. 焦点节点逆向验真：{focus.get('name', '—')} [{focus.get('verdict', 'PENDING')}]"), s_h2))
        story.append(Paragraph(_esc(ev.get("summary") or "—"), s_body))
        gates = ev.get("gates") or []
        if gates:
            tdata = [["核验项", "结论", "实测值", "门槛"]]
            for g in gates[:10]:
                passed = g.get("passed") is True or str(g.get("status", "")).lower() == "pass"
                tdata.append([
                    _esc(g.get("name") or g.get("label") or g.get("id") or "")[:28],
                    "PASS" if passed else "FAIL",
                    _esc(g.get("actual") or g.get("detail") or "—")[:26],
                    _esc(g.get("threshold") or "—")[:22],
                ])
            t = Table(tdata, colWidths=[52 * mm, 18 * mm, 54 * mm, 46 * mm])
            t.setStyle(
                TableStyle(
                    [
                        ("FONTNAME", (0, 0), (-1, -1), cjk_font),
                        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
                        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ]
                )
            )
            story.append(Spacer(1, 3 * mm))
            story.append(t)

    chart_png = render_verification_chart_png(f"Day {day_num} 逆向验真指标概览", _collect_chart_rows(export_packet))
    if chart_png:
        story.append(Spacer(1, 4 * mm))
        story.append(RLImage(io.BytesIO(chart_png), width=152 * mm, height=62 * mm, kind="proportional"))

    if equations:
        story.append(Paragraph("3. 复杂数学表达式与 SymPy 符号审计", s_h2))
        for idx, eq in enumerate(equations[:10], 1):
            eq_png = render_latex_png_bytes(eq.get("latex") or "", fontsize=14, dpi=220, dark=False)
            if eq_png:
                story.append(RLImage(io.BytesIO(eq_png), width=135 * mm, height=22 * mm, kind="proportional"))
            ver = eq.get("verification") or {}
            story.append(
                Paragraph(
                    _esc(f"({idx}) $${eq.get('latex', '')}$$ | 变量: [{', '.join(eq.get('variables') or []) or '—'}] | 状态: {ver.get('status', 'SYMBOLIC_ONLY')} · {ver.get('detail', eq.get('parse_note', ''))}"),
                    s_small,
                )
            )
            story.append(Spacer(1, 2 * mm))

    if daily_diff and (daily_diff.get("summary") or daily_diff.get("drift_alerts")):
        story.append(Paragraph(_esc(f"4. 跨日差分（Day {max(1, day_num - 1)} → Day {day_num}）"), s_h2))
        if daily_diff.get("summary"):
            story.append(Paragraph(_esc(daily_diff["summary"]), s_body))
        for alert in (daily_diff.get("drift_alerts") or [])[:5]:
            story.append(Paragraph(_esc(f"⚠ {alert.get('message', '')}"), s_body))

    story.append(Paragraph(_esc(f"5. 明日（Day {day_num + 1}）发往百慕大 shared/ 的优先攻坚问题"), s_h2))
    for idx, q_txt in enumerate(questions[:8], 1):
        story.append(Paragraph(_esc(f"{idx}. {q_txt}"), s_body))

    doc.build(story)
    return buf.getvalue(), f"{stem}.pdf"


def encode_exchange_document(export_packet: dict[str, Any], fmt: str) -> dict[str, Any]:
    """Encode an exchange export packet into any of the 6 supported formats (md/json/docx/xlsx/pptx/pdf)."""
    f = str(fmt or "md").strip().lower().lstrip(".")
    if f not in SUPPORTED_EXPORT_FORMATS:
        raise ValueError(f"不支持的导出格式：{fmt}（仅支持 {', '.join(sorted(SUPPORTED_EXPORT_FORMATS))}）")

    day_num = int(export_packet.get("day_number") or 1)
    base_md = Path(export_packet.get("filename_md") or f"phoenix_day{day_num}_brief.md").stem
    stem = f"day{day_num:02d}_{base_md}" if f"day{day_num}" not in base_md.lower() else base_md

    if f == "md":
        raw_bytes = str(export_packet.get("markdown") or "").encode("utf-8")
        filename = f"{stem}.md"
    elif f == "json":
        payload = {
            **(export_packet.get("json_packet") or {}),
            "day_number": day_num,
            "equations": export_packet.get("equations") or [],
            "daily_diff": export_packet.get("daily_diff") or {},
        }
        raw_bytes = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        filename = f"{stem}.json"
    elif f == "docx":
        raw_bytes, filename = _encode_docx(export_packet, stem)
    elif f == "xlsx":
        raw_bytes, filename = _encode_xlsx(export_packet, stem)
    elif f == "pptx":
        raw_bytes, filename = _encode_pptx(export_packet, stem)
    else:
        raw_bytes, filename = _encode_pdf(export_packet, stem)

    return {
        "format": f,
        "filename": filename,
        "mime_type": EXPORT_MIME_TYPES[f],
        "content_bytes": raw_bytes,
        "size_bytes": len(raw_bytes),
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
    }
