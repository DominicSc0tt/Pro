import os
import uuid
import html
import tempfile
import threading
from datetime import datetime

# Тяжёлые библиотеки (python-docx, openpyxl, pymupdf, PIL, pywin32) импортируются
# лениво — только когда реально открывается файл соответствующего типа.

_PREVIEW_CACHE = {}
_MAX_CACHE_ITEMS = 30
# Кэш читается и пишется из фоновых потоков предпросмотра (_PreviewWorker)
# и из главного потока — доступ сериализуем блокировкой. Тяжёлая
# конвертация/рендер выполняется уже БЕЗ блокировки.
_CACHE_LOCK = threading.Lock()


def _get_cache_key(filepath: str, prefix: str):
    try:
        mtime = os.path.getmtime(filepath)
    except OSError:
        mtime = 0
    return (prefix, os.path.abspath(filepath), mtime)


def _put_cache(key, value):
    with _CACHE_LOCK:
        if len(_PREVIEW_CACHE) >= _MAX_CACHE_ITEMS:
            oldest_key = next(iter(_PREVIEW_CACHE))
            _PREVIEW_CACHE.pop(oldest_key, None)
        _PREVIEW_CACHE[key] = value


def _temp_path(suffix: str) -> str:
    """Уникальный путь во временной папке Windows (не рядом с оригиналом)."""
    return os.path.join(tempfile.gettempdir(), f"{uuid.uuid4().hex}{suffix}")


def _iter_block_items(parent):
    from docx.document import Document as _Document
    from docx.oxml.text.paragraph import CT_P
    from docx.oxml.table import CT_Tbl
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    parent_elm = parent.element.body if isinstance(parent, _Document) else parent._tc
    for child in parent_elm.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, parent)
        elif isinstance(child, CT_Tbl):
            yield Table(child, parent)


def render_pdf_pages(filepath: str, dpi: int = 150) -> list:
    key = _get_cache_key(filepath, f"pdf_{dpi}")
    with _CACHE_LOCK:
        if key in _PREVIEW_CACHE:
            return _PREVIEW_CACHE[key]

    images = []
    import pymupdf
    from PIL import Image
    with pymupdf.open(filepath) as doc_pdf:
        for page in doc_pdf:
            pix = page.get_pixmap(dpi=dpi)
            im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            images.append(im)

    _put_cache(key, images)
    return images


def docx_to_html(filepath: str) -> str:
    key = _get_cache_key(filepath, "word")
    with _CACHE_LOCK:
        if key in _PREVIEW_CACHE:
            return _PREVIEW_CACHE[key]

    ext = os.path.splitext(filepath)[1].lower()
    temp_docx = None
    target_path = filepath

    try:
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        if ext == ".doc":
            from app.mail.office_convert import convert_doc_to_docx
            temp_docx = convert_doc_to_docx(filepath)
            target_path = temp_docx

        doc = docx.Document(target_path)
        parts = [
            "<html><head><style>",
            "body { background-color: #ffffff; color: #111111; font-family: 'Segoe UI', Arial, sans-serif; font-size: 10.5pt; line-height: 1.4; }",
            "p { margin: 4px 0; }",
            "table { border-collapse: collapse; width: 100%; margin: 8px 0; font-size: 9.5pt; }",
            "td, th { border: 1px solid #888; padding: 4px 6px; vertical-align: top; color: #111111; }",
            "</style></head><body>"
        ]

        for block in _iter_block_items(doc):
            if isinstance(block, Paragraph):
                txt = html.escape(block.text)
                if not txt.strip():
                    continue
                is_bold = any(run.bold for run in block.runs if run.text.strip())
                align = ""
                if block.alignment == 1:
                    align = " style='text-align:center;'"
                elif block.alignment == 2:
                    align = " style='text-align:right;'"
                parts.append(f"<p{align}><b>{txt}</b></p>" if is_bold else f"<p{align}>{txt}</p>")

            elif isinstance(block, Table):
                parts.append("<table>")
                for row in block.rows:
                    parts.append("<tr>")
                    for cell in row.cells:
                        cell_txt = "<br>".join(html.escape(p.text) for p in cell.paragraphs if p.text.strip())
                        parts.append(f"<td>{cell_txt}</td>")
                    parts.append("</tr>")
                parts.append("</table>")

        parts.append("</body></html>")
        result_html = "".join(parts)
        _put_cache(key, result_html)
        return result_html

    except Exception as e:
        return f"<p style='color:red;'>Ошибка предпросмотра Word: {html.escape(str(e))}</p>"
    finally:
        if temp_docx and os.path.exists(temp_docx):
            try:
                os.remove(temp_docx)
            except Exception:
                pass


def _format_cell_value(val):
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.strftime("%d.%m.%Y") if val.hour == 0 and val.minute == 0 else val.strftime("%d.%m.%Y %H:%M")
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val)


def read_excel_sheets(filepath: str) -> dict:
    """Читает книгу Excel в структуру для предпросмотра: {лист: {rows, merges, bold}}."""
    key = _get_cache_key(filepath, "excel")
    with _CACHE_LOCK:
        if key in _PREVIEW_CACHE:
            return _PREVIEW_CACHE[key]

    ext = os.path.splitext(filepath)[1].lower()
    temp_xlsx = None
    target_path = filepath
    sheets_data = {}
    excel = None
    wb_com = None
    com_initialized = False

    try:
        import openpyxl
        if ext == ".xls":
            import pythoncom
            import win32com.client
            pythoncom.CoInitialize()
            com_initialized = True
            abs_p = os.path.abspath(filepath)
            temp_xlsx = _temp_path(".xlsx")
            excel = win32com.client.DispatchEx("Excel.Application")
            excel.Visible = False
            excel.DisplayAlerts = False
            wb_com = excel.Workbooks.Open(abs_p)
            wb_com.SaveAs(temp_xlsx, FileFormat=51)
            target_path = temp_xlsx

        wb = openpyxl.load_workbook(target_path, data_only=True)
        try:
            for name in wb.sheetnames:
                ws = wb[name]
                max_r = min(ws.max_row or 1, 350)
                max_c = min(ws.max_column or 1, 50)

                rows = []
                bold_cells = set()
                for r_idx in range(1, max_r + 1):
                    row_vals = []
                    for c_idx in range(1, max_c + 1):
                        cell = ws.cell(row=r_idx, column=c_idx)
                        row_vals.append(_format_cell_value(cell.value))
                        if cell.font and cell.font.bold:
                            bold_cells.add((r_idx - 1, c_idx - 1))
                    rows.append(row_vals)

                while rows and not any(v.strip() for v in rows[-1]):
                    rows.pop()

                merges = []
                for rng in ws.merged_cells.ranges:
                    if rng.min_row <= len(rows) and rng.min_col <= max_c:
                        r_span = min(rng.max_row, len(rows)) - rng.min_row + 1
                        c_span = min(rng.max_col, max_c) - rng.min_col + 1
                        if r_span > 1 or c_span > 1:
                            merges.append((rng.min_row - 1, rng.min_col - 1, r_span, c_span))

                sheets_data[name] = {"rows": rows, "merges": merges, "bold": bold_cells}
        finally:
            wb.close()

        if sheets_data:
            _put_cache(key, sheets_data)
        return sheets_data

    except Exception as e:
        return {"Ошибка": {"rows": [[f"Не удалось открыть таблицу: {e}"]], "merges": [], "bold": set()}}
    finally:
        if wb_com is not None:
            try:
                wb_com.Close(False)
            except Exception:
                pass
        if excel is not None:
            try:
                excel.Quit()
            except Exception:
                pass
        if com_initialized:
            pythoncom.CoUninitialize()
        if temp_xlsx and os.path.exists(temp_xlsx):
            try:
                os.remove(temp_xlsx)
            except Exception:
                pass
