"""Excel-отчёты СВПД (.xlsx): «Профиль» и «Кривые в плане».

Данные берутся из БД процедурой `ExelReport` + выборкой `Params` (тот же
тракт, что у Word-таблиц), раскладка и формат скопированы с эталонных
.xls-выгрузок СВПД (сверка: профиль 26/26 строк, кривые 456/456 ячеек
и 146/146 объединений).
"""

import math
import os

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side

from db import RoadsDB
from generators.base_generator import INVALID_FILENAME_CHARS
from models import High, Road, Way
from table_generators.generators import CurveTableGenerator, ProfileGenerator

_THIN = Side(style="thin")
_THICK = Side(style="thick")
_DOUBLE = Side(style="double")

_CENTER = Alignment(horizontal="center", vertical="center")
_CENTER_WRAP = Alignment(horizontal="center", vertical="center", wrap_text=True)

# коды стилей линий BIFF → Side (1 thin, 5 thick, 6 double)
_SIDES = {0: None, 1: _THIN, 5: _THICK, 6: _DOUBLE}


def _border(top=0, bottom=0, left=0, right=0):
    return Border(top=_SIDES[top], bottom=_SIDES[bottom],
                  left=_SIDES[left], right=_SIDES[right])


def _dms(deg):
    """Градусы (float) в строку «D° M'» с отбрасыванием дробной минуты."""
    d = int(deg)
    m = int((deg - d) * 60)
    return f"{d}\u00b0 {m}'"


def _param_float(row, key):
    """Числовое значение параметра атрибута или None, если параметра нет."""
    value = (row.params.get(key) or "").strip()
    if not value:
        return None
    return float(value)


#: ограничения Excel на имя листа
SHEET_NAME_MAX = 31
SHEET_NAME_FORBIDDEN = "[]:*?/\\"


def check_sheet_names(names):
    """Текст ошибки для списка имён листов или ``None``, если имена корректны."""
    seen = set()
    for name in names:
        if not name:
            return "Имя листа не может быть пустым."
        if len(name) > SHEET_NAME_MAX:
            return f"Имя листа «{name}» длиннее {SHEET_NAME_MAX} символов."
        bad = sorted({ch for ch in name if ch in SHEET_NAME_FORBIDDEN})
        if bad:
            return f"В имени листа «{name}» недопустимые символы: {' '.join(bad)}"
        if name.startswith("'") or name.endswith("'"):
            return f"Имя листа «{name}» не может начинаться или заканчиваться апострофом."
        key = name.casefold()
        if key in seen:
            return f"Имя листа «{name}» повторяется."
        seen.add(key)
    return None


class ExcelRoadReport:
    """Один `.xlsx` на дорогу: по листу на каждый выбранный тип отчёта.

    Файл называется по имени дороги и перезаписывается при повторном запуске,
    структура листов для каждой дороги одинаковая.
    """

    def generate(self, road_id, save_folder, sheets):
        """`sheets` — список пар (класс отчёта, имя листа). Возвращает путь к файлу."""
        db = RoadsDB()
        with db.session() as s:
            road = s.query(Road).filter(Road.id == road_id).first()
            if road is None:
                raise ValueError(f"Дорога с ID {road_id} не найдена в базе")
            road_name = road.Name or f"ID {road_id}"
            road_length = road.get_length(s)[1]
            high = (
                s.query(High)
                .join(Way, Way.id == High.way_id)
                .filter(Way.road_id == road.id)
                .first()
            )
            if high is None:
                raise ValueError(f"У дороги «{road_name}» нет High — отчёт не строится")
            high_id = high.id

        wb = Workbook()
        wb.remove(wb.active)
        for report_class, sheet_name in sheets:
            data = report_class.table_generator_class(
                high_id, road, db, m_to=road_length
            )._get_raw_data()
            ws = wb.create_sheet(sheet_name)
            report_class()._fill(ws, road_name, road_length, data)

        name = "".join(
            "-" if ch in INVALID_FILENAME_CHARS else ch for ch in road_name
        )
        os.makedirs(save_folder, exist_ok=True)
        path = os.path.join(save_folder, f"{name}.xlsx")
        wb.save(path)
        return path


class ExcelReportBase:
    """Общий каркас листа: данные дороги → раскладка на листе openpyxl."""

    #: название отчёта; оно же имя листа по умолчанию
    title = ""
    #: класс из table_generators с нужным фильтром типов атрибутов
    table_generator_class = None

    def _fill(self, ws, road_name, road_length, data):
        raise NotImplementedError

    # ----- мелкие помощники раскладки -----

    @staticmethod
    def _put(ws, row, col, value=None, *, font=None, align=None, border=None):
        cell = ws.cell(row=row, column=col)
        if value is not None:
            cell.value = value
        if font is not None:
            cell.font = font
        if align is not None:
            cell.alignment = align
        if border is not None:
            cell.border = border

    @classmethod
    def _merge(cls, ws, r1, r2, c1, c2, value=None, *, font=None, align=None,
               border=None):
        """Объединяет блок; значение — в верхнюю левую ячейку.

        Стиль ставится на ВСЕ ячейки блока: у объединённых ячеек openpyxl
        границы рисуются только когда стиль задан каждой из них.
        """
        ws.cell(row=r1, column=c1, value=value)
        ws.merge_cells(start_row=r1, end_row=r2, start_column=c1,
                       end_column=c2)
        for row in ws.iter_rows(min_row=r1, max_row=r2, min_col=c1,
                                max_col=c2):
            for cell in row:
                if font is not None:
                    cell.font = font
                if align is not None:
                    cell.alignment = align
                if border is not None:
                    cell.border = border


class ProfileExcelReport(ExcelReportBase):
    """Ведомость продольного профиля (тип атрибутов 23120201)."""

    title = "Профиль"
    table_generator_class = ProfileGenerator

    _FONT = Font(name="Arial Narrow", size=12)
    _FONT_BOLD = Font(name="Arial Narrow", size=12, bold=True)

    def _fill(self, ws, road_name, road_length, data):
        for col, width in zip(
            "ABCDEFGH", (5.7, 10.7, 10.7, 10.7, 10.7, 12.7, 12.7, None)
        ):
            if width is not None:
                ws.column_dimensions[col].width = width
        for r, h in ((1, 15.75), (2, 15.75), (3, 15.75), (4, 15.75), (5, 16.5),
                     (6, 20.1), (7, 20.1), (8, 20.1)):
            ws.row_dimensions[r].height = h
        last_row = 9 + len(data)  # пустая строка замыкает таблицу, как в СВПД
        for r in range(9, last_row + 1):
            ws.row_dimensions[r].height = 15.0

        # ----- сетка таблицы: двойной контур, тонкие внутренние линии -----
        for r in range(6, last_row + 1):
            for c in range(1, 9):
                self._put(
                    ws, r, c,
                    border=_border(
                        top=6 if r in (6, 9) else 1,
                        bottom=6 if r in (8, last_row) else 1,
                        left=6 if c == 1 else 1,
                        right=6 if c == 8 else 1,
                    ),
                )

        # ----- титул и шапка -----
        for r, text in enumerate(
            ("ВЕДОМОСТЬ",
             "продольного профиля на автомобильной дороге",
             road_name),
            start=1,
        ):
            self._merge(ws, r, r, 1, 8, text,
                        font=self._FONT_BOLD, align=_CENTER_WRAP)
        # пустая строка 4 тоже объединена (как в эталоне СВПД)
        self._merge(ws, 4, 4, 1, 8)

        self._merge(ws, 6, 8, 1, 1, "№", font=self._FONT, align=_CENTER_WRAP)
        self._merge(ws, 6, 6, 2, 5, "Участок (км+м)",
                    font=self._FONT, align=_CENTER_WRAP)
        self._merge(ws, 6, 8, 6, 6, "Протяжен-ность, м",
                    font=self._FONT, align=_CENTER_WRAP)
        self._merge(ws, 6, 8, 7, 7, "Уклон, ‰",
                    font=self._FONT, align=_CENTER_WRAP)
        self._merge(ws, 6, 8, 8, 8, "Радиус,м",
                    font=self._FONT, align=_CENTER_WRAP)
        self._merge(ws, 7, 7, 2, 3, "начало", font=self._FONT, align=_CENTER_WRAP)
        self._merge(ws, 7, 7, 4, 5, "конец", font=self._FONT, align=_CENTER_WRAP)
        for c, text in ((2, "Kм"), (3, "м"), (4, "Kм"), (5, "м")):
            self._put(ws, 8, c, text, font=self._FONT, align=_CENTER_WRAP)

        # ----- строки данных -----
        for i, row in enumerate(data):
            r = 9 + i
            end = min(row.end, road_length)
            slope = _param_float(row, "Продольный уклон")
            radius = _param_float(row, "R")
            if radius == 0:
                radius = None  # СВПД печатает R=0 пустой ячейкой
            values = (
                i + 1, row.begin // 1000, row.begin % 1000,
                end // 1000, end % 1000, end - row.begin,
                round(slope) if slope is not None else None,
                radius,
            )
            for c, value in enumerate(values, start=1):
                self._put(ws, r, c, value, font=self._FONT, align=_CENTER)


class CurveExcelReport(ExcelReportBase):
    """Ведомость углов поворота, прямых и круговых кривых (тип 23120104)."""

    title = "Кривые в плане"
    table_generator_class = CurveTableGenerator

    _FONT = Font(name="Calibri", size=11)
    _FONT_BOLD = Font(name="Calibri", size=11, bold=True)
    # в шапке колонки R/LKK/Т/Б набраны крупнее и жирнее
    _FONT_HDR = Font(name="Calibri", size=12, bold=True)
    _HDR_BORDER = _border(top=5, bottom=5, left=5, right=5)

    def _fill(self, ws, road_name, road_length, data):
        pairs = self._pair(data)
        n = len(pairs)
        ht_row = 7
        kt_row = ht_row + 2 * n + 1

        for r, h in ((1, 15.0), (2, 15.75), (3, 14.25), (4, 14.25),
                     (5, 14.25), (6, 33.75)):
            ws.row_dimensions[r].height = h
        for r in range(7, kt_row + 1):
            ws.row_dimensions[r].height = 16.5

        self._merge(ws, 1, 1, 1, 16,
                    "Ведомость углов поворота, прямых и круговых кривых "
                    "на автомобильной дороге",
                    font=self._FONT_BOLD, align=_CENTER)
        self._merge(ws, 2, 2, 1, 16, road_name,
                    font=self._FONT_BOLD, align=_CENTER)

        # ----- шапка: группы и колонки (толстая сетка, перенос строк) -----
        for c1, c2, text in ((1, 5, "Углы"), (6, 13, "Кривые"),
                             (14, 16, "Прямые")):
            self._merge(ws, 3, 3, c1, c2, text, font=self._FONT,
                        align=_CENTER_WRAP, border=self._HDR_BORDER)
        # вертикальные одноколоночные шапки: R/LKK/Т/Б — отдельным шрифтом
        vertical = {6: "R", 7: "LKK", 8: "Т", 9: "Б",
                    14: "Прямая вставка (м)",
                    15: "Расстояние между вершинами углов (м)",
                    16: "Дирекционный  угол (°)"}
        # двухколоночные шапки занимают строки 4–5, подписи Км/м — строка 6
        self._merge(ws, 4, 5, 2, 3, "Положение вершины угла",
                    font=self._FONT, align=_CENTER_WRAP,
                    border=self._HDR_BORDER)
        self._merge(ws, 4, 5, 4, 5, "Угол поворота", font=self._FONT,
                    align=_CENTER_WRAP, border=self._HDR_BORDER)
        self._merge(ws, 4, 6, 1, 1, "№ угла", font=self._FONT,
                    align=_CENTER_WRAP, border=self._HDR_BORDER)
        self._merge(ws, 4, 5, 10, 11, "Начало круговой кривой",
                    font=self._FONT, align=_CENTER_WRAP,
                    border=self._HDR_BORDER)
        self._merge(ws, 4, 5, 12, 13, "Конец круговой кривой",
                    font=self._FONT, align=_CENTER_WRAP,
                    border=self._HDR_BORDER)
        for c, text in vertical.items():
            font = self._FONT_HDR if c in (6, 7, 8, 9) else self._FONT
            self._merge(ws, 4, 6, c, c, text, font=font,
                        align=_CENTER_WRAP, border=self._HDR_BORDER)
        # свободные ячейки строки 6 (под двухколоночными шапками) — в сетку
        for c, text in ((2, "Км"), (3, "м"), (4, "Влево"), (5, "Вправо"),
                        (10, "Км"), (11, "м"), (12, "Км"), (13, "м")):
            self._put(ws, 6, c, text, font=self._FONT, align=_CENTER_WRAP,
                      border=self._HDR_BORDER)

        # ----- строка НТ -----
        self._put(ws, ht_row, 1, "HT", font=self._FONT, align=_CENTER,
                  border=_border(top=5, bottom=5, left=5))
        self._put(ws, ht_row, 2, 0, font=self._FONT, align=_CENTER,
                  border=_border(top=5, bottom=5, left=5))
        self._put(ws, ht_row, 3, 0, font=self._FONT, align=_CENTER,
                  border=_border(top=5, bottom=5, right=5))
        for c in range(4, 13):
            self._put(ws, ht_row, c, font=self._FONT, align=_CENTER,
                      border=_border(top=5, bottom=5))
        self._put(ws, ht_row, 13, font=self._FONT, align=_CENTER,
                  border=_border(top=5, bottom=5, right=5))
        self._merge(ws, ht_row, ht_row, 4, 13)

        # ----- блоки «угол + вставка» -----
        for i, (curve, straight) in enumerate(pairs):
            nkk = int(_param_float(curve, "Начало_КК"))
            kkk = int(_param_float(curve, "Конец_КК"))
            vertex = (nkk + kkk) // 2
            angle = _param_float(curve, "Угол поворота") or 0.0
            next_t = (_param_float(pairs[i + 1][0], "T_1")
                      if i + 1 < n else 0.0)
            t_cur = _param_float(curve, "T_1")
            lk_straight = (_param_float(straight, "Lk") or 0.0) if straight else None

            r = ht_row + 1 + 2 * i
            values = {
                1: self._angle_no(curve),
                2: vertex // 1000, 3: vertex % 1000,
                4 if angle < 0 else 5: _dms(abs(math.degrees(angle))),
                6: int(abs(_param_float(curve, "R") or 0.0)),
                7: round(_param_float(curve, "Lk") or 0.0),
                8: round(t_cur or 0.0), 9: round(_param_float(curve, "Б") or 0.0),
                10: nkk // 1000, 11: nkk % 1000,
                12: kkk // 1000, 13: kkk % 1000,
            }
            # колонки A–M: контур блока толстый, внутренние линии тонкие;
            # каждая колонка объединяет обе строки блока (как в СВПД)
            for c in range(1, 14):
                left = 5 if c == 1 else 1
                right = 5 if c == 13 else 1
                self._put(ws, r, c, values.get(c), font=self._FONT,
                          align=_CENTER,
                          border=_border(top=5, bottom=1, left=left,
                                         right=right))
                self._put(ws, r + 1, c, font=self._FONT, align=_CENTER,
                          border=_border(top=1, bottom=5, left=left,
                                         right=right))
                self._merge(ws, r, r + 1, c, c)
            # служебные колонки вершина/НКК/ККК в метрах — как в СВПД
            for c, value in ((17, vertex), (18, nkk), (19, kkk)):
                self._put(ws, r, c, value)

            # блок N–P: строка вставки + следующая строка угла (или КТ);
            # если прямой после угла нет (конец трассы внутри дуги последнего
            # угла и атрибут прямой не попадает в диапазон ExelReport) —
            # в эталоне эти ячейки пустые и без рамок
            if straight is not None:
                az = self._azimuth(straight)
                block = {14: round(lk_straight),
                         15: round((t_cur or 0.0) + lk_straight + next_t),
                         16: _dms(az) if az is not None else None}
                for c in (14, 15, 16):
                    left = 5 if c == 14 else 1
                    right = 5 if c == 16 else 1
                    self._put(ws, r + 1, c, block[c], font=self._FONT,
                              align=_CENTER,
                              border=_border(top=5, bottom=0, left=left,
                                             right=right))
                    self._put(ws, r + 2, c, font=self._FONT, align=_CENTER,
                              border=_border(top=0, bottom=5, left=left,
                                             right=right))
                    self._merge(ws, r + 1, r + 2, c, c)

        # ----- строка КT -----
        self._put(ws, kt_row, 1, "КT", font=self._FONT, align=_CENTER,
                  border=_border(top=5, bottom=5, left=5))
        self._put(ws, kt_row, 2, road_length // 1000, font=self._FONT,
                  align=_CENTER, border=_border(top=5, bottom=5, left=5))
        self._put(ws, kt_row, 3, road_length % 1000, font=self._FONT,
                  align=_CENTER, border=_border(top=5, bottom=5, right=5))
        for c in range(4, 13):
            self._put(ws, kt_row, c, font=self._FONT, align=_CENTER,
                      border=_border(top=5, bottom=5))
        self._put(ws, kt_row, 13, font=self._FONT, align=_CENTER,
                  border=_border(top=5, bottom=5, right=5))

    # -----helpers-----

    @staticmethod
    def _angle_no(row):
        """Номер угла поворота из параметров; у прямых вставок его нет (0)."""
        value = _param_float(row, "№ угла")
        return int(value) if value else None

    @staticmethod
    def _azimuth(straight_row):
        """Дирекционный угол прямой (0…360°) по первой и последней точке.

        Координаты берутся неокруглёнными (raw_x/raw_y): вставки бывают
        длиной в десятки метров, и округление до 0,01 м сдвигает минуты.
        """
        points = straight_row.points
        if len(points) < 2:
            return None
        p1, p2 = points[0], points[-1]
        return math.degrees(
            math.atan2(p2.raw_x - p1.raw_x, p2.raw_y - p1.raw_y)
        ) % 360

    @staticmethod
    def _pair(data):
        """Разбор атрибутов на пары (угол, следующая прямая вставка).

        Обычно СВПД хранит трассу чередующимися атрибутами: дуга с номером
        угла, затем прямая вставка (`№ угла` = 0). Прямой может и не быть —
        например, когда конец трассы раньше конца дуги последнего угла
        и атрибут прямой не попадает в диапазон `ExelReport`. Прямые до
        первого угла игнорируются: ведомость начинается от HT.
        """
        curves = [row for row in data if CurveExcelReport._angle_no(row)]
        straights = [row for row in data if not CurveExcelReport._angle_no(row)]
        pairs = []
        si = 0
        for curve in curves:
            # пропускаем прямые, лежащие до конца дуги этого угла
            while si < len(straights) and straights[si].end <= curve.end:
                si += 1
            straight = straights[si] if si < len(straights) else None
            if straight is not None:
                si += 1
            pairs.append((curve, straight))
        return pairs


#: Типы отчётов для диалога: новый отчёт — новый класс и строка здесь.
EXCEL_REPORTS = {
    ProfileExcelReport.title: ProfileExcelReport,
    CurveExcelReport.title: CurveExcelReport,
}
