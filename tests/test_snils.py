"""Проверка функции валидации СНИЛС: контрольное число, формат, резервный диапазон.

Запуск: python tests/test_snils.py (код возврата 0 — успех; без pytest).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.people.people_utils import check_snils, is_valid_snils


def check(cond, message):
    if not cond:
        raise AssertionError(message)


def test_valid():
    # 112-233-445 95: 1·9+1·8+2·7+2·6+3·5+3·4+4·3+4·2+5·1 = 95 → контрольное 95.
    check(is_valid_snils("112-233-445 95"), "валидный пример 112-233-445 95")
    check(check_snils("11223344595") == (True, "действителен"),
          "цифры без разделителей тоже валидны")


def test_invalid_checksum():
    check(not is_valid_snils("112-233-445 94"), "неверное контрольное число")
    valid, message = check_snils("112-233-445 94")
    check(not valid and "контрольное" in message, message)


def test_reserved_range():
    # 001001998 и меньше — зарезервированы ПФР (тестовые/служебные номера).
    valid, message = check_snils("001-001-998 64")
    check(not valid and "зарезервирован" in message, message)


def test_format_errors():
    check(not is_valid_snils(""), "пустая строка")
    check(not is_valid_snils("112-233-445"), "только 9 цифр")
    check(not is_valid_snils("112-233-445 1"), "10 цифр")
    check(not is_valid_snils("112-233-445 951"), "12 цифр")
    check(not is_valid_snils("abc"), "не цифры")


def test_control_100_becomes_00():
    # Если остаток от деления суммы на 101 равен 100, контрольное число = 00.
    # Пример: 9·9 + 2·8 + 3·1 = 100 → остаток 100 → контрольное число 00.
    valid, message = check_snils("920-000-003 00")
    check(valid, f"остаток 100 -> контрольное 00: {message}")


def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"OK   {name}")
    print("Все проверки пройдены.")


if __name__ == "__main__":
    main()
