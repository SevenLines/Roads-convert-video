"""Стили, форматтеры и проверка имен листов Excel-отчетов."""

from openpyxl.styles import Alignment, Border, Side

_THIN = Side(style="thin")
_THICK = Side(style="thick")
_DOUBLE = Side(style="double")

CENTER = Alignment(horizontal="center", vertical="center")
CENTER_WRAP = Alignment(horizontal="center", vertical="center", wrap_text=True)

# коды стилей линий BIFF → Side (1 thin, 5 thick, 6 double)
_SIDES = {0: None, 1: _THIN, 5: _THICK, 6: _DOUBLE}

#: ограничения Excel на имя листа
SHEET_NAME_MAX = 31
SHEET_NAME_FORBIDDEN = "[]:*?/\\"


def border(top=0, bottom=0, left=0, right=0):
    """Создает границы по номерам стилей из исходных BIFF-отчетов."""
    return Border(top=_SIDES[top], bottom=_SIDES[bottom],
                  left=_SIDES[left], right=_SIDES[right])


def degrees_minutes(deg):
    """Градусы (float) в строку «D° M'» с отбрасыванием дробной минуты."""
    d = int(deg)
    m = int((deg - d) * 60)
    return f"{d}\u00b0 {m}'"


def param_float(row, key):
    """Числовое значение параметра атрибута или None, если параметра нет."""
    value = (row.params.get(key) or "").strip()
    if not value:
        return None
    return float(value)


def check_sheet_names(names):
    """Текст ошибки для списка имен листов или None, если имена корректны."""
    seen = set()
    for name in names:
        if not name:
            return "Имя листа не может быть пустым."
        if len(name) > SHEET_NAME_MAX:
            return f"Имя листа «{name}» длиннее {SHEET_NAME_MAX} символов."
        bad = sorted({char for char in name if char in SHEET_NAME_FORBIDDEN})
        if bad:
            return f"В имени листа «{name}» недопустимые символы: {' '.join(bad)}"
        if name.startswith("'") or name.endswith("'"):
            return f"Имя листа «{name}» не может начинаться или заканчиваться апострофом."
        key = name.casefold()
        if key in seen:
            return f"Имя листа «{name}» повторяется."
        seen.add(key)
    return None
