"""Конвертация документов старых форматов Office через COM (pywin32).

Единая точка конвертации .doc -> .docx: используется и предпросмотром
(app.mail.file_preview_helper), и извлечением текста при парсинге почты
(app.mail.mail_doc_parser). Тяжёлые зависимости (pythoncom, win32com.client)
импортируются лениво — только при реальной конвертации.
"""
import os
import uuid
import tempfile


def convert_doc_to_docx(filepath: str) -> str:
    """Конвертирует .doc в .docx через Word COM.

    Возвращает путь к временному .docx во временной папке Windows; удалить
    его должен вызывающий код. COM инициализируется в текущем потоке, поэтому
    функцию можно безопасно вызывать из фонового QThread.
    """
    import pythoncom
    import win32com.client

    abs_path = os.path.abspath(filepath)
    temp_docx = os.path.join(tempfile.gettempdir(), f"{uuid.uuid4().hex}.docx")
    com_initialized = False
    word = None
    doc_com = None
    success = False

    try:
        pythoncom.CoInitialize()
        com_initialized = True
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = False
        doc_com = word.Documents.Open(abs_path, ReadOnly=True)
        doc_com.SaveAs2(temp_docx, FileFormat=16)
        if not os.path.exists(temp_docx):
            raise RuntimeError("Word не смог сохранить документ в .docx")
        success = True
        return temp_docx
    finally:
        if doc_com is not None:
            try:
                doc_com.Close(False)
            except Exception:
                pass
        if word is not None:
            try:
                word.Quit()
            except Exception:
                pass
        if com_initialized:
            pythoncom.CoUninitialize()
        # При ошибке убираем недописанный временный файл (после закрытия Word)
        if not success and os.path.exists(temp_docx):
            try:
                os.remove(temp_docx)
            except OSError:
                pass
