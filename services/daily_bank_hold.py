"""Условия без доказанного ответа. См. data/bank_editorial79.hold.json."""
from hashlib import sha256

from services.daily_bank_keys import statement_key

# Проверяем само условие, чтобы перенос между темами не снял ограничение.
_DEFERRED = {
    (5, "8febc72133714ccc39eaafbbbe3494bf2f018c76e6ee1aa832f9a5335f74be9c"),
    (5, "c88e2d0e447bca2c255ab770ef26d758d22b0c09e2905c5028a6a8bd9f989a35"),
    (11, "2312ed7636d9a3aa011cf8844f299ccf1153c108149af695d1af54f9a76287d1"),
}
_GRADES = {grade for grade, _ in _DEFERRED}


def is_deferred(grade: int, text: str) -> bool:
    if grade not in _GRADES:
        return False
    return (grade, sha256(statement_key(text).encode("utf-8")).hexdigest()) in _DEFERRED
