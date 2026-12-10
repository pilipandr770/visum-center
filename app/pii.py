"""Грубый детектор персональных данных для публичного чата (до регистрации).

Задача — не пропустить очевидное (почта, телефон, номер документа, IBAN, дата рождения)
в запрос к ИИ и не хранить такое в публичном чате. Это защитный слой, а не гарантия.
"""
import re

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?<![\w])\+?\d[\d\s().-]{7,}\d(?![\w])")
IBAN = re.compile(r"\b[A-Za-z]{2}\d{2}[A-Za-z0-9]{11,30}\b")
# Номера документов: 8-10 символов, заглавные буквы и цифры вместе (например C01X00T47)
DOC_NUMBER = re.compile(r"\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{8,10}\b")
BIRTH = re.compile(
    r"(рожд|родил|geboren|geb\.|born|dob|д\.\s?р\.)[^\n]{0,25}\d{1,4}[./-]\d{1,2}[./-]\d{1,4}", re.I
)


def detect_pii(text: str) -> list[str]:
    found: list[str] = []
    if EMAIL.search(text):
        found.append("email")
    for m in PHONE.finditer(text):
        if sum(ch.isdigit() for ch in m.group()) >= 9:
            found.append("phone")
            break
    if IBAN.search(text):
        found.append("iban")
    if DOC_NUMBER.search(text):
        found.append("document_number")
    if BIRTH.search(text):
        found.append("birth_date")
    return found
