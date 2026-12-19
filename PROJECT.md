# PROJECT.md — описание проекта и всех его файлов

## О проекте

**«Дороги» (Конвертация видео)** — настольное PySide6-приложение для работы с базой
дорожных обследований СВПД в SQL Server. Приложение умеет:

- подключаться к SQL Server (Windows- или SQL-аутентификация) и выбирать базу;
- показывать список дорог (`Road`) с галочками, фильтром и счётчиком выбранных;
- конвертировать видео съёмок `.dav` (MJPEG) → `.avi` через ffmpeg;
- показывать GPS-траекторию камеры на карте (folium + QWebEngineView) рядом
  с таблицей, листать кадры видео колесом мыши и видеть маркер пройденного пути;
- выгружать дорогу в отдельный файл СВПД (`.mdb`, Access/Jet 4) и загружать
  файлы СВПД обратно в базу;
- создавать отчёты Word («Технический паспорт») по шаблонам `.docx`;
- выгружать Excel-отчёты СВПД («Профиль», «Кривые в плане») в `.xlsx`
  по отмеченным дорогам — как выгрузка СВПД-админа.

**Стек:** Python 3 + PySide6 (интерфейс в `ui/*.ui`, грузится `QUiLoader`),
SQLAlchemy 2 + pyodbc (SQL Server), folium (карта), docxtpl (отчёты Word),
openpyxl (Excel-отчёты), ffmpeg/ffprobe (видео, внешние утилиты в PATH).

**Данные:** сервер по умолчанию `MSI\SQL2014`, базы `RoadsDB_2026_new` /
`RoadsDB_2026_done`. Связь дороги с видео и траекторией:
`Survey_Item → SurveySection → High → Way → Road`. Траектория камеры лежит
в бинарном поле `Survey_Item.Local_Camera_Data` (заголовок 68 байт + 6 колонок
по N double; широта/долгота в радианах, шаг эпохи 0.01 с). Ось дороги —
атрибут `0303` в `Attribute.Image_Points` (локальные метры съёмки).

**Запуск:** `run.bat` (или `.venv\Scripts\python.exe main.py`).
Установка с нуля: `py -m venv .venv` →
`.venv\Scripts\python.exe -m pip install -r requirements.txt`.
Нужен ODBC-драйвер SQL Server (приложение само выбирает самый новый)
и ffmpeg в PATH для конвертации/кадров.

Подробности сценариев (выгрузка/загрузка СВПД, отчёты, карта) — в `README.md`.

## Архитектура (как файлы связаны)

```
main.py
  └─ ConnectionPage (ui/connection_dialog.ui) → параметры подключения
  └─ RoadsPage (ui/main_window.ui)
       ├─ RoadsTable (promoted-виджет) ← RoadsRepository (SQL)
       ├─ TrackMap (pages/track_page.py) — координатор данных и видео
       │    ├─ TrackMapRenderer (pages/track_renderer.py) — folium/JS карта
       │    ├─ FrameLabel (promoted-виджет) — кадр видео
       │    ├─ VideoFrameController / FramesWorker / ScrollWorker (utils/video.py)
       │    ├─ Trajectory (trajectory.py) + GeoMath / TrackAlign / Route (utils/geo.py)
       │    └─ Road.get_main_axe_coordinates (models/road.py)
       └─ диалоги-задачи (наследники JobDialog из pages/dialog_base.py):
            ConvertPage → VideoConverter/ConvertWorker (utils/video.py)
            SvpdPage / SvpdImportPage → SVPDService (utils/svpd_service.py)
            ReportPage → generators/ → table_generators/ → шаблоны templates/
                 (сессия через db.RoadsDB.configure(engine))
            ExcelReportPage → generators/excel_report_generator.py →
                 table_generators/ → .xlsx (Профиль / Кривые в плане)
```

Принципы: интерфейс — только в `ui/*.ui` + `style/app.qss` (правка в Qt Designer);
одна бизнес-логика — один класс; SQL вынесен в `repositories/`; тяжёлая работа —
в `QThread` с прогрессом и отменой; настройки подключения — в `settings.json`.

## Файлы корня

| Файл | Назначение |
|---|---|
| `main.py` | Точка входа: QApplication, иконка и QSS, диалог подключения → главное окно `RoadsPage`, освобождение engine при выходе. |
| `common.py` | Общие службы тремя классами: `Ui` (пути, QSS с подстановкой `@CHECK@`/`@CHEVRON@`, логотип, загрузка `.ui` через `QUiLoader` с регистрацией promoted-виджетов `FrameLabel` и `RoadsTable`), `Db` (выбор новейшего ODBC-драйвера, `make_engine` для SQLAlchemy), `Settings` (чтение/запись `settings.json`). Импортирует `resources_rc`. |
| `db.py` | `RoadsDB` — тонкий слой для генераторов отчётов: `configure(engine)` + `session()` поверх движка приложения. |
| `trajectory.py` | `Trajectory` — разбор бинарного `Local_Camera_Data`: `decode()` → `[(t, lat, lon)]`, `origin()` (X0/Y0 из заголовка), `anchor()` (якорь перевода локальных метров оси в градусы от первой эпохи трека), `rows()`, `export()` — txt-файл траектории `{дорога}_траектория.txt` только из данных БД. Не знает об окнах. |
| `resources_rc.py` | Скомпилированные Qt-ресурсы (иконки кнопок). Генерируется: `.venv\Scripts\pyside6-rcc.exe -o resources_rc.py resources\icons.qrc`. Вручную не правится. |
| `run.bat` | Запуск приложения из `.venv`; при ошибке оставляет окно открытым (`pause`). |
| `requirements.txt` | Зависимости: `PySide6>=6.8`, `SQLAlchemy>=2.0`, `pyodbc>=5.2`, `folium>=0.15`, `docxtpl>=0.18`, `openpyxl>=3.1`. |
| `README.md` | Основная документация: запуск, структура, сценарии СВПД-выгрузки/загрузки, отчёты, карта и кадр видео, дизайн. |
| `REFACTORING_PLAN.md` | План рефакторинга по правилам `AGENTS.md` (аудит нарушений, целевая структура, этапы 1–8). Этапы выполнены — коммит `dc0efbc`. Исторический документ. |
| `EXCEL_REPORT_PLAN.md` | План и результаты разбора Excel-отчётов СВПД: запросы из трасс, структура эталонов, проверенные правила маппинга «Профиля» и «Кривых в плане», шаги реализации. |
| `AGENTS.md` | Правила для ИИ-агента: не коммитить без одобрения; дизайн только в ui-файлах; связанную бизнес-логику объединять в классы. |
| `.gitignore` | Игнорирует `.venv/`, `settings.json` (пароль открытым текстом), `__pycache__/`, `*.trc`, `.agentbridge/`, `.idea/`, `.qwen/`, `output/`. |
| `settings.json` | Создаётся при работе: последние сервер, тип аутентификации, логин, пароль, база. В git не попадает. **Пароль хранится в открытом виде.** |

### Вспомогательные материалы в корне (не код)

| Файл | Назначение |
|---|---|
| `Тарбагатайское МО-Николаевский-Мира - кривые.xls` | Эталонная выгрузка отчёта «Кривые» из СВПД-админа для сверки с генераторами приложения. |
| `Тарбагатайское МО-Николаевский-Мира_Профиль.xls` | Эталонная выгрузка отчёта «Профиль» из СВПД-админа для той же дороги. |
| `tracroute.txt.trc` | Трасса SQL Server Profiler: запросы СВПД при построении траектории (разбор формата `Local_Camera_Data`). |
| `tracroute_кривые.txt.trc` | Трасса Profiler: запросы СВПД для отчёта «Кривые». |
| `tracroute_профиль.txt.trc` | Трасса Profiler: запросы СВПД для отчёта «Профиль» — `EXEC ExelReport` (тип `23120201`), `select Image_Points from Attribute …`, выборка `Params ⋈ Types_Description` с фильтром актуальности `dbo.GetIndexDate`. Использовалась для воспроизведения логики профильных таблиц. |

`.trc` — бинарные файлы трассировки (текст запросов внутри в UTF-16); в git
игнорируются, нужны только как справочный материал при доработке генераторов.

## `pages/` — окна и виджеты (по классу на окно)

Интерфейс каждого окна грузится из `ui/*.ui`; в коде — только поведение.

| Файл | Содержимое |
|---|---|
| `__init__.py` | Маркер пакета. |
| `dialog_base.py` | База всех диалогов-задач: `JobDialog` (прогресс, лог, отмена, выбор папки), `JobQueue` (очередь задач по дорогам/файлам), `WorkerCloseGuard` (политика закрытия окна во время работы). |
| `connection_page.py` | `ConnectionPage` — окно подключения (`ui/connection_dialog.ui`): сервер, Windows/SQL-аутентификация, список баз; `_DbLoader` (QThread) грузит список баз в фоне. Возвращает параметры подключения и сохраняет их в `Settings`. |
| `roads_page.py` | `RoadsPage` — главное окно (`ui/main_window.ui`): подписки на кнопки тулбара, вызов диалогов, переподключение, обновление таблицы; данные берёт из `RoadsRepository`. |
| `roads_table.py` | `RoadsTable` (promoted `QTableWidget`): заполнение, галочки, фильтр по названию, ширины колонок по видимым строкам, счётчик отмеченных (сигнал `counts_changed`). |
| `track_page.py` | `TrackMap` (QObject) — координатор панели «карта + кадр»: выбор заезда, загрузка трека/оси из БД, маршруты (`Route`), маркер по доле пройденного пути, переключение заездов с сохранением позиции (`MAX_SNAP_M` = 200 м), строка «Пройдено», выгрузка в txt. Рисование карты делегирует `TrackMapRenderer`, кадры — `VideoFrameController`. |
| `track_renderer.py` | `TrackMapRenderer` — вся folium/JS-часть карты: линии (трек камеры `#F0545C`, точки Attribute `#3366FF`, ось `#E67300`), стрелки направления (`PolyLineTextPath`), маркеры начала/конца, маркер кадра, вписывание (`fit`), прореживание до `MAX_POINTS` = 3000, заглушки «Нет данных». |
| `frame_label.py` | `FrameLabel` (promoted `QLabel`): кадр с подписью «кадр N/M · t с», жесты колеса/кликов → сигнал `step_requested`, перемасштабирование при resize без мерцания. |
| `convert_page.py` | `ConvertPage` (наследник `JobDialog`) — диалог конвертации видео; создаёт `ConvertWorker` из `utils/video.py`. |
| `svpd_page.py` | `SvpdPage` — диалог «Выгрузка в СВПД»: папка назначения, очередь файлов по дорогам, прогресс/лог/отмена; работает через `SVPDWorker`. |
| `svpd_import_page.py` | `SvpdImportPage` — диалог «Загрузка из СВПД»: список файлов, галочка переименования по имени файла, прогресс/лог/отмена; работает через `SVPDImportWorker`. |
| `report_page.py` | `ReportPage` — диалог отчётов: словарь `GENERATORS` («Технический паспорт», «Технический паспорт (2024-10-19)»), папка назначения; `ReportWorker` (QThread) вызывает `generator.generate()` по каждой дороге с данными. |
| `excel_report_page.py` | `ExcelReportPage` — диалог «Отчёты в Excel» (`ui/excel_report_dialog.ui`): тип отчёта из реестра `EXCEL_REPORTS`, папка, прогресс/лог/отмена; `ExcelReportWorker` (QThread) строит `.xlsx` по каждой дороге. |

## `models/` — ORM-модели SQLAlchemy (по классу в файле)

У моделей два набора имён: «родные» (`ID_Road`, `ID_High`, …) и короткие
алиасы генераторов (`id`, `road_id`, `high_id`, `way_id`, `latitude`) —
это `synonym`, одно и то же поле.

| Файл | Содержимое |
|---|---|
| `__init__.py` | Реэкспорт всех моделей одним импортом (`Base`, `Road`, `Way`, `High`, `Attribute`, `Params`, `SurveyItem`, `SurveySection`, `ListAttrib`, `SVPDPoint`). |
| `base.py` | `Base` — декларативная база SQLAlchemy. |
| `road.py` | `Road` (`ID_ROAD`, `Name`): `get_main_axe()` (атрибут `0303`), `get_length()`, `get_main_axe_coordinates()` — координаты оси для карты (перевод локальных метров через якорь `Trajectory.anchor` + совмещение с GPS-треком). |
| `way.py` | `Way` — участок дороги, связь `Road → High`. |
| `high.py` | `High` — конструктив/профиль участка, связь с `SurveySection`. |
| `survey_section.py` | `SurveySection` — секция съёмки. |
| `survey_item.py` | `SurveyItem` — заезд: `Folder` (папка видео), `Description` (У1, У1_об…), `Local_Camera_Data` (blob траектории), координаты базовой станции. |
| `attribute.py` | `Attribute` — атрибуты дороги (`ID_Type_Attr`, `Image_Points`, `L1`/`L2`, даты актуальности); `query_by_road()`. |
| `params.py` | `Params` — значения параметров атрибутов. |
| `types_description.py` | `ListAttrib` — справочник `Types_Description` (типы атрибутов/параметров). |
| `svpd_point.py` | `SVPDPoint` — точка `Attribute.Image_Points` (44 байта: `=iddddd`, type/x/y/z/l/a; x/y округлённые + точные `raw_x`/`raw_y` для азимутов) + `get_offset()` (метры → градусы). Не ORM, структура бинарного формата. |

## `repositories/` — SQL отдельно от окон

| Файл | Содержимое |
|---|---|
| `__init__.py` | Маркер пакета. |
| `roads_repository.py` | `RoadsRepository` — список дорог, съёмки с папкой видео (`surveys`, `surveys_by_road`), задачи конвертации (`video_tasks`), дороги для отчётов (`report_roads`); один join `Survey_Item → … → Road` на все запросы. `SurveyRow` — строка съёмки с `caption()`. |

## `generators/` — генераторы отчётов (Word и Excel)

| Файл | Содержимое |
|---|---|
| `__init__.py` | Пустой маркер пакета. |
| `base_generator.py` | `BaseGenerator`: `generate(road_id, save_folder, with_image)` — открывает шаблон через `docxtpl`, находит таблицы по маркеру `[SignTableGenerator]`, наполняет их генераторами из `tables_generators`, сохраняет `.docx` (недопустимые символы имени файла → `-`); `test_generator()` — отладка одной таблицы. Ветка `with_image=True` (схема картой) требует selenium/Pillow и в диалоге не используется. |
| `tech_passport_generator.py` | `TechPassportGenerator` — техпаспорт по шаблону `tech_passport_generator.docx`. |
| `tech_passport_generator_20241019.py` | `TechPassportGenerator20241019` — вариант по шаблону `tech_passport_generator2.docx` (ред. 2024-10-19). |
| `excel_report_generator.py` | Excel-отчёты СВПД в `.xlsx`: `ExcelReportBase` (дорога → High → длина → данные `ExelReport` → книга openpyxl → файл), `ProfileExcelReport` (лист `Продольный_профиль`), `CurveExcelReport` (лист `Ведомость кривых`, чередование кривая/прямая по параметру «№ угла»); реестр типов `EXCEL_REPORTS`. Правила копированы с эталонов СВПД (сверка 0 расхождений), разбор — в `EXCEL_REPORT_PLAN.md`. |
| `utils.py` | Диапазоны пикетажа для таблиц: `Range` (склейка поддиапазонов), `RangeAvg` (усреднение значений), `RangeCustom`, `check_in()` (пересечение диапазонов). |

## `table_generators/` — наполнение таблиц внутри шаблона

| Файл | Содержимое |
|---|---|
| `__init__.py` | Маркер пакета. |
| `base.py` | `DbRow` — строка данных; `TableGeneratorBase` — вызов `EXEC ExelReport` + `dbo.GetIndexDate`, сбор строк и `fill()` таблицы Word. |
| `generators.py` | Генераторы конкретных таблиц: знаки (`SignTableGenerator`, `SignAggregateGenerator`), водоотвод (`Vodootvod…`), тротуары (`Sidewalks…`), застройка (`Zastroika…`), устройства (`DirectDevices…`), озеленение (`Green…`), пересечения (`Cross…`), остановки (`BusStops…`), мосты (`Bridges…`), трубы (`Tubes…`), коммуникации (`Communications…`), освещение (`Light…`), кривые (`CurveTableGenerator`), профиль (`ProfileGenerator`), барьеры (`Barriers…`), тип покрытия (`CoverType…`), ширина по бровке/кромке (`RoadBrovkaWidth…`, `RoadKromkaWidth…`). |

## `utils/` — логика без знания о виджетах

| Файл | Содержимое |
|---|---|
| `__init__.py` | Маркер пакета. |
| `geo.py` | Геометрия карты тремя классами: `GeoMath` (разбор `Image_Points`, метры↔градусы, расстояния, накопленный путь, уплотнение точек, формат «N км M м»), `TrackAlign` (прореживание, медиана, совмещение оси с треком сдвигом ≤ 300 м), `Route` (маршрут: `point_at_fraction()`, `fraction_at_point()` — доля пути ↔ точка, `DEFAULT_SNAP_M`). |
| `video.py` | Состояние видео заезда: `VideoFrameController` (номера кадров, доля пройденного, покадровая перемотка, сигналы `frames_ready`/`frame_ready`; длительность и fps берёт через `VideoSource.info_for()`, переиспользуя `FfmpegProbe` как запасной путь), `VideoLocator` (поиск Cam1/Cam2 `.dav`/`.avi`, правило NOVATEL → Cam1), реэкспорт `FfmpegProbe`/`FrameProcess`/воркеров/конвертера для совместимости импортов. |
| `video_reader.py` | Прямое чтение MJPEG-кадров `.dav`/`.avi` без `ffmpeg`: `DavFrameIndex` (скан JPEG-маркеров SOI/EOI по `mmap`, разбор сегментов по длине), `AviFrameIndex` (RIFF: `avih`/`strh`/`strf`/`movi`, `LIST rec `, OpenDML `AVIX`/`dmlh`, кодеки `MJPG`/`MJPA`/`MJPEG`/`JPEG`/`DMB1`, кадры `00dc`/`00db`; fps пересчитывается по фактическому числу кадров при «завышенном» заголовке), `DirectVideo` (индекс + кэш по сигнатуре файла `mtime_ns`/`size`, `CACHE_LIMIT = 8`, `frame_bytes`/`frame_image`/`frame_pixmap`), `VideoSource` (кадры напрямую, иначе запасной колбэк `ffmpeg`; `info_for()` → длительность и fps). |
| `video_workers.py` | Фоновое извлечение кадров и конвертация: `FrameProcess` (запуск `ffmpeg` с отменой), `FrameWorker` (ленивый `VideoSource`, запасной `ffmpeg`), `FramesWorker` / `ScrollWorker` (`QThread`, debounce, повтор на границе GOP), `VideoConverter` + `ConvertWorker` (`.dav → .avi` копированием потока). |
| `video_ffmpeg.py` | Вызовы `ffmpeg`/`ffprobe`: `FfmpegProbe` (`info()`, `duration()`, `count_frames()`, `frame_command()` — `-f mjpeg` для `.dav`, кэш метаданных), `ffmpeg_available()`. |
| `svpd_service.py` | Обмен с файлами СВПД: `SVPDService.export_road()` — клиентская выгрузка 36 таблиц (12 дорожных + 24 справочника) в копию `resources/svpd_template.mdb` через Access ODBC, с фильтром актуальности и маппингом типов SQL Server → Access; `import_file()` — импорт процедурой `[dbo].[ExportImport]` с переименованием дороги и резервной прямой загрузкой при недоступности Jet 4 на сервере (ошибки 7302/7303/7412); `inspect_svpd_file()`; структуры `SourceSpec`, `TableReport`, `ExportResult`, `ImportResult`; потоки `SVPDWorker`, `SVPDImportWorker`. |

## `ui/` — интерфейс в XML (правится в Qt Designer)

Загружается при старте через `QUiLoader`, перекомпиляция не нужна:
`.venv\Scripts\pyside6-designer.exe ui\<файл>.ui`.

| Файл | Окно |
|---|---|
| `connection_dialog.ui` | Подключение: сервер, тип аутентификации, логин/пароль, список баз. |
| `main_window.ui` | Главное окно: три столбца (таблица дорог → карта → «Кадр видео», stretch 2/2/3), тулбар с кнопками-иконками и текстовыми кнопками действий, фильтр, счётчик, панель карты (combo заезда, список папок `foldersList`, «Открыть папку», «Вписать», «Выгрузить в txt»), `mapView` (QWebEngineView), `lblStartPhoto` (FrameLabel), `lblFrameDistance`. Promoted-виджеты: `RoadsTable`, `FrameLabel`. |
| `convert_dialog.ui` | Конвертация видео: папка назначения, прогресс, лог, отмена. |
| `svpd_dialog.ui` | Выгрузка в СВПД: папка назначения, прогресс, лог, отмена. |
| `svpd_import_dialog.ui` | Загрузка из СВПД: список файлов, галочка переименования, прогресс, лог, отмена. |
| `report_dialog.ui` | Отчёты: выбор генератора, папка, прогресс, лог, отмена. |
| `excel_report_dialog.ui` | Отчёты в Excel: тип отчёта, папка, прогресс, лог, отмена. |

## `style/` — оформление

| Файл | Назначение |
|---|---|
| `app.qss` | Таблица стилей всего приложения: фон `#F4F7FB`, графит `#2E3A46`, акцент `#64A4E8`, белые карточки; плейсхолдеры `@CHECK@`/`@CHEVRON@` подставляет `Ui.style()`. |
| `check.svg` | Галочка чекбоксов. |
| `chevron.svg` | Стрелка комбобокса. |

## `resources/` — ресурсы

| Файл | Назначение |
|---|---|
| `icons.qrc` | Описание Qt-ресурсов; компилируется в `resources_rc.py` (`pyside6-rcc`). Иконки в `.ui` заданы как `:/icons/<name>.svg`. |
| `icons/refresh.svg` | Иконка «Обновить». |
| `icons/select_all.svg` | Иконка «Выбрать все». |
| `icons/clear_all.svg` | Иконка «Снять все». |
| `icons/reconnect.svg` | Иконка «Переподключиться». |
| `logo.svg` | Исходник логотипа (кинокамера, снимающая дорогу). |
| `logo.png` | Логотип 256×256 — иконка приложения и картинка в шапке окна подключения. |
| `svpd_template.mdb` | Пустая база Access Jet 4 — заготовка для выгрузки СВПД (ODBC-драйвер Access не умеет создавать `.mdb` с нуля). |

## `templates/` — шаблоны отчётов

| Файл | Назначение |
|---|---|
| `tech_passport_generator.docx` | Шаблон техпаспорта для `TechPassportGenerator`; таблицы помечены маркером `[SignTableGenerator]` в первой ячейке. |
| `tech_passport_generator2.docx` | Шаблон редакции 2024-10-19 для `TechPassportGenerator20241019`. |

## Служебные каталоги (не часть кода)

| Каталог | Назначение |
|---|---|
| `.venv/` | Виртуальное окружение Python с зависимостями. |
| `.git/` | Репозиторий Git (ветка `main`). |
| `.idea/` | Настройки PyCharm/IDE. |
| `__pycache__/` | Кэш байткода Python. |
| `.agentbridge/` | Служебные файлы ACP-хоста (вставки/пейсты сессий). |
| `output/` | Папка отчётов по умолчанию (`<папка приложения>/output`). |

## Соглашения проекта (из AGENTS.md)

1. Коммиты — только после одобрения пользователем.
2. Элементы дизайна — только в `ui/*.ui` и `style/app.qss`; компоненты
   динамически не создаются (поведение — в promoted-виджетах и классах `pages/`).
3. Функции, связанные одной бизнес-логикой, объединяются в классы
   (`Ui`/`Db`/`Settings`, `Trajectory`, `GeoMath`/`TrackAlign`/`Route`,
   `VideoFrameController`, `SVPDService` и т.д.).