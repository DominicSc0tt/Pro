"""Экспорт табеля учёта рабочего времени в форму Т-12.

Форма Т-12 («Табель учёта рабочего времени и расчёта оплаты труда»,
постановление Госкомстата РФ № 1 от 05.01.2004) — либо строится программно
из данных приложения, либо заполняется выбранный пользователем файл-шаблон
(путь хранится в schedule_settings ключом 'timesheet_template').

Программная форма — два листа:
- «Условные обозначения» — титульный блок Т-12 и реестр табельных кодов;
- «Табель Т-12 …» — учёт по дням: № / ФИО / Должность, по одной колонке на
  каждый день месяца, итоги: I и II половины месяца, всего часов, рабочих
  дней, ночные, выходные/праздничные, сверх нормы, неявки.
  Каждый сотрудник занимает две строки Excel: верхняя — только часы,
  нижняя — только буквенные коды (ячейки дня по вертикали не объединяются,
  между ними обычная горизонтальная граница); столбцы № / ФИО / Должность и
  итогов объединены по вертикали на две строки и выровнены по центру.

Режим шаблона: структура определяется по заголовкам (колонка «Фамилия…»,
«должность»/«табельный номер», строки с номерами дней 1..N, колонки итогов),
поэтому подходят и файлы из других источников, включая образец 50 ПСЧ.
openpyxl и Qt импортируются лениво — приложение работает и без них.
"""
import calendar
import logging
import os
import re
from datetime import date, timedelta

from app.core.calendar_provider import (
    holiday_name, is_dayoff, is_holiday, is_short,
    month_norm as calendar_month_norm,
)
from app.schedule.shift_codes import (
    CREW_HOURS_IN_DAY_OF_SHIFT, CREW_HOURS_NEXT_DAY, CREW_HOURS_PER_SHIFT,
    CREW_NIGHT_HOURS_PER_SHIFT, NONCREW_HOURS_PER_DAY,
    NONCREW_SHORT_DAY_HOURS, PAID_ABSENCE_CODES, PROTECTED_CODES,
    SHIFT_CODES, WEEKEND_CODE, WORK_CODES, day_hours_for_month, month_hours,
    noncrew_day_hours,
)

logger = logging.getLogger(__name__)

MONTH_NAMES = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
               "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]
# Родительный падеж («с 1 по 30 Сентября 2026 года») для имён файлов табеля.
_MONTH_GENITIVE = ("января", "февраля", "марта", "апреля", "мая", "июня",
                   "июля", "августа", "сентября", "октября", "ноября", "декабря")

# Ключ настройки с путём к файлу-шаблону Т-12 (schedule_settings).
TEMPLATE_SETTING_KEY = "timesheet_template"

# Ключ настройки «Подразделение» (заполняется в табеле Т-12: поле
# «Структурное подразделение» и тег {{Подразделение}}).
SUBDIVISION_SETTING_KEY = "subdivision"

# Ключ настройки «Часть» (номер части, напр. «50 ПСЧ») — подставляется
# в ИМЯ ФАЙЛА табеля.
PART_SETTING_KEY = "part"

# Теги, заменяемые при заполнении шаблона Т-12.
PERIOD_TAG = "{{Период}}"            # «за период с 01 по 30 Сентябрь 2026 г.»
SUBDIVISION_TAG = "{{Подразделение}}"

# Дни, относимые к первой половине месяца (для итога «Итого за I половину»).
FIRST_HALF_DAYS = 15

# Нерабочие коды, которые считаются «неявками» (В — выходной, не неявка).
ABSENCE_CODES = frozenset(code for code in PROTECTED_CODES if code != "В")

# Жёлтая заливка выходных и нерабочих праздничных дней месяца в табеле:
# число в шапке и ячейки дня у сотрудников (часы и код).
WEEKEND_FILL_COLOR = "FFFF00"

HOURS_RULES = (
    f"Часы: караульные — {CREW_HOURS_IN_DAY_OF_SHIFT} ч в день смены + "
    f"{CREW_HOURS_NEXT_DAY} ч на следующий день (итог = {CREW_HOURS_PER_SHIFT} ч × смены месяца; "
    f"{CREW_HOURS_NEXT_DAY} ч смены, начатой в последний день месяца, относятся к этому месяцу). "
    "Вне караулов — по норме должности: 40 ч/нед — 8 ч, 36 ч/нед — 7,2 ч, 24 ч/нед — 4,8 ч "
    "за рабочий день (Я/Н/РВ/НС), в сокращённые предпраздничные дни на 1 ч меньше; "
    "введённые вручную часы за день имеют приоритет. "
    f"В ночное время: караульные — {CREW_NIGHT_HOURS_PER_SHIFT} ч на каждую смену "
    "(2 ч в день заступления, 22:00–24:00, + 6 ч на следующий день, 00:00–06:00); "
    "вне караулов — часы дня за каждый день с кодом «Н». "
    "В выходные и нерабочие праздничные дни (только официальные праздники и ручные "
    "праздники, без обычных суббот/воскресений): караульные — фактически отработанные "
    "часы праздничного дня (16 ч заступления + 8 ч сдачи); вне караулов — часы за «РВ» "
    "либо за «Я» в праздник. Оплачиваемые неявки К, Б, ОТ — по норме дня должности; "
    "в выходные и нерабочие праздничные дни К, Б, ОТ — только код, без часов."
)


def _fio_short(surname, name, patronymic):
    """'Иванов Иван Иванович' → 'Иванов И.И.' (как в форме Т-12)."""
    parts = [surname] if surname else []
    initials = "".join(part[0].upper() + "." for part in (name, patronymic) if part)
    if initials:
        parts.append(initials)
    return " ".join(parts)


def _month_norm(year, month, week_hours, holidays):
    """Норма часов месяца по производственному календарю (с учётом ручных
    праздников). То же правило, что в графике смен (колонка «Норма»);
    None — без нормы."""
    if not week_hours or week_hours <= 0:
        return None
    return round(calendar_month_norm(year, month, week_hours, holidays), 1)


def _vacation_days(db, year, month) -> dict:
    """{(person_id, 'YYYY-MM-DD'): 'ОТ'|'К'} — дни отпусков и командировок месяца.

    Отпуск заполняет пустые дни кодом «ОТ», командировка (vacations.vacation_type
    = «Командировка», добавляется в «Графике отпусков») — кодом «К».
    Периоды берутся за указанный год и, если месяц январь, за предыдущий
    (отпуск может переходить через границу года).
    """
    result = {}
    m_start = date(year, month, 1)
    m_end = date(year, month, calendar.monthrange(year, month)[1])
    years = {year}
    if month == 1:
        years.add(year - 1)
    for y in years:
        for row in db.get_vacations_for_year(y):
            pid = row[1]
            vtype = str(row[4]) if len(row) > 4 else ""
            code = "К" if vtype == "Командировка" else "ОТ"
            try:
                s = date.fromisoformat(str(row[2])[:10])
                e = date.fromisoformat(str(row[3])[:10])
            except ValueError:
                continue
            d = max(s, m_start)
            e2 = min(e, m_end)
            while d <= e2:
                result[(pid, d.isoformat())] = code
                d += timedelta(days=1)
    return result


def _rows_data(people, shifts, crews, positions, norms, holidays, year, month,
               days_limit=None, shifts_hours=None, prev_shifts=None,
               vacation_days=None):
    """Собирает строки табеля для людей — общая логика обоих режимов экспорта.

    days_limit — до какого числа включительно заполнять (например, 15 для
    табеля за первую половину месяца); None — весь месяц.
    shifts_hours — {(person_id, 'YYYY-MM-DD'): часы} введённые вручную.
    prev_shifts — смены ПРЕДЫДУЩЕГО месяца: караульный, заступивший в последний
    день месяца, «сдаёт» смену (8 ч) в первый день текущего (31.12 → 01.01).
    vacation_days — {(person_id, 'YYYY-MM-DD'): 'ОТ'} — дни отпусков (заполняют
    пустые дни месяца кодом ОТ; К, Б и ОТ считаются по норме дня, кроме
    выходных и нерабочих праздничных дней — там только код, без часов).
    Возвращает список словарей: fio, position, days {день: код}, hours_by_day,
    work_days, total1, total2, total_hours, night_hours, weekend_hours,
    overtime, absences, stored_hours, prev_shift_start.
    """
    full_days = calendar.monthrange(year, month)[1]
    days_in_month = min(full_days, days_limit) if days_limit else full_days
    # Сокращённые предпраздничные дни месяца (для сотрудников вне караулов —
    # на 1 ч меньше нормы дня).
    short_days = {d for d in range(1, days_in_month + 1)
                  if is_short(date(year, month, d))}
    shifts_hours = shifts_hours or {}
    prev_shifts = prev_shifts or {}
    vacation_days = vacation_days or {}
    # Сортировка как в графике смен: караул (пятидневка вверху), должность, ФИО.
    crew_order = {"К1": 1, "К2": 2, "К3": 3, "К4": 4}
    def _crew_key(pid):
        c = crews.get(pid, "")
        return 0 if not c else 1 + crew_order.get(c, 99)
    def _pos_key(pid):
        pos = (positions.get(pid, "") or "").lower()
        from app.core.database import DEFAULT_POSITIONS
        for i, name in enumerate(DEFAULT_POSITIONS):
            if pos.startswith(name.lower()) or name.lower() in pos:
                return i
        return len(DEFAULT_POSITIONS)
    people = sorted(people, key=lambda p: (_crew_key(p[0]), _pos_key(p[0]), " ".join(x for x in p[1:] if x)))
    rows = []
    for pid, sur, nm, pat in people:
        crew = crews.get(pid, "")
        position = positions.get(pid, "")
        # Часы за рабочий день по норме должности (40 ч/нед — 8, 36 — 7,2, 24 — 4,8).
        day_hours = noncrew_day_hours(norms.get(position or ""))
        shifts_by_day = {}
        work_days = 0
        absences = 0
        short_worked = 0
        for d in range(1, days_in_month + 1):
            day_str = f"{year:04d}-{month:02d}-{d:02d}"
            # Пустые дни, попадающие в отпуск, автоматически заполняются «ОТ».
            code = shifts.get((pid, day_str), "") or vacation_days.get((pid, day_str), "")
            if code:
                shifts_by_day[d] = code
                if code in WORK_CODES:
                    work_days += 1
                    if d in short_days:
                        short_worked += 1
                elif code in ABSENCE_CODES and not (crew and code == "ОВ"):
                    absences += 1
        # Ручные часы за день (выход в свой выходной и т.п.): заменяют расчётные
        # часы дня; для караульного такой день не порождает «следующий день».
        stored_hours = {
            d: shifts_hours[(pid, f"{year:04d}-{month:02d}-{d:02d}")]
            for d, code in shifts_by_day.items()
            if code in WORK_CODES
            and shifts_hours.get((pid, f"{year:04d}-{month:02d}-{d:02d}")) is not None
        }
        base_shifts = {d: c for d, c in shifts_by_day.items() if d not in stored_hours}
        hours_by_day = day_hours_for_month(base_shifts, bool(crew), days_in_month,
                                           short_days, day_hours)
        hours_by_day.update(stored_hours)
        # Числовые часы для итогов сохраняем; строковый формат «16/2»/«8/6»
        # применяем при записи в шаблон (см. _fill_row).
        base_work_days = work_days - len(stored_hours)
        base_short = sum(1 for d in base_shifts
                         if d in short_days and base_shifts[d] in WORK_CODES)
        total_hours = (month_hours(bool(crew), base_work_days,
                                   base_short if not crew else 0, day_hours)
                       + sum(stored_hours.values()))
        # Оплачиваемые нерабочие дни — К, Б, ОТ: считаются по норме дня
        # (8 ч / 7,2 ч) и входят в «отработано», но не в «Раб. дней».
        # В выходные и нерабочие праздничные дни (производственный календарь)
        # К, Б и ОТ ставятся кодом без часов: часы за такой день не
        # начисляются и в итоги не входят.
        for d, code in shifts_by_day.items():
            if code in PAID_ABSENCE_CODES:
                if is_dayoff(date(year, month, d), holidays):
                    continue
                hours_by_day[d] = hours_by_day.get(d, 0) + day_hours
                total_hours += day_hours
        # Караульный, заступивший в последний день ПРЕДЫДУЩЕГО месяца, сдаёт
        # смену (8 ч) в первый день текущего: 31.12 → 01.01.
        prev_shift_start = False
        if crew:
            prev_year = year - 1 if month == 1 else year
            prev_month = 12 if month == 1 else month - 1
            prev_last = calendar.monthrange(prev_year, prev_month)[1]
            prev_key = (pid, f"{prev_year:04d}-{prev_month:02d}-{prev_last:02d}")
            if prev_shifts.get(prev_key) in WORK_CODES:
                prev_shift_start = True
                hours_by_day[1] = hours_by_day.get(1, 0) + CREW_HOURS_NEXT_DAY
                total_hours += CREW_HOURS_NEXT_DAY
        if crew:
            # Каждая смена караульного («сутки через трое») включает 8 ночных часов
            # (22:00–06:00): 2 ч в день заступления («16/2») + 6 ч на следующий день («8/6»).
            night_hours = sum(
                CREW_NIGHT_HOURS_PER_SHIFT for code in shifts_by_day.values()
                if code in WORK_CODES
            )
            # Часы работы в нерабочие праздничные дни (только официальные
            # праздники календаря и ручные; обычные сб/вс не входят).
            weekend_hours = sum(
                hrs for d, hrs in hours_by_day.items()
                if is_holiday(date(year, month, d), holidays)
            )
            # ОВ — дополнительные выходные (оплачиваемые): в табеле показываются
            # как смена «16/2» + «8/6», но из отработанных часов ВЫЧИТАЮТСЯ
            # (24 ч за каждый ОВ). В hours_by_day и итоги половины ОВ не входит.
            ov_count = sum(1 for c in shifts_by_day.values() if c == "ОВ")
            total_hours -= CREW_HOURS_PER_SHIFT * ov_count
        else:
            night_hours = sum(
                day_hours for code in shifts_by_day.values() if code == "Н"
            )
            weekend_hours = sum(
                hours_by_day.get(d, 0) for d, code in shifts_by_day.items()
                if code in WORK_CODES and is_holiday(date(year, month, d), holidays)
            )
        norm_value = _month_norm(year, month, norms.get(position or ""), holidays)
        overtime = "—"
        if norm_value is not None:
            overtime = round(max(0.0, total_hours - norm_value), 1)
        rows.append({
            "fio": _fio_short(sur, nm, pat) or str(pid),
            "position": position,
            "days": shifts_by_day,
            "hours_by_day": hours_by_day,
            "work_days": work_days,
            # Итоги — до 0,1 ч: убирает хвосты float (108.00000000000003).
            "total1": round(sum(hours_by_day.get(d, 0)
                                for d in range(1, min(FIRST_HALF_DAYS, days_in_month) + 1)), 1),
            "total2": round(sum(hours_by_day.get(d, 0)
                                for d in range(FIRST_HALF_DAYS + 1, days_in_month + 1)), 1),
            "total_hours": round(total_hours, 1),
            "night_hours": round(night_hours, 1),
            "weekend_hours": round(weekend_hours, 1),
            "overtime": overtime,
            "absences": absences,
            "crew": bool(crew),
            "stored_hours": stored_hours,
            "prev_shift_start": prev_shift_start,
        })
    return rows


def day_hours_and_code(row_data, day, days_in_month):
    """Возвращает (часы, код) для дня сотрудника.

    Караульные: «16/2» в день заступления, «8/6» на следующий день,
    код «Я/Н» на оба дня смены (включая сдачу смены, начатой в последний
    день ПРЕДЫДУЩЕГО месяца). Если же на день сдачи смены поставлен
    нерабочий код (К, Б, ОТ и т.п.), он и показывается — с часами из
    hours_by_day (8 ч сдачи + норма дня для К/Б/ОТ в рабочий день; в
    выходной и праздник нормы дня нет). Вне караулов — часы
    из hours_by_day, код как есть. Ручные часы за день: верхняя ячейка —
    часы, нижняя — «Я». Выходной (В) — часы пустые, код «В».
    """
    is_crew = row_data.get("crew", False)
    days = row_data["days"]
    code = days.get(day, "")
    hours = None
    stored = row_data.get("stored_hours") or {}
    if day in stored:
        # Введённые вручную часы: в табеле верхняя строка — часы, нижняя — «Я».
        return f"{stored[day]:g}", "Я"
    if is_crew:
        # ОВ — как смена: 16/2 в день отметки и 8/6 на следующий день (код ОВ),
        # часы из «отработано» вычитаются в _rows_data.
        ov_starts = {dd for dd, cc in days.items() if cc == "ОВ"}
        if day in ov_starts:
            return "16/2", "ОВ"
        if (day - 1) in ov_starts:
            return "8/6", "ОВ"
        shift_starts = {dd for dd, cc in days.items() if cc and cc in WORK_CODES}
        is_shift_day = day in shift_starts
        is_day_after_shift = (day - 1) in shift_starts
        from_prev_month = day == 1 and row_data.get("prev_shift_start", False)
        if is_shift_day:
            hours = "16/2"
            code = "Я/Н"
        elif code and code != WEEKEND_CODE and code not in WORK_CODES:
            # Нерабочий код дня (К, Б, ОТ, ОД, У и т.п.) — показываем его
            # и в день сдачи смены: часы из hours_by_day (для дня сдачи туда
            # входят 8 ч сдачи, для К/Б/ОТ — ещё и норма дня).
            hours = row_data["hours_by_day"].get(day)
        elif is_day_after_shift or from_prev_month:
            hours = "8/6"
            code = "Я/Н"
        else:
            hours = row_data["hours_by_day"].get(day)
    else:
        hours = row_data["hours_by_day"].get(day)
    return hours, code


def build_t12_workbook(db, year, month, days_limit=None):
    """Собирает книгу Т-12 из данных БД (без Qt) — удобно для тестов.

    days_limit — до какого числа включительно заполнять (15 — табель за
    первую половину месяца); None — весь месяц.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    days_in_month = calendar.monthrange(year, month)[1]
    if days_limit:
        days_in_month = min(days_limit, days_in_month)
    people = db.get_all_people_brief()
    shifts = db.get_shifts_for_month(year, month)
    shifts_hours = db.get_shift_hours(year, month)
    prev_year = year - 1 if month == 1 else year
    prev_month = 12 if month == 1 else month - 1
    prev_shifts = db.get_shifts_for_month(prev_year, prev_month)
    crews = db.get_all_crews()
    positions = db.get_positions_map()
    norms = db.get_position_norms()
    holidays = set(db.get_holidays())
    vacation_days = _vacation_days(db, year, month)
    rows = _rows_data(people, shifts, crews, positions, norms, holidays, year, month,
                      days_limit=days_limit, shifts_hours=shifts_hours,
                      prev_shifts=prev_shifts, vacation_days=vacation_days)

    wb = Workbook()
    ws_info = wb.active
    ws_info.title = "Условные обозначения"

    bold = Font(bold=True)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    header_fill = PatternFill("solid", start_color="DDDDDD")
    thin = Side(style="thin", color="808080")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    start = date(year, month, 1)
    end = date(year, month, days_in_month)
    period = f"Отчетный период: с {start:%d.%m.%Y} по {end:%d.%m.%Y}"

    # ----- Лист «Условные обозначения» -----
    ws_info["A1"] = "Унифицированная форма № Т-12"
    ws_info["A1"].alignment = Alignment(horizontal="right")
    ws_info["A2"] = "Утверждена Постановлением Госкомстата России от 05.01.2004 № 1"
    ws_info["A2"].alignment = Alignment(horizontal="right")
    ws_info["A3"] = "Форма по ОКУД 0301007; по ОКПО ________"
    ws_info["A4"] = "(наименование организации)"
    subdivision = (db.get_schedule_setting(SUBDIVISION_SETTING_KEY, "") or "").strip()
    ws_info["A5"] = subdivision or "(наименование структурного подразделения)"
    ws_info["A6"] = f"Номер документа ________   Дата составления ________   {period}"
    ws_info["A7"] = "ТАБЕЛЬ учета рабочего времени и расчета оплаты труда"
    ws_info["A7"].font = Font(bold=True, size=12)
    ws_info["A8"] = "УСЛОВНЫЕ ОБОЗНАЧЕНИЯ (постановление Госкомстата РФ № 1 от 05.01.2004)"
    ws_info["A8"].font = bold
    for col, header in enumerate(("Код", "Цифровой код", "Наименование", "Рабочий день"), start=1):
        cell = ws_info.cell(row=9, column=col, value=header)
        cell.font = bold
        cell.fill = header_fill
        cell.border = border
        cell.alignment = center
    for row_idx, (code, num, name, is_work, _color) in enumerate(SHIFT_CODES, start=10):
        values = (code, num, name, "да" if is_work else "нет")
        for col, value in enumerate(values, start=1):
            cell = ws_info.cell(row=row_idx, column=col, value=value)
            cell.border = border
            cell.alignment = left if col == 3 else center
    rules_row = 10 + len(SHIFT_CODES) + 1
    ws_info.merge_cells(start_row=rules_row, start_column=1,
                        end_row=rules_row, end_column=4)
    cell = ws_info.cell(row=rules_row, column=1, value=HOURS_RULES)
    cell.alignment = left
    ws_info.row_dimensions[rules_row].height = 30
    for col, width in zip(range(1, 5), (10, 14, 58, 14)):
        ws_info.column_dimensions[get_column_letter(col)].width = width


    # ----- Лист «Табель Т-12 …» -----
    num_col, fio_col, pos_col = 1, 2, 3
    day_first = 4
    # Одна колонка на день месяца: в верхней строке сотрудника — часы,
    # в нижней — буквенный код (см. _write_employee_rows).
    day_cols = [day_first + (d - 1) for d in range(1, days_in_month + 1)]
    day_last = day_cols[-1]
    total1_col = day_last + 1
    total2_col = total1_col + 1
    all_col = total2_col + 1
    worked_col = all_col + 1
    night_col = worked_col + 1
    weekend_col = night_col + 1
    overtime_col = weekend_col + 1
    absence_col = overtime_col + 1
    last_col = absence_col

    ws = wb.create_sheet(f"Табель Т-12 {MONTH_NAMES[month - 1]} {year}")
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last_col)
    title = ws.cell(row=1, column=1,
                    value="ТАБЕЛЬ учета рабочего времени и расчета оплаты труда")
    title.font = Font(bold=True, size=13)
    title.alignment = center
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=last_col)
    ws.cell(row=2, column=1, value="Форма по ОКУД 0301007; по ОКПО ________").alignment = left
    ws.merge_cells(start_row=3, start_column=1, end_row=3, end_column=last_col)
    ws.cell(row=3, column=1,
            value=f"Номер документа ________   Дата составления ________   {period}").alignment = left

    # Шапка — строки 4..6: столбцы сотрудника и итогов объединены по вертикали
    # на все три строки, в сетке дней строка 4 — общий заголовок, а числа
    # месяца занимают строки 5–6 (тоже объединены по вертикали).
    ws.merge_cells(start_row=4, start_column=day_first,
                   end_row=4, end_column=day_last)
    ws.cell(row=4, column=day_first,
            value="Отметки о явках и неявках по числам месяца "
                  "(верхняя строка — часы, нижняя — код)")
    for col, text in (
        (num_col, "№ по\nпорядку"),
        (fio_col, "Фамилия, инициалы"),
        (pos_col, "Должность"),
        (total1_col, "Итого отработано за I половину месяца (часов)"),
        (total2_col, "Итого отработано за II половину месяца (часов)"),
        (all_col, "Всего за месяц (часов)"),
        (worked_col, "Раб.\nдней"),
        (night_col, "В ночное время (часов)"),
        (weekend_col, "В выходные и нерабочие праздничные дни (часов)"),
        (overtime_col, "Сверх установленной нормы (часов)"),
        (absence_col, "Неявки\n(дней)"),
    ):
        ws.cell(row=4, column=col, value=text)
        ws.merge_cells(start_row=4, start_column=col,
                       end_row=6, end_column=col)
    for d in range(1, days_in_month + 1):
        c = day_cols[d - 1]
        ws.merge_cells(start_row=5, start_column=c, end_row=6, end_column=c)
        ws.cell(row=5, column=c, value=d)
    for r in (4, 5, 6):
        for c in range(1, last_col + 1):
            cell = ws.cell(row=r, column=c)
            cell.font = Font(bold=True, size=9)
            cell.fill = header_fill
            cell.border = border
            cell.alignment = center
    # Выходные и нерабочие праздничные дни месяца — жёлтая заливка: число
    # в шапке и ячейки дня у сотрудников (часы сверху, код снизу).
    weekend_cols = [day_cols[d - 1] for d in range(1, days_in_month + 1)
                    if is_dayoff(date(year, month, d), holidays)]
    for d in range(1, days_in_month + 1):
        day_cell = ws.cell(row=5, column=day_cols[d - 1])
        if day_cols[d - 1] in weekend_cols:
            day_cell.fill = PatternFill("solid", start_color=WEEKEND_FILL_COLOR)
        if holiday_name(date(year, month, d)) or f"{month:02d}-{d:02d}" in holidays:
            day_cell.font = Font(bold=True, size=9, color="C00000")

    # Описание таблицы для _write_employee_rows: одна колонка на день месяца,
    # итоги — по одной колонке.
    block = {
        "num_col": num_col,
        "fio_col": fio_col,
        "pos_col": pos_col,
        "day_cols": day_cols,
        "hours_cols": [None] * days_in_month,
        "totals": {
            "total1": (total1_col,),
            "total2": (total2_col,),
            "total_all": (all_col,),
            "work_days": (worked_col,),
            "night": (night_col,),
            "weekend": (weekend_col,),
            "overtime": (overtime_col,),
            "absence": (absence_col,),
        },
    }
    # Каждый сотрудник — две строки Excel: верхняя — только часы, нижняя —
    # только буквенные коды; столбцы № / ФИО / должность / итоги объединены
    # по вертикали на эти две строки и выровнены по центру.
    for idx, row_data in enumerate(rows):
        row_top = 7 + idx * 2
        _write_employee_rows(ws, block, row_top, row_top + 1, idx + 1,
                             row_data, days_in_month, border=border,
                             weekend_cols=weekend_cols)
        ws.row_dimensions[row_top].height = 18
        ws.row_dimensions[row_top + 1].height = 18

    ws.column_dimensions["A"].width = 8
    ws.column_dimensions["B"].width = 30
    ws.column_dimensions["C"].width = 20
    for col in day_cols:
        ws.column_dimensions[get_column_letter(col)].width = 8
    for col in (total1_col, total2_col, all_col, worked_col, night_col,
                weekend_col, overtime_col, absence_col):
        ws.column_dimensions[get_column_letter(col)].width = 12
    ws.freeze_panes = f"{get_column_letter(day_first)}7"
    return wb



def _normalize(text):
    """Текст для сравнения заголовков: нижний регистр, без переносов и пробелов.

    Убираем дефисы переноса слов по строкам («отрабо-тано» → «отработано»),
    иначе заголовки формы с переносами не совпадут с ключевыми словами.
    """
    return " ".join(str(text).lower().replace("-", "").split())


# Ключевые слова шапки Т-12 → имя колонки итога в блоке.
# «за i »/«за ii » (с пробелом) — чтобы «I» не совпадало с началом «II».
_TOTAL_MARKERS = (
    ("за i ", "total1"),
    ("за ii ", "total2"),
    ("всего за месяц", "total_all"),
    ("итого отработано в месяц", "total_all"),
    ("в ночное время", "night"),
    ("в выходные", "weekend"),
    ("сверх установленной", "overtime"),
    ("итого переработки", "overtime"),
    ("неявок", "absence"),
    ("неявки", "absence"),
    ("раб. дней", "work_days"),
)


def _find_day_rows(ws, days_in_month):
    """(row, day_cols, extra_cols) — строки с номерами дней 1..N.

    Шаг колонок может быть неравномерным (в форме 50 ПСЧ между 15-м и 16-м
    днём стоит итог за первую половину), поэтому важна только возрастающая
    последовательность 1..N. extra_cols — колонки дней N+1..31, если шаблон
    рассчитан на 31 день (их тоже надо очищать).
    """
    found = []
    for r in range(1, ws.max_row + 1):
        by_value = {}
        for c in range(1, ws.max_column + 1):
            v = ws.cell(row=r, column=c).value
            if isinstance(v, int) and 1 <= v <= 31:
                by_value[v] = c
        if not by_value or any(v not in by_value for v in range(1, days_in_month + 1)):
            continue
        cols = [by_value[v] for v in range(1, days_in_month + 1)]
        if len(set(cols)) == len(cols):
            extra = [by_value[v] for v in range(days_in_month + 1, 32) if v in by_value]
            found.append((r, cols, extra))
    return found


def template_day_capacity(template_path):
    """Сколько дней месяца (1..N) умещает шаблон Т-12; 0 — форма не найдена.

    Нужно, чтобы решить, поместится ли месяц с большим числом дней в шаблон
    с меньшим (например, 31 день декабря в образец 50 ПСЧ на 30 дней):
    физически в шаблоне нет колонок для лишних дней.
    """
    from openpyxl import load_workbook

    wb = load_workbook(template_path)
    capacity = 0
    for ws in wb.worksheets:
        for r in range(1, ws.max_row + 1):
            by_value = {}
            for c in range(1, ws.max_column + 1):
                v = ws.cell(row=r, column=c).value
                if isinstance(v, int) and 1 <= v <= 31:
                    by_value[v] = c
            if not by_value:
                continue
            # Строка дней — только если над ней есть заголовок «Фамилия»
            # (иначе за последовательность 1..N можно принять колонку «№»).
            label_found = False
            for rr in range(r - 1, max(1, r - 8), -1):
                for c in range(1, ws.max_column + 1):
                    v = ws.cell(row=rr, column=c).value
                    if isinstance(v, str) and "фамилия" in _normalize(v):
                        label_found = True
                        break
                if label_found:
                    break
            if not label_found:
                continue
            n = 0
            while n + 1 in by_value:
                n += 1
            capacity = max(capacity, n)
    wb.close()
    return capacity


def template_fits(template_path, days_in_month):
    """True, если шаблон Т-12 умещает столько дней, сколько в месяце.

    Если шаблон короче месяца, табель строится программной формой —
    в ней колонок дней ровно столько, сколько в месяце.
    """
    return template_day_capacity(template_path) >= days_in_month


def _find_hours_cols(ws, day_cols, hrow):
    """Колонки «часы» рядом с номерами дней (для шаблонов в одну строку).

    В шаблонах типа Шаблон_Т-12_с_метками.xlsx под числом месяца стоят две
    подколонки — «код» и «часы»; для каждого дня возвращается колонка «часы»
    (или None, если подколонок нет).
    """
    if hrow + 1 > ws.max_row:
        return [None] * len(day_cols)
    cols = []
    for col in day_cols:
        nxt = ws.cell(row=hrow + 1, column=col + 1).value
        if isinstance(nxt, str) and _normalize(nxt) == "часы":
            cols.append(col + 1)
        else:
            cols.append(None)
    return cols


def _find_blocks(ws, days_in_month):
    """Блоки таблицы Т-12 на листе (их может быть несколько).

    Возвращает список словарей: day_cols, extra_cols, fio_col, pos_col,
    num_col, data_rows, totals.
    """
    blocks = []
    for hrow, day_cols, extra in _find_day_rows(ws, days_in_month):
        fio_col = pos_col = num_col = None
        label_row = None
        for r in range(hrow - 1, max(1, hrow - 8), -1):
            for c in range(1, ws.max_column + 1):
                v = ws.cell(row=r, column=c).value
                if v is None:
                    continue
                t = _normalize(v)
                if "фамилия" in t and fio_col is None:
                    fio_col = c
                elif ("должность" in t or "табельный номер" in t) and pos_col is None:
                    # «elif», чтобы ячейка с «Фамилия, инициалы, должность»
                    # не стала одновременно и fio_col, и pos_col.
                    pos_col = c
                if "номер по порядку" in t and num_col is None:
                    num_col = c
            if fio_col is not None:
                label_row = r
                break
        if label_row is None:
            continue  # без «Фамилия» над днями — это не таблица Т-12
        num_col = num_col or 1
        totals = {}
        for r in range(label_row, min(ws.max_row, hrow + 3) + 1):
            for c in range(1, ws.max_column + 1):
                v = ws.cell(row=r, column=c).value
                if v is None:
                    continue
                t = _normalize(v)
                for key, name in _TOTAL_MARKERS:
                    if key in t:
                        cols = totals.setdefault(name, [])
                        if c not in cols:
                            cols.append(c)
        data_rows = []  # строки с ФИО; в парных шаблонах у сотрудника две
                        # строки — коды и отработанные часы
        paired = False
        empty_run = 0
        r = hrow + 1
        while r <= ws.max_row:
            fio_v = ws.cell(row=r, column=fio_col).value
            if (isinstance(fio_v, str) and "фамилия" in _normalize(fio_v)
                    and "{{" not in fio_v):
                break  # заголовок следующего блока или подписи
            if isinstance(fio_v, str) and sum(ch.isalpha() for ch in fio_v) >= 2:
                if r + 1 <= ws.max_row:
                    nxt = ws.cell(row=r + 1, column=fio_col).value
                    has_day = any(
                        ws.cell(row=r + 1, column=c).value not in (None, "")
                        for c in day_cols)
                    no_fio = not (isinstance(nxt, str)
                                  and sum(ch.isalpha() for ch in nxt) >= 2)
                    # Парные шаблоны: ФИО объединено по вертикали на две строки
                    # (программная форма, образец 50 ПСЧ) либо во второй строке
                    # есть отметки о явках, а ФИО нет.
                    fio_rng = _merged_range_at(ws, r, fio_col)
                    if (fio_rng is not None and fio_rng.min_row == r
                            and fio_rng.max_row == r + 1):
                        paired = True
                    elif no_fio and has_day:
                        paired = True
                data_rows.append(r)
                empty_run = 0
            else:
                if data_rows:
                    empty_run += 1
                    if empty_run >= 2:
                        break
            r += 1
        # В форме Т-12 отметки и часы — две строки на сотрудника; если блок
        # парный, кодовая строка — всегда следующая (даже если в шаблоне пустая).
        data_rows = [(row, row + 1) if paired else (row, row) for row in data_rows]
        blocks.append({
            "day_cols": day_cols,
            "day_row": hrow,
            "extra_cols": extra,
            "hours_cols": _find_hours_cols(ws, day_cols, hrow),
            "fio_col": fio_col,
            "pos_col": pos_col,
            "num_col": num_col,
            "data_rows": data_rows,
            "totals": totals,
        })
    return blocks



def _merged_range_at(ws, row, col):
    """Объединённый диапазон, накрывающий ячейку (row, col), или None."""
    for rng in ws.merged_cells.ranges:
        if rng.min_row <= row <= rng.max_row and rng.min_col <= col <= rng.max_col:
            return rng
    return None


def _cell_writable(ws, row, col):
    """True, если ячейка — не «хвост» объединённого диапазона (можно писать).

    В форме 50 ПСЧ ячейка дня объединена на 4 колонки: код пишется в её
    левую (якорную) ячейку, а соседние — только для чтения.
    """
    rng = _merged_range_at(ws, row, col)
    return rng is None or (row == rng.min_row and col == rng.min_col)


def _write_employee_rows(ws, block, row_top, row_bottom, number, row_data,
                         days_in_month, border=None, weekend_cols=None):
    """Записывает данные сотрудника в две строки Excel.

    Верхняя строка (row_top) — только отработанные часы (у выходного пустая),
    нижняя (row_bottom) — только буквенные коды. Ячейки дней по вертикали не
    объединяются: между верхней и нижней ячейкой дня остаётся обычная
    горизонтальная граница. Остальные столбцы сотрудника (№, ФИО, должность,
    итоги за I/II половину, всего за месяц, ночные, переработка) объединяются
    по вертикали на две строки и выравниваются по центру.

    block — описание таблицы (num_col, fio_col, pos_col, day_cols, totals,
    hours_cols); border — рамка для программной формы, в шаблоне передаётся
    None (рамки уже нарисованы в самом шаблоне). weekend_cols — колонки
    выходных и нерабочих праздничных дней месяца: их ячейки заливаются
    жёлтым (WEEKEND_FILL_COLOR).
    """
    from openpyxl.styles import Alignment, PatternFill

    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    # Ячейки дней (часы/коды) — без переноса по словам: значения вида «16/2»
    # обязаны оставаться в одну строку.
    center_line = Alignment(horizontal="center", vertical="center",
                            wrap_text=False)
    two_rows = row_bottom != row_top

    def put_merged(col, value):
        """Столбец сотрудника: объединяем две строки по вертикали."""
        if col is None:
            return
        rng = _merged_range_at(ws, row_top, col)
        if rng is not None:
            # Шаблон уже объединил ячейки (например, на две строки) — пишем
            # в левую верхнюю ячейку диапазона, если он принадлежит этому
            # сотруднику.
            if rng.min_row in (row_top, row_bottom):
                cell = ws.cell(row=rng.min_row, column=rng.min_col)
                cell.value = value
                cell.alignment = center
            return
        if two_rows:
            ws.merge_cells(start_row=row_top, start_column=col,
                           end_row=row_bottom, end_column=col)
        cell = ws.cell(row=row_top, column=col, value=value)
        cell.alignment = center
        if border is not None:
            for r in (row_top, row_bottom):
                ws.cell(row=r, column=col).border = border

    def put_cell(row, col, value, wrap=False):
        """Обычная (не объединённая) ячейка дня — по центру, с рамкой.

        По умолчанию без переноса по словам: значения вида «16/2» должны
        оставаться в одну строку. wrap=True — только там, где часы и код
        специально разделены переводом строки внутри одной ячейки.
        """
        if _cell_writable(ws, row, col):
            cell = ws.cell(row=row, column=col, value=value)
            cell.alignment = center if wrap else center_line
            if border is not None:
                cell.border = border

    put_merged(block["num_col"], number)
    put_merged(block["fio_col"], row_data["fio"])
    put_merged(block["pos_col"], row_data["position"])

    hours_cols = block.get("hours_cols") or [None] * days_in_month
    for d in range(1, days_in_month + 1):
        col = block["day_cols"][d - 1]
        hours, code = day_hours_and_code(row_data, d, days_in_month)
        # «8.0» → «8», «7.2» → «7.2»; строки вида «16/2» не трогаем.
        hours_text = None
        if hours is not None:
            hours_text = hours if isinstance(hours, str) else f"{hours:g}"
        if two_rows:
            # Две строки сотрудника: верхняя — часы, нижняя — код.
            put_cell(row_top, col, hours_text)
            put_cell(row_bottom, col, code or None)
        elif hours_cols[d - 1] is not None:
            # Шаблон в одну строку с подколонками «код» и «часы».
            put_cell(row_top, col, code or None)
            put_cell(row_top, hours_cols[d - 1], hours_text)
        else:
            # Одна строка и одна колонка на день — часы и код разнести некуда;
            # пишем оба значения в одну ячейку через перенос строки.
            parts = [p for p in (hours_text or "", code or "") if p]
            text = "\n".join(parts) if parts else None
            put_cell(row_top, col, text,
                     wrap=bool(text and "\n" in text))

    # Выходные и нерабочие праздничные дни месяца — жёлтый фон ячеек дня
    # (часы сверху, код снизу; в однострочных шаблонах — одна ячейка).
    if weekend_cols:
        fill = PatternFill("solid", start_color=WEEKEND_FILL_COLOR)
        for col in weekend_cols:
            for r in (row_top, row_bottom):
                ws.cell(row=r, column=col).fill = fill

    values = {
        "total1": row_data["total1"],
        "total2": row_data["total2"],
        "total_all": row_data["total_hours"],
        "work_days": row_data["work_days"],
        "night": row_data["night_hours"],
        "weekend": row_data["weekend_hours"],
        "overtime": row_data["overtime"],
        "absence": row_data["absences"],
    }
    for name, cols in block["totals"].items():
        if name not in values:
            continue
        for col in cols:
            put_merged(col, values[name])


def _clear_row(ws, row, block):
    """Очищает строку данных целиком (данные прежнего табеля удаляются)."""
    for c in range(1, ws.max_column + 1):
        if _cell_writable(ws, row, c):
            ws.cell(row=row, column=c).value = None


def _fill_row(ws, row, codes_row, block, number, row_data, days_in_month,
              weekend_cols=None):
    """Записывает данные сотрудника в шаблон Т-12.

    row — верхняя строка сотрудника, codes_row — нижняя строка отметок. В
    парных шаблонах (программная форма, образец 50 ПСЧ) это две разные строки
    Excel: часы — сверху, коды — снизу; в простых шаблонах codes_row == row, и
    значения записываются в одну строку (код и часы разносятся по подколонкам
    «код»/«часы», если они есть в шаблоне). weekend_cols — колонки выходных и
    нерабочих праздничных дней месяца (заливаются жёлтым).
    """
    _write_employee_rows(ws, block, row, codes_row, number, row_data,
                         days_in_month, weekend_cols=weekend_cols)



def _below_merged(ws, row, col):
    """Ячейка под (row, col): следующий ряд того же столбца (с учётом слияний)."""
    for rng in ws.merged_cells.ranges:
        if rng.min_row == row and rng.min_col == col:
            return ws.cell(row=rng.max_row + 1, column=rng.min_col)
    if row < ws.max_row:
        return ws.cell(row=row + 1, column=col)
    return None


def _fill_period(wb, start, end):
    """Заполняет «с …» и «по …» отчётного периода в титульном блоке."""
    ws = wb.worksheets[0]
    for r in range(1, min(ws.max_row, 30) + 1):
        for c in range(1, ws.max_column + 1):
            v = ws.cell(row=r, column=c).value
            if not isinstance(v, str) or v.strip() not in ("с", "по"):
                continue
            target = _below_merged(ws, r, c)
            if target is not None:
                target.value = f"{start if v.strip() == 'с' else end:%d.%m.%Y}"


def period_text(start, end) -> str:
    """Фраза отчётного периода для тега {{Период}}:
    «за период с 01 по 30 Сентябрь 2026 г.»."""
    return (f"за период с {start.day:02d} по {end.day:02d} "
            f"{MONTH_NAMES[start.month - 1]} {start.year} г.")


def _fill_tags(wb, start, end, subdivision):
    """Заменяет теги {{Период}} и {{Подразделение}} во всех ячейках книги."""
    period = period_text(start, end)
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if not isinstance(v, str) or "{{" not in v:
                    continue
                text = v
                if PERIOD_TAG in text:
                    text = text.replace(PERIOD_TAG, period)
                if subdivision and SUBDIVISION_TAG in text:
                    text = text.replace(SUBDIVISION_TAG, subdivision)
                if text != v:
                    cell.value = text


def _fill_subdivision(wb, subdivision):
    """Заполняет поле «Структурное подразделение» формы Т-12.

    Поддерживаются три вида шаблонов:
    - маска «Структурное подразделение: ______» — заполняются подчёркивания;
    - заглушка «(наименование структурного подразделения)» (образец 50 ПСЧ);
    - подпись и пустая ячейка значения справа.
    """
    if not subdivision:
        return
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if not isinstance(v, str):
                    continue
                # «подраздел» — общий корень всех форм («Структурное подразделение»,
                # «(наименование структурного подразделения)» и т.п.).
                if "подраздел" not in _normalize(v):
                    continue
                text = str(v)
                if "__" in text:
                    # Маска-подчёркивания в конце текста (подразделение в конце);
                    # пробел перед маской сохраняется.
                    new = re.sub(r"_{2,}\s*$", subdivision, text)
                    if new != text:
                        cell.value = new
                        continue
                if "наименование" in _normalize(text) and "(" in text:
                    cell.value = subdivision
                    continue
                if subdivision not in text:
                    target = ws.cell(row=cell.row, column=cell.column + 1)
                    if target.value in (None, ""):
                        target.value = subdivision


def fill_template(db, year, month, template_path, days_limit=None):
    """Заполняет копию шаблона Т-12 данными из БД; возвращает Workbook.

    days_limit — до какого числа включительно заполнять (15 — табель за
    первую половину месяца, дни 16+ скрываются); None — весь месяц.
    Структура ищется по заголовкам, поэтому шаблоном может быть как результат
    build_t12_workbook, так и любой файл формы Т-12 (например, образец 50 ПСЧ).
    """
    from openpyxl import load_workbook

    days_in_month = calendar.monthrange(year, month)[1]
    if days_limit:
        days_in_month = min(days_limit, days_in_month)
    people = db.get_all_people_brief()
    shifts = db.get_shifts_for_month(year, month)
    shifts_hours = db.get_shift_hours(year, month)
    prev_year = year - 1 if month == 1 else year
    prev_month = 12 if month == 1 else month - 1
    prev_shifts = db.get_shifts_for_month(prev_year, prev_month)
    crews = db.get_all_crews()
    positions = db.get_positions_map()
    norms = db.get_position_norms()
    holidays = set(db.get_holidays())
    vacation_days = _vacation_days(db, year, month)
    rows = _rows_data(people, shifts, crews, positions, norms, holidays, year, month,
                      days_limit=days_limit, shifts_hours=shifts_hours,
                      prev_shifts=prev_shifts, vacation_days=vacation_days)

    wb = load_workbook(template_path)
    all_blocks = []
    for ws in wb.worksheets:
        all_blocks.extend((ws, block) for block in _find_blocks(ws, days_in_month))
    if not all_blocks:
        raise ValueError(
            "В шаблоне не найдена таблица Т-12: не вижу строку с номерами дней "
            "и колонку «Фамилия». Выберите файл формы Т-12.")
    available = sum(len(block["data_rows"]) for _ws, block in all_blocks)
    if len(rows) > available:
        raise ValueError(
            f"В шаблоне {available} строк для сотрудников, а нужно {len(rows)}. "
            "Добавьте строки в шаблон или исключите лишних людей.")

    start = date(year, month, 1)
    end = date(year, month, days_in_month)
    _fill_period(wb, start, end)
    subdivision = (db.get_schedule_setting(SUBDIVISION_SETTING_KEY, "") or "").strip()
    _fill_tags(wb, start, end, subdivision)
    _fill_subdivision(wb, subdivision)

    for ws, block in all_blocks:
        for row, codes_row in block["data_rows"]:
            _clear_row(ws, row, block)
            if codes_row != row:
                _clear_row(ws, codes_row, block)
    # Выходные и нерабочие праздничные дни месяца — жёлтая заливка: числа в
    # шапке (строка дней) и ячейки дня у сотрудников.
    from openpyxl.styles import PatternFill
    weekend_days = [d for d in range(1, days_in_month + 1)
                    if is_dayoff(date(year, month, d), holidays)]
    number = 0
    for ws, block in all_blocks:
        weekend_cols = [block["day_cols"][d - 1] for d in weekend_days]
        day_row = block.get("day_row")
        if day_row:
            fill = PatternFill("solid", start_color=WEEKEND_FILL_COLOR)
            for col in weekend_cols:
                ws.cell(row=day_row, column=col).fill = fill
        for row, codes_row in block["data_rows"]:
            if number >= len(rows):
                break
            _fill_row(ws, row, codes_row, block, number + 1, rows[number],
                      days_in_month, weekend_cols=weekend_cols)
            number += 1

    # Месяц короче шаблона (например, февраль в шаблоне на 31 день): лишние
    # колонки дней после последнего числа месяца скрываются, а не остаются
    # пустыми (в Шаблоне с подколонками «код/часы» скрывается и колонка часов).
    # В форме 50 ПСЧ ячейка дня объединена на несколько колонок (например, на
    # 4) — скрываются ВСЕ колонки объединённого дня, иначе остаются пустые
    # столбцы и «неиспользуемые» числа визуально не исчезают.
    from openpyxl.utils import get_column_letter
    for ws, block in all_blocks:
        extra = block["extra_cols"]
        if not extra:
            continue
        first_data_row = block["data_rows"][0][0]
        hours_cols = _find_hours_cols(ws, extra, first_data_row - 1)
        day_row = block.get("day_row")
        for day_col, hours_col in zip(extra, hours_cols):
            cols_to_hide = {day_col}
            if day_row:
                rng = _merged_range_at(ws, day_row, day_col)
                if rng is not None:
                    cols_to_hide.update(range(rng.min_col, rng.max_col + 1))
            if hours_col is not None:
                cols_to_hide.add(hours_col)
            for col in cols_to_hide:
                ws.column_dimensions[get_column_letter(col)].hidden = True
    return wb


def timesheet_filename(db, year, month, first_half=False) -> str:
    """Имя файла табеля: «{Часть} табель учета рабочего времени на 2 листа
    с 1 по {день} {Месяц} {год} года.xlsx» (для первой половины — «по 15»).

    Номер части («50 ПСЧ») берётся из настройки «Часть» (если не задана —
    из «Подразделения»); при пустых настройках — прежний формат.
    """
    part = (db.get_schedule_setting(PART_SETTING_KEY, "") or "").strip()
    subdivision = (db.get_schedule_setting(SUBDIVISION_SETTING_KEY, "") or "").strip()
    prefix = part or subdivision
    if not prefix:
        return f"Табель_Т-12_{year}_{month:02d}.xlsx"
    days_in_month = calendar.monthrange(year, month)[1]
    end_day = FIRST_HALF_DAYS if first_half else days_in_month
    month_gen = _MONTH_GENITIVE[month - 1].capitalize()
    return (f"{prefix} табель учета рабочего времени на 2 листа "
            f"с 1 по {end_day} {month_gen} {year} года.xlsx")


def get_export_path(db, parent, year, month, first_half=False):
    """Диалог выбора пути для табеля Т-12 (работает только в главном потоке UI)."""
    from PyQt6.QtWidgets import QFileDialog

    path, _filter = QFileDialog.getSaveFileName(
        parent, "Сохранить табель (форма Т-12)",
        timesheet_filename(db, year, month, first_half=first_half),
        "Книга Excel (*.xlsx)")
    return path


def save_timesheet(db, year, month, path, first_half=False):
    """Строит и сохраняет книгу Т-12 по готовому пути; возвращает (путь, fell_back).

    Может вызываться из фонового потока (формирование табеля не должно
    блокировать интерфейс). fell_back=True — выбранный шаблон короче месяца,
    сохранена программная форма.
    """
    template = db.get_schedule_setting(TEMPLATE_SETTING_KEY, "")
    using_template = bool(template and os.path.exists(template))
    days_in_month = calendar.monthrange(year, month)[1]
    days_limit = FIRST_HALF_DAYS if first_half else None
    if days_limit:
        days_in_month = min(days_limit, days_in_month)
    fell_back = False
    if using_template:
        if not template_fits(template, days_in_month):
            # Шаблон физически короче месяца — программная форма с числом
            # колонок дней, совпадающим с числом дней месяца.
            wb = build_t12_workbook(db, year, month, days_limit=days_limit)
            fell_back = True
        else:
            wb = fill_template(db, year, month, template, days_limit=days_limit)
    else:
        wb = build_t12_workbook(db, year, month, days_limit=days_limit)
    wb.save(path)
    logger.info("Табель Т-12 сохранён: %s (режим: %s%s)", path,
                "первая половина месяца, " if first_half else "",
                "программная форма (шаблон короче месяца)" if fell_back else
                ("шаблон" if using_template else "программная форма"))
    return path, fell_back


def export_timesheet(db, year, month, parent=None, first_half=False):
    """Диалог сохранения и запись книги Т-12; возвращает (путь, fell_back).

    first_half=True — табель только за первую половину месяца (1–15-е):
    в программной форме 15 колонок дней, в шаблоне дни 16+ скрываются.
    Для UI используйте get_export_path + save_timesheet в фоновом потоке,
    чтобы не блокировать окно на время формирования.
    """
    path = get_export_path(db, parent, year, month, first_half=first_half)
    if not path:
        return "", False
    return save_timesheet(db, year, month, path, first_half=first_half)

