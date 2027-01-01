"""Формирование рапорта/заявления на отпуск по шаблону Word (.docx).

Движок шаблонов общий с модулем «Люди» (app/people/people_export.py): метки
периода отпуска добавляются к меткам карточки сотрудника ({{ФИО}},
{{ФИОродительный}}, {{Должность}} и т. д.), поэтому в одном шаблоне можно
использовать и данные человека, и данные отпуска.

Путь к шаблону хранится в schedule_settings ключом 'vacation_report_template'
(«Настройки приложения» → «Шаблон рапорта на отпуск (.docx)»).
"""
import logging
import os
from datetime import date

from app.core.database import DatabaseManager
from app.people.people_export import _norm, collect_person_values, fill_docx_template
from app.people.people_utils import format_date_display
from app.vacation.vacation_dialog import (
    BUSINESS_TRIP_TYPE, days_between_iso, dominant_vacation_type,
)

logger = logging.getLogger(__name__)

# Ключ настройки с путём к файлу-шаблону рапорта на отпуск (schedule_settings).
VACATION_TEMPLATE_KEY = "vacation_report_template"

# Подсказка для окна настроек: какие метки можно использовать в шаблоне рапорта
VACATION_PLACEHOLDER_HELP = (
    "Метки периода отпуска: {{ОтпускНачало}} (05.06.2026), {{ОтпускОкончание}} (18.06.2026), "
    "{{ОтпускДней}} (всего дней отпуска), {{ОтпускКалендарныхДней}}, "
    "{{ОтпускОсновнойДней}}, {{ОтпускВредностьДней}}, {{ОтпускДопДней}}, "
    "{{ОтпускНенормДней}}, {{ОтпускВид}} (Основной, Вредность, …), {{ОтпускГод}}, "
    "{{ОтпускПримечание}}, {{Подразделение}}, {{Дата}} (дата формирования). "
    "Также доступны все метки карточки сотрудника: {{ФИО}}, {{ФамилияИнициалы}}, "
    "{{ФИОродительный}}, {{Должность}}, паспорт, СНИЛС и т. д."
)


def _is_business_trip(period) -> bool:
    """Период — командировка (тот же признак, что is_business_trip на графике).

    Проверка продублирована здесь, чтобы модуль экспорта не зависел от
    Qt-страницы «График отпусков».
    """
    return len(period) > 3 and str(period[3] or "") == BUSINESS_TRIP_TYPE


def collect_vacation_values(db: DatabaseManager, person_id: int, period: tuple) -> dict:
    """Значения меток для рапорта: карточка сотрудника + выбранный период отпуска.

    period — запись из БД: (id, start_date, end_date, vacation_type, note,
    main_days, harmful_days, extra_days, irregular_days).
    """
    values = dict(collect_person_values(db, person_id))

    (_vid, start_iso, end_iso, vac_type, note,
     main_days, harmful_days, extra_days, irregular_days) = tuple(period[:9])
    main_days = int(main_days or 0)
    harmful_days = int(harmful_days or 0)
    extra_days = int(extra_days or 0)
    irregular_days = int(irregular_days or 0)
    total_days = main_days + harmful_days + extra_days + irregular_days
    calendar_days = days_between_iso(start_iso, end_iso)
    try:
        start_year = str(date.fromisoformat(str(start_iso)[:10]).year)
    except ValueError:
        start_year = str(start_iso or "")[:4]

    raw = {
        "отпускначало": format_date_display(start_iso),
        "отпускокончание": format_date_display(end_iso),
        "отпускдней": total_days or calendar_days,
        "отпусккалендарныхдней": calendar_days,
        "отпускосновнойдней": main_days,
        "отпусквредностьдней": harmful_days,
        "отпускдопдней": extra_days,
        "отпускненормдней": irregular_days,
        "отпусквид": str(vac_type or "") or dominant_vacation_type(
            main_days, harmful_days, extra_days, irregular_days),
        "отпускгод": start_year,
        "отпускпримечание": note or "",
        "подразделение": db.get_schedule_setting("subdivision", "") or "",
        "дата": date.today().strftime("%d.%m.%Y"),
    }
    values.update({_norm(k): str(v if v is not None else "") for k, v in raw.items()})
    return values


def generate_vacation_report(db: DatabaseManager, person_id: int, period: tuple,
                             template_path: str, output_path: str) -> set:
    """Формирует рапорт на отпуск по шаблону .docx и сохраняет как output_path.

    Возвращает множество неизвестных меток шаблона. Для командировки
    (is_business_trip(period) == True) выбрасывает ValueError — рапорт
    формируется только для периодов отпуска.
    """
    if _is_business_trip(period):
        raise ValueError(
            "Рапорт на отпуск формируется только для периодов отпуска, не для командировки.")

    values = collect_vacation_values(db, person_id, period)
    out_dir = os.path.dirname(os.path.abspath(output_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    unknown = fill_docx_template(template_path, output_path, values)
    logger.info("Рапорт на отпуск сформирован: %s", output_path)
    return unknown
