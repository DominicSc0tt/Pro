"""Экспорт данных вкладки «Люди» в Word и Excel.

1) По шаблону (.docx / .xlsx): один человек — один файл (договоры, анкеты и т.п.).
   В шаблоне используются метки вида {{Фамилия}}, {{ФИО}}, {{ПаспортНомер}},
   {{ИНН}}, {{Должность}} (доп. поле) и т. д.
2) В одну таблицу: выбранные (или отфильтрованные) люди выгружаются в один
   файл Excel или Word.
3) Список людей в таблицу шаблона (ведомость): строка-образец таблицы в шаблоне
   Word/Excel размножается на каждого человека ({{№}}, {{ФИО}}, {{Должность}}…),
   результат — один файл.
"""
import os
import re
import logging
from datetime import date

from app.core.database import DatabaseManager
from app.people.people_utils import calculate_age, calculate_service, format_date_display, format_phone

logger = logging.getLogger(__name__)

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_BAD_FILENAME_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')

# Подсказка для окна экспорта: какие метки можно использовать в шаблоне
PLACEHOLDER_HELP = (
    "Метки в шаблоне: {{Фамилия}}, {{Имя}}, {{Отчество}}, {{ФИО}}, "
    "{{ФамилияИнициалы}} (Иванов И.И.), {{ФИОродительный}} (Иванова Ивана Ивановича), "
    "{{ДатаРождения}}, {{Возраст}}, {{Телефон}}, {{Email}}, {{Заметки}}, {{ДатаУстройства}}, "
    "{{Стаж}}, {{ДатаВДолжности}}, {{ВДолжности}}, {{Должность}}, {{Категории}}, {{Документы}}, "
    "{{ПаспортСерия}}, {{ПаспортНомер}}, {{Паспорт}}, {{ПаспортКемВыдан}}, "
    "{{ПаспортДатаВыдачи}}, {{ПаспортКодПодразделения}}, {{Регистрация}}, {{Проживание}}, "
    "{{ИНН}}, {{СНИЛС}}, "
    "{{Образование}}, {{ОбразованиеУровень}}, {{ОбразованиеУчреждение}}, "
    "{{ОбразованиеСпециальность}}, {{ОбразованиеГод}}. "
    "Дополнительные поля доступны по названию (например, {{Должность}})."
)

LIST_PLACEHOLDER_HELP = (
    "Для ведомости: в таблице шаблона оставьте строку-образец с метками — например "
    "{{№}}, {{ФИО}}, {{Должность}} (или поставьте в её ячейку маркер {{#Люди}}). "
    "Строка будет размножена на каждого человека; ячейки без меток («Подпись», «Дата») "
    "копируются пустыми. Вне таблицы доступны {{Количество}} и {{Дата}}."
)

# Ключи меток, по которым строка таблицы считается строкой-образцом
_ROW_MARKER_KEYS = {"#люди", "фио", "фамилия", "имя", "отчество"}


def _norm(name: str) -> str:
    """Нормализация имени метки: регистр, пробелы, «_» и «-» не важны."""
    return re.sub(r"[\s_\-]+", "", str(name)).strip().lower()


def substitute_placeholders(text: str, values: dict):
    """Заменяет метки {{...}} в тексте.

    Возвращает (новый_текст, множество_неизвестных_меток).
    Неизвестные метки заменяются пустой строкой и попадают в отчёт.
    """
    unknown = set()

    def repl(match):
        raw = match.group(1).strip()
        key = _norm(raw)
        if key == "#люди":       # маркер строки-образца ({{#Люди}}) — просто убираем
            return ""
        if key.startswith("доп:"):
            key = key[4:]
        if key in values:
            return str(values[key])
        unknown.add(raw)
        return ""

    return _PLACEHOLDER_RE.sub(repl, text), unknown


# ---------- Дополнительные метки: «Фамилия И.О.» и ФИО в родительном падеже ----------

def _surname_with_initials(surname: str, name: str, patronymic: str) -> str:
    """«Иванов Иван Иванович» → «Иванов И.И.» (как в форме Т-12)."""
    parts = [surname] if surname else []
    initials = "".join(part[0].upper() + "." for part in (name, patronymic) if part)
    if initials:
        parts.append(initials)
    return " ".join(parts)


def _gender_by_parts(name: str, patronymic: str) -> str:
    """Пол человека ('m'/'f'): по отчеству, иначе по окончанию имени."""
    if patronymic:
        return "f" if patronymic.lower().endswith(("вна", "чна")) else "m"
    if name:
        return "f" if name[-1] in "ая" else "m"
    return "m"


# Имена с «выпадающей» гласной в родительном падеже (Пётр → Петра, Лев → Льва, Павел → Павла).
_NAME_EXCEPTIONS = {
    "пётр": "петра",
    "лев": "льва",
    "лёв": "льва",
    "павел": "павла",
}


def _decline_first_name(name: str, gender: str) -> str:
    """Имя в родительном падеже (Иван → Ивана, Андрей → Андрея, Мария → Марии)."""
    if not name:
        return ""
    if name.lower() in _NAME_EXCEPTIONS:
        gen = _NAME_EXCEPTIONS[name.lower()]
        return gen[:1].upper() + gen[1:]
    last = name[-1]
    stem = name[:-1]
    # После г/к/х/ж/ш/ч/щ окончание -а переходит в -и, а не -ы (Ольга → Ольги).
    soft = bool(stem) and stem[-1] in "гкхжшчщ"
    if gender == "m":
        if last == "й":            # Андрей → Андрея, Сергей → Сергея
            return name[:-1] + "я"
        if last == "ь":            # Игорь → Игоря
            return name[:-1] + "я"
        if last == "а":            # Никита → Никиты, Саша → Саши
            return name[:-1] + ("и" if soft else "ы")
        if last == "я":            # Илья → Ильи
            return name[:-1] + "и"
        return name + "а"          # Иван → Ивана, Пётр → Петра
    if last == "а":                # Анна → Анны, Ольга → Ольги
        return name[:-1] + ("и" if soft else "ы")
    if last in "яь":               # Мария → Марии, Дарья → Дарьи, Любовь → Любови
        return name[:-1] + "и"
    return name                    # несклоняемые (Кармен, Мэри и т. п.)


def _decline_patronymic(patronymic: str, gender: str) -> str:
    """Отчество в родительном падеже (Иванович → Ивановича, Ивановна → Ивановны)."""
    if not patronymic:
        return ""
    if gender == "f":
        if patronymic.endswith("на"):    # Ивановна → Ивановны, Никитична → Никитичны
            return patronymic[:-2] + "ны"
        return patronymic
    if patronymic.endswith(("вич", "ич")):  # Иванович → Ивановича, Ильич → Ильича
        return patronymic + "а"
    if patronymic.endswith("ь"):
        return patronymic[:-1] + "я"
    return patronymic + "а"


def _decline_surname(surname: str, gender: str) -> str:
    """Фамилия в родительном падеже (Иванов → Иванова, Петрова → Петровой)."""
    if not surname:
        return ""
    low = surname.lower()
    if gender == "m":
        for suffix, repl in (("ский", "ского"), ("цкий", "цкого"), ("ской", "ского"),
                             ("ый", "ого"), ("ий", "ого"), ("ой", "ого")):
            if low.endswith(suffix):
                return surname[: -len(suffix)] + repl
        if low.endswith(("ых", "их")):        # Черных — не склоняется
            return surname
        if low.endswith("ь"):                  # Гоголь → Гоголя
            return surname[:-1] + "я"
        if low.endswith("й"):                  # Бармалей → Бармалея (редко)
            return surname[:-1] + "я"
        if low.endswith(("ов", "ев", "ёв", "ин", "ын")):  # Иванов, Путин
            return surname + "а"
        if low.endswith("а"):                  # Окуджава → Окуджавы
            return surname[:-1] + "ы"
        if low.endswith("я"):
            return surname[:-1] + "и"
        return surname + "а"                   # Сокол → Сокола
    # женский род
    for suffix, repl in (("ская", "ской"), ("цкая", "цкой"), ("ая", "ой"),
                         ("ова", "овой"), ("ева", "евой"), ("ёва", "ёвой"),
                         ("ина", "иной"), ("ына", "ыной")):
        if low.endswith(suffix):
            return surname[: -len(suffix)] + repl
    if low.endswith(("ых", "их")):            # Черных — не склоняется
        return surname
    if low.endswith("я"):
        return surname[:-1] + "и"
    if low.endswith("а"):                     # фамилии на -а (не на -ова/-ина)
        return surname[:-1] + "ы"
    return surname                            # на согласную не склоняются (Марченко)


def _fio_genitive(surname: str, name: str, patronymic: str) -> str:
    """ФИО в родительном падеже: «Иванова Ивана Ивановича», «Петровой Анны Сергеевны»."""
    gender = _gender_by_parts(name, patronymic)
    parts = (_decline_surname(surname, gender),
             _decline_first_name(name, gender),
             _decline_patronymic(patronymic, gender))
    return " ".join(x for x in parts if x)


def _person_values(person_id, surname, name, patronymic, birth_date, phone, email, notes,
                   hire_date, position_date, position, details, cats, docs, custom_fields) -> dict:
    """Значения всех меток человека (нормализованные ключи) из готовых данных."""
    passport = " ".join(x for x in (details.get("passport_series"), details.get("passport_number")) if x)
    edu = ", ".join(x for x in (details.get("education_level"),
                                details.get("education_institution"),
                                details.get("education_specialty")) if x)
    if details.get("education_year"):
        edu = f"{edu}, {details['education_year']} г." if edu else f"{details['education_year']} г."

    raw = {
        "id": person_id,
        "фамилия": surname,
        "имя": name,
        "отчество": patronymic,
        "фио": " ".join(x for x in (surname, name, patronymic) if x),
        "фамилияинициалы": _surname_with_initials(surname, name, patronymic),
        "фиородительный": _fio_genitive(surname, name, patronymic),
        "датарождения": format_date_display(birth_date),
        "возраст": calculate_age(birth_date),
        "телефон": format_phone(phone),
        "email": email,
        "почта": email,
        "заметки": notes,
        "датаустройства": format_date_display(hire_date),
        "стаж": calculate_service(hire_date),
        "датавдолжности": format_date_display(position_date),
        "вдолжности": calculate_service(position_date),
        "должность": position,
        "категории": cats,
        "документы": docs,
        "паспортсерия": details.get("passport_series"),
        "паспортномер": details.get("passport_number"),
        "паспорт": passport,
        "паспорткемвыдан": details.get("passport_issued_by"),
        "паспортдатавыдачи": format_date_display(details.get("passport_issue_date")),
        "паспорткодподразделения": details.get("passport_department_code"),
        "регистрация": details.get("passport_registration"),
        "проживание": details.get("passport_residence"),
        "инн": details.get("inn"),
        "снилс": details.get("snils"),
        "образование": edu,
        "образованиеуровень": details.get("education_level"),
        "образованиеучреждение": details.get("education_institution"),
        "образованиеспециальность": details.get("education_specialty"),
        "образованиегод": details.get("education_year"),
    }
    values = {_norm(k): str(v if v is not None else "") for k, v in raw.items()}

    # Дополнительные поля доступны по названию (стандартные метки имеют приоритет)
    for field_name, field_value in custom_fields:
        key = _norm(field_name)
        if key and key not in values:
            values[key] = str(field_value or "")
    return values


def collect_person_values(db: DatabaseManager, person_id: int) -> dict:
    """Значения всех меток для одного человека (нормализованные ключи)."""
    person = db.get_person(person_id)
    if not person:
        return {}
    details = dict(zip(DatabaseManager.PERSON_DETAIL_COLUMNS, person[11:]))
    return _person_values(
        person_id=person[0], surname=person[1], name=person[2], patronymic=person[3],
        birth_date=person[4], phone=person[5], email=person[6], notes=person[7],
        hire_date=person[8], position_date=person[9], position=person[10], details=details,
        cats=", ".join(db.get_person_categories(person_id)),
        docs=", ".join(title for _, title, _ in db.get_documents(person_id) if title),
        custom_fields=db.get_custom_fields(person_id),
    )


def _load_people_bulk(db: DatabaseManager):
    """Строки людей и их доп. поля двумя запросами (вместо N+1 в цикле по person_ids).

    Строка — из get_people_with_details(): 0 id, 1 surname, 2 name, 3 patronymic,
    4 birth_date, 5 категории, 6 phone, 7 email, 8 notes, 9 количество документов,
    10 названия документов, 11 hire_date, 12 position_date, 13 position,
    14+ — DatabaseManager.PERSON_DETAIL_COLUMNS.
    """
    rows_by_id = {row[0]: row for row in db.get_people_with_details()}
    return rows_by_id, db.get_all_custom_fields_map()


def _values_from_bulk_row(row, custom_items) -> dict:
    """Значения меток из строки get_people_with_details (+ доп. поля человека)."""
    details = dict(zip(DatabaseManager.PERSON_DETAIL_COLUMNS, row[14:]))
    return _person_values(
        person_id=row[0], surname=row[1], name=row[2], patronymic=row[3],
        birth_date=row[4], phone=row[6], email=row[7], notes=row[8],
        hire_date=row[11], position_date=row[12], position=row[13], details=details,
        cats=row[5] or "", docs=row[10] or "", custom_fields=custom_items,
    )


# ---------- Шаблоны Word / Excel: один человек — один файл ----------


def _docx_iter_paragraphs(doc):
    """Все абзацы документа: тело, таблицы (включая вложенные) и колонтитулы."""
    def from_table(table):
        for row in table.rows:
            seen = set()
            for cell in row.cells:
                if id(cell._tc) in seen:      # объединённые ячейки повторяются
                    continue
                seen.add(id(cell._tc))
                yield from cell.paragraphs
                for nested in cell.tables:
                    yield from from_table(nested)

    yield from doc.paragraphs
    for table in doc.tables:
        yield from from_table(table)
    for section in doc.sections:
        parts = (section.header, section.footer, section.first_page_header,
                 section.first_page_footer, section.even_page_header, section.even_page_footer)
        for part in parts:
            try:
                yield from part.paragraphs
                for table in part.tables:
                    yield from from_table(table)
            except Exception:
                continue


def _replace_in_paragraph(paragraph, values, unknown):
    text = paragraph.text
    if "{{" not in text:
        return
    new_text, unk = substitute_placeholders(text, values)
    unknown.update(unk)
    if new_text == text:
        return
    # Word часто разбивает «{{метку}}» на несколько runs: весь текст абзаца
    # записываем в первый run (сохраняя его оформление), остальные очищаем.
    runs = paragraph.runs
    if runs:
        runs[0].text = new_text
        for run in runs[1:]:
            run.text = ""
    else:
        paragraph.add_run(new_text)


def fill_docx_template(template_path: str, output_path: str, values: dict):
    """Заполняет шаблон .docx значениями и сохраняет как output_path.

    Возвращает множество неизвестных меток.
    """
    from docx import Document
    doc = Document(template_path)
    unknown = set()
    for paragraph in _docx_iter_paragraphs(doc):
        _replace_in_paragraph(paragraph, values, unknown)
    doc.save(output_path)
    return unknown


def fill_xlsx_template(template_path: str, output_path: str, values: dict):
    """Заполняет шаблон .xlsx значениями и сохраняет как output_path.

    Возвращает множество неизвестных меток.
    """
    from openpyxl import load_workbook
    wb = load_workbook(template_path)
    unknown = set()
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                value = cell.value
                if isinstance(value, str) and "{{" in value:
                    new_value, unk = substitute_placeholders(value, values)
                    unknown.update(unk)
                    if new_value != value:
                        cell.value = new_value if new_value else None
    wb.save(output_path)
    return unknown


def generate_from_template(db: DatabaseManager, template_path: str, person_ids,
                           output_dir: str, filename_pattern: str = "") -> dict:
    """Создаёт по файлу на человека из шаблона .docx или .xlsx.

    filename_pattern — имя файла с метками (например, «Договор {{Фамилия}} {{Имя}}»);
    расширение берётся от шаблона (повторяющиеся имена получают суффикс « (2)»).
    Возвращает словарь:
      created — список созданных файлов,
      errors  — список (person_id, сообщение),
      unknown — множество неизвестных меток из шаблона.
    """
    ext = os.path.splitext(template_path)[1].lower()
    if ext not in (".docx", ".xlsx"):
        raise ValueError("Шаблон должен быть файлом .docx или .xlsx")
    os.makedirs(output_dir, exist_ok=True)

    result = {"created": [], "errors": [], "unknown": set()}
    used_names = set()
    pattern = filename_pattern.strip() or "{{Фамилия}} {{Имя}}"

    for person_id in person_ids:
        try:
            values = collect_person_values(db, person_id)
            if not values:
                result["errors"].append((person_id, "человек не найден"))
                continue

            base_name, _ = substitute_placeholders(pattern, values)
            base_name = _BAD_FILENAME_RE.sub("_", base_name).strip(" .")
            if not base_name:
                base_name = f"person_{person_id}"

            name = base_name
            counter = 2
            while name.lower() in used_names:
                name = f"{base_name} ({counter})"
                counter += 1
            used_names.add(name.lower())

            output_path = os.path.join(output_dir, name + ext)
            if ext == ".docx":
                unknown = fill_docx_template(template_path, output_path, values)
            else:
                unknown = fill_xlsx_template(template_path, output_path, values)
            result["unknown"].update(unknown)
            result["created"].append(output_path)
        except Exception as error:
            logger.exception("Не удалось создать файл из шаблона (человек ID %s)", person_id)
            result["errors"].append((person_id, str(error)))
    return result


# ---------- Выгрузка списка людей в одну таблицу ----------

TABLE_BASE_HEADERS = (
    "ID", "Фамилия", "Имя", "Отчество", "Дата рождения", "Возраст",
    "Телефон", "Email", "Дата устройства", "Стаж",
    "Дата в должности", "В должности", "Должность", "Категории", "Заметки", "Документы",
    "Паспорт: серия", "Паспорт: номер", "Паспорт: кем выдан", "Паспорт: дата выдачи",
    "Паспорт: код подразделения",
    "Регистрация", "Проживание", "ИНН", "СНИЛС",
    "Образование: уровень", "Образование: заведение",
    "Образование: специальность", "Образование: год",
)


def build_people_table(db: DatabaseManager, person_ids):
    """Собирает (заголовки, строки) для выгрузки списка людей одной таблицей.

    Колонки: базовые данные + паспорт/ИНН/СНИЛС/образование + все доп. поля.
    Люди и доп. поля читаются из БД двумя запросами (без N+1).
    """
    field_names = db.get_custom_field_names()
    headers = list(TABLE_BASE_HEADERS) + list(field_names)

    rows_by_id, custom_map = _load_people_bulk(db)
    rows = []
    for person_id in person_ids:
        row = rows_by_id.get(person_id)
        if row is None:
            continue
        details = dict(zip(DatabaseManager.PERSON_DETAIL_COLUMNS, row[14:]))
        custom = custom_map.get(person_id, {})
        rows.append([
            row[0], row[1], row[2], row[3] or "",
            format_date_display(row[4]), calculate_age(row[4]),
            format_phone(row[6]), row[7] or "",
            format_date_display(row[11]), calculate_service(row[11]),
            format_date_display(row[12]), calculate_service(row[12]),
            row[13] or "",
            row[5] or "", row[8] or "", row[10] or "",
            details.get("passport_series") or "", details.get("passport_number") or "",
            details.get("passport_issued_by") or "",
            format_date_display(details.get("passport_issue_date")),
            details.get("passport_department_code") or "",
            details.get("passport_registration") or "", details.get("passport_residence") or "",
            details.get("inn") or "", details.get("snils") or "",
            details.get("education_level") or "", details.get("education_institution") or "",
            details.get("education_specialty") or "", details.get("education_year") or "",
        ] + [custom.get(name, "") or "" for name in field_names])
    return headers, rows


def export_people_table_xlsx(db: DatabaseManager, person_ids, output_path: str):
    """Выгружает людей в таблицу Excel (.xlsx). Возвращает число строк данных."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    headers, rows = build_people_table(db, person_ids)
    wb = Workbook()
    ws = wb.active
    ws.title = "Люди"
    ws.append(headers)
    for row in rows:
        ws.append(row)

    header_fill = PatternFill("solid", fgColor="DCE6F1")
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = ws.dimensions

    for idx, title in enumerate(headers, start=1):
        width = len(str(title))
        for row in rows:
            width = max(width, len(str(row[idx - 1])))
        letter = ws.cell(row=1, column=idx).column_letter
        ws.column_dimensions[letter].width = min(max(width + 2, 10), 50)

    wb.save(output_path)
    return len(rows)


def export_people_table_docx(db: DatabaseManager, person_ids, output_path: str):
    """Выгружает людей в таблицу Word (.docx, альбомная ориентация).

    Возвращает число строк данных.
    """
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.shared import Pt

    headers, rows = build_people_table(db, person_ids)
    doc = Document()
    section = doc.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = (
        max(section.page_width, section.page_height), min(section.page_width, section.page_height)
    )
    section.left_margin = section.right_margin = Pt(30)
    section.top_margin = section.bottom_margin = Pt(30)

    title = doc.add_paragraph()
    title_run = title.add_run(
        f"Список людей ({len(rows)} чел.) на {date.today().strftime('%d.%m.%Y')}"
    )
    title_run.bold = True
    title_run.font.size = Pt(11)

    table = doc.add_table(rows=1, cols=len(headers))
    try:
        table.style = "Table Grid"
    except Exception:
        pass
    for i, header in enumerate(headers):
        cell = table.rows[0].cells[i]
        cell.text = ""
        run = cell.paragraphs[0].add_run(str(header))
        run.bold = True
        run.font.size = Pt(7)
    for row in rows:
        cells = table.add_row().cells
        for i, value in enumerate(row):
            cells[i].text = ""
            run = cells[i].paragraphs[0].add_run(str(value))
            run.font.size = Pt(7)

    doc.save(output_path)
    return len(rows)


# ---------- Список людей в таблицу шаблона (ведомость) ----------

def collect_people_values(db: DatabaseManager, person_ids):
    """Значения меток для каждого человека + номер по порядку ({{№}}, {{Номер}}, {{N}}).

    Данные людей и доп. поля читаются из БД двумя запросами (без N+1).
    """
    rows_by_id, custom_map = _load_people_bulk(db)
    result = []
    for index, person_id in enumerate(person_ids, start=1):
        row = rows_by_id.get(person_id)
        if row is None:
            continue
        values = _values_from_bulk_row(row, custom_map.get(person_id, {}).items())
        row_values = dict(values)
        number = str(index)
        row_values["№"] = number
        row_values["номер"] = number
        row_values["n"] = number
        result.append(row_values)
    return result


def build_list_global_values(people_values):
    """Значения для текста вне строк таблицы: данные первого человека + {{Количество}}/{{Дата}}."""
    today = date.today().strftime("%d.%m.%Y")
    values = dict(people_values[0]) if people_values else {}
    count = str(len(people_values))
    values.update({
        "количество": count,
        "числолюдей": count,
        "дата": today,
        "датасегодня": today,
    })
    return values


def _has_row_marker(text: str) -> bool:
    """Строка таблицы — образец, если содержит {{#Люди}} или персональную метку."""
    for raw in _PLACEHOLDER_RE.findall(text or ""):
        if _norm(raw) in _ROW_MARKER_KEYS:
            return True
    return False


def _docx_iter_all_tables(tables, seen=None):
    """Все таблицы документа, включая вложенные (без повторов из-за объединённых ячеек)."""
    if seen is None:
        seen = set()
    for table in tables:
        key = id(table._tbl)
        if key in seen:
            continue
        seen.add(key)
        yield table
        for row in table.rows:
            for cell in row.cells:
                yield from _docx_iter_all_tables(cell.tables, seen)


def _docx_row_text(row) -> str:
    parts = []
    seen = set()
    for cell in row.cells:
        if id(cell._tc) in seen:
            continue
        seen.add(id(cell._tc))
        parts.extend(p.text for p in cell.paragraphs)
    return "\n".join(parts)


def _fill_docx_row(row, values, unknown):
    seen = set()
    for cell in row.cells:
        if id(cell._tc) in seen:
            continue
        seen.add(id(cell._tc))
        for paragraph in cell.paragraphs:
            _replace_in_paragraph(paragraph, values, unknown)
        for nested in cell.tables:
            for nested_row in nested.rows:
                _fill_docx_row(nested_row, values, unknown)


def fill_docx_list_template(template_path: str, output_path: str, people_values):
    """Размножает строку(и)-образец таблиц Word по людям и сохраняет документ.

    Возвращает словарь: rows — сколько строк данных получилось,
    unknown — неизвестные метки, markers — сколько строк-образцов найдено.
    """
    import copy
    from docx import Document
    from docx.table import _Row

    doc = Document(template_path)
    unknown = set()
    filled_rows = 0
    markers = 0

    for table in list(_docx_iter_all_tables(doc.tables)):
        template_rows = [row for row in table.rows if _has_row_marker(_docx_row_text(row))]
        for template_row in template_rows:
            markers += 1
            source_tr = template_row._tr
            anchor = source_tr
            for values in people_values:
                new_tr = copy.deepcopy(source_tr)
                anchor.addnext(new_tr)
                anchor = new_tr
                _fill_docx_row(_Row(new_tr, table), values, unknown)
                filled_rows += 1
            source_tr.getparent().remove(source_tr)

    if markers == 0:
        raise ValueError(
            "В шаблоне не найдена таблица со строкой-образцом: добавьте строку с метками "
            "{{ФИО}} / {{Фамилия}} или маркер {{#Люди}}"
        )

    # Всё, что вне строк-образцов (заголовки, колонтитулы): {{Количество}}, {{Дата}}
    # и персональные метки первого человека списка.
    global_values = build_list_global_values(people_values)
    for paragraph in _docx_iter_paragraphs(doc):
        _replace_in_paragraph(paragraph, global_values, unknown)

    doc.save(output_path)
    return {"rows": filled_rows, "unknown": unknown, "markers": markers}


def fill_xlsx_list_template(template_path: str, output_path: str, people_values):
    """Размножает строку(и)-образец на листах Excel по людям и сохраняет книгу.

    Возвращает словарь: rows, unknown, markers.
    """
    import copy
    from openpyxl import load_workbook
    from openpyxl.cell.cell import MergedCell

    wb = load_workbook(template_path)
    unknown = set()
    filled_rows = 0
    markers = 0

    for ws in wb.worksheets:
        max_col = ws.max_column or 1
        max_row = ws.max_row or 0

        # Строки-образцы ищем по исходным значениям (до вставок строк)
        template_rows = []
        for row_idx in range(1, max_row + 1):
            row_text = " ".join(
                value for value in (
                    ws.cell(row=row_idx, column=c).value for c in range(1, max_col + 1)
                ) if isinstance(value, str)
            )
            if _has_row_marker(row_text):
                template_rows.append(row_idx)

        # Снизу вверх: вставка строк не сдвигает ещё не обработанные образцы
        for tpl_row in reversed(template_rows):
            markers += 1
            template_values = [ws.cell(row=tpl_row, column=c).value for c in range(1, max_col + 1)]
            template_styles = [copy.copy(ws.cell(row=tpl_row, column=c)._style)
                               for c in range(1, max_col + 1)]
            template_height = ws.row_dimensions[tpl_row].height

            count = len(people_values)
            if count > 1:
                ws.insert_rows(tpl_row + 1, count - 1)

            for offset, values in enumerate(people_values):
                row_no = tpl_row + offset
                for c in range(1, max_col + 1):
                    target = ws.cell(row=row_no, column=c)
                    if isinstance(target, MergedCell):
                        continue
                    if offset > 0:
                        target._style = copy.copy(template_styles[c - 1])
                    value = template_values[c - 1]
                    if isinstance(value, str) and "{{" in value:
                        new_value, unk = substitute_placeholders(value, values)
                        unknown.update(unk)
                        target.value = new_value if new_value else None
                    else:
                        target.value = value
                if offset > 0 and template_height is not None:
                    ws.row_dimensions[row_no].height = template_height
                filled_rows += 1

    if markers == 0:
        raise ValueError(
            "В шаблоне не найдена строка-образец: добавьте строку с метками "
            "{{ФИО}} / {{Фамилия}} или маркер {{#Люди}}"
        )

    # Заголовки/текст вне таблицы: {{Количество}}, {{Дата}} и данные первого человека
    global_values = build_list_global_values(people_values)
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell, MergedCell):
                    continue
                value = cell.value
                if isinstance(value, str) and "{{" in value:
                    new_value, unk = substitute_placeholders(value, global_values)
                    unknown.update(unk)
                    cell.value = new_value if new_value else None

    wb.save(output_path)
    return {"rows": filled_rows, "unknown": unknown, "markers": markers}


def generate_list_from_template(db: DatabaseManager, template_path: str, person_ids,
                                output_path: str) -> dict:
    """Заполняет шаблон-ведомость списком людей (один итоговый файл).

    Строка-образец таблицы (с метками {{ФИО}}/{{Фамилия}} или маркером {{#Люди}})
    размножается на каждого человека из person_ids.
    Возвращает словарь: output — путь к файлу, rows — строк заполнено,
    unknown — неизвестные метки, errors — список ошибок.
    """
    ext = os.path.splitext(template_path)[1].lower()
    if ext not in (".docx", ".xlsx"):
        raise ValueError("Шаблон должен быть файлом .docx или .xlsx")

    people_values = collect_people_values(db, person_ids)
    if not people_values:
        raise ValueError("Не выбрано ни одного человека для списка")

    out_dir = os.path.dirname(os.path.abspath(output_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    if ext == ".docx":
        result = fill_docx_list_template(template_path, output_path, people_values)
    else:
        result = fill_xlsx_list_template(template_path, output_path, people_values)

    return {
        "output": output_path,
        "rows": result["rows"],
        "unknown": result["unknown"],
        "errors": [],
    }




