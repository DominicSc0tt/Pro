"""Проверка меток (тегов) шаблонов экспорта «Люди»: набор, подстановка, склонение ФИО.

Запуск: python tests/test_people_export.py (код возврата 0 — успех; без pytest).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.people.people_export import (
    PLACEHOLDER_HELP, _fio_genitive, _person_values, _surname_with_initials,
    substitute_placeholders,
)


def check(cond, message):
    if not cond:
        raise AssertionError(message)


def test_surname_with_initials():
    check(_surname_with_initials("Иванов", "Иван", "Иванович") == "Иванов И.И.",
          "полные данные -> Иванов И.И.")
    check(_surname_with_initials("Петрова", "Анна", "Сергеевна") == "Петрова А.С.",
          "женская фамилия -> Петрова А.С.")
    check(_surname_with_initials("Иванов", "", "") == "Иванов", "только фамилия")
    check(_surname_with_initials("", "Иван", "") == "И.", "без фамилии -> И.")


def test_fio_genitive_male():
    cases = (
        ("Иванов", "Иван", "Иванович", "Иванова Ивана Ивановича"),
        ("Петров", "Пётр", "Петрович", "Петрова Петра Петровича"),
        ("Васильев", "Андрей", "Васильевич", "Васильева Андрея Васильевича"),
        ("Достоевский", "Фёдор", "Михайлович", "Достоевского Фёдора Михайловича"),
        ("Толстой", "Лев", "Николаевич", "Толстого Льва Николаевича"),
        ("Ильин", "Илья", "Ильич", "Ильина Ильи Ильича"),
        ("Сергеев", "Сергей", "Сергеевич", "Сергеева Сергея Сергеевича"),
    )
    for surname, name, patronymic, expected in cases:
        got = _fio_genitive(surname, name, patronymic)
        check(got == expected, f"{surname} {name} {patronymic}: {got} != {expected}")


def test_fio_genitive_female():
    cases = (
        ("Петрова", "Анна", "Сергеевна", "Петровой Анны Сергеевны"),
        ("Смирнова", "Мария", "Ивановна", "Смирновой Марии Ивановны"),
        ("Ковалёва", "Наталья", "Юрьевна", "Ковалёвой Натальи Юрьевны"),
        ("Григорьева", "Дарья", "Александровна", "Григорьевой Дарьи Александровны"),
        ("Марченко", "Ольга", "", "Марченко Ольги"),
    )
    for surname, name, patronymic, expected in cases:
        got = _fio_genitive(surname, name, patronymic)
        check(got == expected, f"{surname} {name} {patronymic}: {got} != {expected}")


def test_fio_genitive_edge():
    # Несклоняемые фамилии на -ых/-их и без отчества (пол — по имени).
    check(_fio_genitive("Черных", "Иван", "") == "Черных Ивана", "Черных (муж.)")
    check(_fio_genitive("Черных", "Ольга", "") == "Черных Ольги", "Черных (жен.)")
    # Пустые части не дают лишних пробелов.
    check(_fio_genitive("", "Иван", "") == "Ивана", "без фамилии")
    check(_fio_genitive("Иванов", "", "") == "Иванова", "без имени и отчества")


def test_person_values_include_new_tags():
    values = _person_values(
        1, "Иванов", "Иван", "Иванович", None, None, None, None,
        None, None, "Пожарный", {}, "", "", [],
    )
    check(values["фамилия"] == "Иванов", "метка фамилия")
    check(values["фио"] == "Иванов Иван Иванович", "метка ФИО")
    check(values["фамилияинициалы"] == "Иванов И.И.", "метка ФамилияИнициалы")
    check(values["фиородительный"] == "Иванова Ивана Ивановича",
          "метка ФИОродительный")
    check(values["должность"] == "Пожарный", "метка Должность")


def test_substitution_and_unknown():
    values = _person_values(
        2, "Петрова", "Анна", "Сергеевна", None, None, None, None,
        None, None, "Пожарный", {}, "", "", [],
    )
    text = "{{ФамилияИнициалы}} / {{ФИОродительный}} / {{ФИО}}"
    out, unknown = substitute_placeholders(text, values)
    check(out == "Петрова А.С. / Петровой Анны Сергеевны / Петрова Анна Сергеевна",
          f"подстановка: {out!r}")
    check(unknown == set(), f"неизвестных меток нет: {unknown}")
    # Регистр и разделители в имени метки не важны.
    out2, _ = substitute_placeholders("{{фио}} {{Фио}} {{ФИО}}", values)
    check(out2 == "Петрова Анна Сергеевна Петрова Анна Сергеевна Петрова Анна Сергеевна",
          f"регистр не важен: {out2!r}")
    out3, unknown3 = substitute_placeholders("{{НеизвестнаяМетка}}", values)
    check(out3 == "" and unknown3 == {"НеизвестнаяМетка"},
          f"неизвестная метка пустая и в отчёте: {unknown3}")


def test_help_text_mentions_new_tags():
    check("{{ФамилияИнициалы}}" in PLACEHOLDER_HELP, "подсказка: ФамилияИнициалы")
    check("{{ФИОродительный}}" in PLACEHOLDER_HELP, "подсказка: ФИОродительный")


def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"OK   {name}")
    print("Все проверки пройдены.")


if __name__ == "__main__":
    main()
