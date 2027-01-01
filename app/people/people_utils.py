"""Чистые вспомогательные функции для вкладки «Люди»: возраст, даты, стаж, телефон."""
import re

from datetime import datetime, date


def format_phone(value) -> str:
    """Приводит российский телефон к виду +7 (999) 111-11-11.

    Принимает строку с любыми разделителями, номера вида 8 (9xx) xxx-xx-xx,
    7 (9xx) xxx-xx-xx и десятизначные местные. Неподходящие/пустые значения
    возвращаются без изменений.
    """
    raw = str(value or "").strip()
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return raw
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    elif len(digits) == 10 and not digits.startswith("7"):
        digits = "7" + digits
    if len(digits) == 11 and digits.startswith("7"):
        return f"+7 ({digits[1:4]}) {digits[4:7]}-{digits[7:9]}-{digits[9:11]}"
    return raw


def calculate_age(birth_date_str: str) -> str:
    """Возвращает возраст в полных годах (строкой) или пустую строку."""
    if not birth_date_str:
        return ""
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            bdate = datetime.strptime(str(birth_date_str)[:10], fmt).date()
            today = date.today()
            age = today.year - bdate.year - ((today.month, today.day) < (bdate.month, bdate.day))
            return str(max(0, age))
        except ValueError:
            continue
    return ""


def plural(n, one, few, many):
    """Склонение числительных: plural(5, 'год', 'года', 'лет') -> 'лет'."""
    n = abs(int(n)) % 100
    if 11 <= n <= 14:
        return many
    n %= 10
    if n == 1:
        return one
    if 2 <= n <= 4:
        return few
    return many


def format_date_display(value):
    """Приводит дату к виду ДД.ММ.ГГГГ для отображения в таблице и карточке."""
    s = str(value or "").strip()
    if not s:
        return ""
    for fmt_in, fmt_out in (("%Y-%m-%d", "%d.%m.%Y"), ("%d.%m.%Y", "%d.%m.%Y")):
        try:
            return datetime.strptime(s[:10], fmt_in).strftime(fmt_out)
        except ValueError:
            continue
    return s


def service_months(hire_date_str):
    """Стаж в месяцах от даты устройства (None, если дата не указана/некорректна)."""
    if not hire_date_str:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            hd = datetime.strptime(str(hire_date_str)[:10], fmt).date()
        except ValueError:
            continue
        today = date.today()
        if hd > today:
            return None
        months = (today.year - hd.year) * 12 + (today.month - hd.month)
        if today.day < hd.day:
            months -= 1
        return max(0, months)
    return None


def is_birthday_this_month(birth_date_str: str, today: date | None = None) -> bool:
    """True, если день рождения приходится на текущий месяц (год не важен)."""
    if not birth_date_str:
        return False
    today = today or date.today()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            birth = datetime.strptime(str(birth_date_str)[:10], fmt).date()
        except ValueError:
            continue
        return birth.month == today.month
    return False


def upcoming_jubilee_age(birth_date_str: str, year: int | None = None) -> int | None:
    """Круглый возраст (25, 30, 35…), который человеку исполняется в году year.

    Юбилей — возраст от 20 лет, кратный 5. Если в этом году круглой даты нет
    (или дата рождения не заполнена/некорректна), возвращается None.
    """
    if not birth_date_str:
        return None
    year = year or date.today().year
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            birth = datetime.strptime(str(birth_date_str)[:10], fmt).date()
        except ValueError:
            continue
        age = year - birth.year
        return age if age >= 20 and age % 5 == 0 else None
    return None


def has_pension_service(hire_date_str: str, min_years: int = 20) -> bool:
    """True, если стаж от даты устройства достиг min_years лет (выслуга 20 лет)."""
    months = service_months(hire_date_str)
    return months is not None and months >= int(min_years) * 12


def calculate_service(hire_date_str: str) -> str:
    """Стаж в виде «N лет M месяцев» (или пустая строка)."""
    total = service_months(hire_date_str)
    if total is None:
        return ""
    years, months = divmod(total, 12)
    if total == 0:
        return "менее 1 мес."
    parts = []
    if years:
        parts.append(f"{years} {plural(years, 'год', 'года', 'лет')}")
    if months:
        parts.append(f"{months} {plural(months, 'месяц', 'месяца', 'месяцев')}")
    return " ".join(parts) if parts else "менее 1 мес."


def check_snils(snils) -> tuple:
    """Проверка СНИЛС по контрольному числу (правила ПФР).

    Формат: 11 цифр (9 — номер, 2 — контрольное число), разделители «-» и пробел
    игнорируются. Контрольное число = остаток от деления на 101 суммы произведений
    цифр на веса 9..1; если остаток равен 100, контрольное число = 0.
    Номер не должен попадать в зарезервированный диапазон ≤ 001001998.

    Возвращает (действителен: bool, сообщение: str) с одной из формулировок:
    «не заполнен», «должно быть 11 цифр», «недействительный номер
    (зарезервированный диапазон)», «контрольное число не сходится», «действителен».
    """
    digits = "".join(ch for ch in str(snils or "") if ch.isdigit())
    if not digits:
        return False, "не заполнен"
    if len(digits) != 11:
        return False, "должно быть 11 цифр"
    if int(digits[:9]) <= 1001998:
        return False, "недействительный номер (зарезервированный диапазон)"
    total = sum(int(digits[i]) * (9 - i) for i in range(9))
    check = total % 101
    if check == 100:
        check = 0
    if check != int(digits[9:]):
        return False, "контрольное число не сходится"
    return True, "действителен"


def is_valid_snils(snils) -> bool:
    """True, если СНИЛС прошёл проверку контрольного числа."""
    return check_snils(snils)[0]
