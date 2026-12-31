import os
import re
import asyncio
import threading
import zipfile

# Тяжёлые библиотеки (PIL, winocr, python-docx, openpyxl, pymupdf, pywin32, rarfile)
# импортируются лениво — внутри функций, чтобы не замедлять старт приложения.

def clean_name(name):
    return re.sub(r'[\\/*?:"<>|]', "_", str(name)).strip()

def unique_dest_path(folder, filename):
    """Путь в папке folder, не перезаписывающий существующий файл.

    При совпадении имени добавляется суффикс: «отчёт.pdf» → «отчёт_1.pdf»,
    «отчёт_2.pdf» и т. д.
    """
    base, ext = os.path.splitext(filename)
    candidate = filename
    idx = 1
    while os.path.exists(os.path.join(folder, candidate)):
        candidate = f"{base}_{idx}{ext}"
        idx += 1
    return os.path.join(folder, candidate)

def extract_archive(archive_path, target_dir):
    extracted = []
    ext = os.path.splitext(archive_path)[1].lower()
    try:
        if ext == ".zip":
            with zipfile.ZipFile(archive_path, "r") as zf:
                for m in zf.namelist():
                    try:
                        name = m.encode("cp437").decode("cp866")
                    except Exception:
                        name = m
                    if name.endswith("/"):
                        continue
                    out = unique_dest_path(target_dir, clean_name(os.path.basename(name)))
                    with open(out, "wb") as f:
                        f.write(zf.read(m))
                    extracted.append(out)
        elif ext == ".rar":
            import rarfile
            with rarfile.RarFile(archive_path, "r") as rf:
                for m in rf.infolist():
                    if m.is_dir():
                        continue
                    out = unique_dest_path(target_dir, clean_name(os.path.basename(m.filename)))
                    with open(out, "wb") as f:
                        f.write(rf.read(m))
                    extracted.append(out)
        os.remove(archive_path)
    except Exception:
        extracted.append(archive_path)
    return extracted

_OCR_LOCAL = threading.local()


def _ocr_image(img) -> str:
    """OCR изображения через Windows OCR. Event loop переиспользуется в пределах потока."""
    from PIL import ImageOps, ImageEnhance
    import winocr
    gray = ImageOps.grayscale(img)
    contrasted = ImageEnhance.Contrast(gray).enhance(1.8)
    rgb_img = contrasted.convert("RGB")
    loop = getattr(_OCR_LOCAL, "loop", None)
    if loop is None or loop.is_closed():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        _OCR_LOCAL.loop = loop
    res = loop.run_until_complete(winocr.recognize_pil(rgb_img, lang="ru"))
    return res.text if res and hasattr(res, "text") else ""


def _read_doc_via_word(filepath):
    """Чтение .doc: конвертация в .docx через Word COM и извлечение текста.

    Сама конвертация — общая функция app.mail.office_convert.convert_doc_to_docx.
    """
    from app.mail.office_convert import convert_doc_to_docx
    docx_p = convert_doc_to_docx(filepath)
    try:
        return _read_docx(docx_p)
    finally:
        if os.path.exists(docx_p):
            try:
                os.remove(docx_p)
            except OSError:
                pass

def _read_docx(filepath):
    import docx
    doc = docx.Document(filepath)
    txt = "\n".join(p.text for p in doc.paragraphs)
    for t in doc.tables:
        for r in t.rows:
            txt += " ".join(c.text.strip() for c in r.cells) + "\n"
    return txt

def extract_text_from_file(filepath, poppler_path=""):
    ext = os.path.splitext(filepath)[1].lower()
    text = ""
    try:
        if ext == ".docx":
            text = _read_docx(filepath)
        elif ext == ".doc":
            text = _read_doc_via_word(filepath)
        elif ext == ".pdf":
            import pymupdf
            from PIL import Image
            with pymupdf.open(filepath) as doc_pdf:
                for page in doc_pdf:
                    text += (page.get_text() or "") + "\n"
                if len(text.strip()) < 40:
                    ocr_parts = []
                    for page in doc_pdf:
                        pix = page.get_pixmap(dpi=250)
                        im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                        ocr_parts.append(_ocr_image(im))
                    text = "\n".join(ocr_parts)
        elif ext in (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"):
            from PIL import Image
            with Image.open(filepath) as im:
                text = _ocr_image(im)
        elif ext == ".xlsx":
            import openpyxl
            wb = openpyxl.load_workbook(filepath, read_only=True, data_only=True)
            try:
                for sh in wb.worksheets:
                    for row in sh.iter_rows(values_only=True):
                        text += " ".join(str(c) for c in row if c is not None) + "\n"
            finally:
                wb.close()
        elif ext == ".txt":
            with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                text = f.read()
    except Exception as e:
        text += f"\n[Ошибка извлечения текста из {os.path.basename(filepath)}: {e}]\n"
    return text

def _fix_ocr_digits_in_dates(text: str) -> str:
    def repl(match):
        d = match.group(0)
        return (d.replace('О', '0').replace('о', '0').replace('O', '0')
                 .replace('З', '3').replace('б', '6').replace('Б', '6')
                 .replace('I', '1').replace('l', '1').replace('|', '1'))
    return re.sub(r'[0-9ОоOЗбБIl|]{2}[.,][0-9ОоOЗбБIl|]{2}[.,][0-9ОоOЗбБIl|]{2,4}', repl, text)

def find_deadline(text):
    clean_t = re.sub(r"\s+", " ", text)
    clean_t = _fix_ocr_digits_in_dates(clean_t)
    found = []
    date_re = r"\d{2}[.,]\d{2}[.,]\d{2,4}"
    time_re = (
        r"(?:\d{1,2}\s*[:.]\s*\d{2}"
        r"|\d{1,2}\s*ч(?:ас(?:а|ов)?)?\.?\s*\d{1,2}\s*м(?:ин(?:ут[аы]?)?)?\.?)"
    )
    prefix_re = (
        r"(?:в\s+срок\s+до|срок\s+исполнения|не\s+позднее|представить\s+до"
        r"|направить\s+до|доложить\s+до|исполнить\s+до|до|к)"
    )
    patterns = [
        prefix_re + r"\s*" + time_re + r"\s*(?:ч\.|час\.|мск\.?)?\s*" + date_re,
        date_re + r"\s*(?:до|к)\s*" + time_re,
        prefix_re + r"\s*" + date_re,
        r"(?:немедленно|незамедлительно|экстренно|срочно\s+до\s+\d{1,2}[:.]\d{2})"
    ]
    # «с 01.07.2026 до 30.09.2026» — это период, а не срок исполнения
    period_before = re.compile(
        r"(?:^|[\s(,;])с\s+(?:" + date_re + r"\s*(?:г\.?\s*)?)?$",
        flags=re.IGNORECASE
    )
    for pat in patterns:
        for m in re.finditer(pat, clean_t, flags=re.IGNORECASE):
            mc = m.group(0).strip()
            if period_before.search(clean_t[:m.start()]):
                continue
            if not any(mc in ex for ex in found):
                found.append(mc)
    return "; ".join(found) if found else "Не указан"

def classify_text(full_text, kw_map):
    tl = full_text.lower()
    for folder, words in kw_map.items():
        for w in words:
            if w.lower() in tl:
                return folder
    return "99_Разное"
