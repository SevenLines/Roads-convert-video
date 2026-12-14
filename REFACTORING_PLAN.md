# План рефакторинга (по AGENTS.md)

Правила проекта:

1. **Не делай коммиты пока их не одобрит пользователь.**
2. **Располагай элементы дизайна только в ui-файлах, не создавай компоненты динамически.**
3. **Если несколько функций выполняют действия, связанные с одной бизнес-логикой, — объединяй их в классы.**

Ниже — что именно нарушает каждое правило, что предлагается сделать и в каком порядке.
Коммитов нет: по завершении этапа показываю diff, коммит делаем только после подтверждения.

---

## 0. Итоги аудита

### Нарушения правила 2 (дизайн в коде, компоненты создаются динамически)

| Место                                                 | Что происходит                                                                                                                                                                                                                      |
|-------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `pages/track_page.py:761-792` `_replace_label()`      | На месте `lblStartPhoto` из `main_window.ui` **в рантайме создаётся** новый `QLabel` (`_FrameLabel`), копируются `sizePolicy`, `alignment`, `styleSheet`, `objectName`; при отсутствии layout **создаётся `QVBoxLayout`** (`:768`). |
| `pages/track_page.py:706-729` `_add_distance_label()` | **Создаётся `QLabel`** «Пройдено: …» и вставляется в раскладку панели кадра; оформление задаётся в коде (`setContentsMargins`, `setMinimumHeight`, `setStyleSheet("font-weight: 700;")`, `setSizePolicy`).                          |
| `pages/track_page.py:794-807` `show_folders()`        | **Создаются `QPushButton`** (по одному на папку съёмки) с `objectName="btnFolder"`, размер в коде.                                                                                                                                  |
| `pages/track_page.py:249-251`                         | Динамическому ярлыку присваивается `self._lbl_start._track_map = self` — обход классов вместо сигналов.                                                                                                                             |
| `pages/roads_page.py:35-36`                           | Пропорции колонок окна (stretch 0/0/1) задаются в коде, хотя это свойство layout и место ему в `.ui`.                                                                                                                               |
| `pages/roads_page.py:47-54`                           | Иконки кнопок (`refresh`, `select_all`, …) и их размер задаются в коде.                                                                                                                                                             |
| `pages/roads_page.py:29-33, 87-89`                    | Ширина колонок таблицы и высота строк — в коде (частично неизбежно, см. этап 3).                                                                                                                                                    |

Не нарушение, но мусор: `ui/database_dialog.ui` нигде не используется (упомянут только в `README.md:127`).

### Нарушения правила 3 (одна бизнес-логика размазана по функциям/копипасте)

| Место                                                                                                                      | Что дублируется                                                                                                                                                                                                                                       |
|----------------------------------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `pages/convert_page.py:51-58`, `pages/report_page.py:78-86`, `pages/svpd_page.py:58-67`, `pages/svpd_import_page.py:41-58` | Класс `CloseGuard` **объявлен внутри `__init__`**, 4 почти идентичные копии (различается только политика: отменить или не закрывать).                                                                                                                 |
| То же + `svpd_page.py:78-83`, `report_page.py:88-93`, `convert_page.py:64-69`, `svpd_import_page.py:69-76`                 | `_set_running()` — 4 копии.                                                                                                                                                                                                                           |
| То же                                                                                                                      | `_browse()` — 3 копии; `_on_progress()` — 4 копии; `_on_done()`/`_finish()` — 4 копии; `_cancel()` — 4 копии; `exec()` — 4 копии.                                                                                                                     |
| `pages/svpd_page.py:71-100+` и `pages/svpd_import_page.py:78-100+`                                                         | Очередь задач (`_queue`, `_current`, `_total`, `_cancelled`, `_finished`, `_start_next`, `_finish`) — один и тот же алгоритм, две реализации.                                                                                                         |
| `pages/roads_page.py:190-197`, `:202-210`, `:214-222`                                                                      | Сбор отмеченных `road_ids` + проверка «ничего не отмечено» — 3 копии (в `_convert`, `_create_reports`, `_export_svpd`).                                                                                                                               |
| `pages/roads_page.py:117-160` `refresh()`                                                                                  | В одном методе: SQL-запросы, склейка съёмок, заполнение таблицы, ошибки UI.                                                                                                                                                                           |
| `pages/track_page.py:55-118`                                                                                               | Геометрия модульными функциями: `decode_image_points`, `xy_to_latlon`, `densify_points`, `_cumulative_distance`, `_format_distance`.                                                                                                                  |
| `pages/track_page.py:121-132`                                                                                              | `_add_label_to_pixmap` — рисование подписи в стороне от класса кадра.                                                                                                                                                                                 |
| `pages/track_page.py:560-623`, `:668-702`, `:329-343`                                                                      | Построение folium-карты (`_render_combined_map`, `_render_map_attr_only`, `_add_cursor_marker`, `fit`) — «бизнес-логика карты» внутри координатора.                                                                                                   |
| `pages/track_page.py:273-301` + `:444-462` + `:625-644`                                                                    | Сброс 12 полей состояния (`_attr_points`, `_traj_*`, `_cursor_*`…) — 3 копии.                                                                                                                                                                         |
| `pages/track_page.py:367-442`                                                                                              | Работа с «маршрутом» (точки + накопленный путь + длина + доля) размазана по 4 методам с повторной веткой `if self._current_mode == "camera"`.                                                                                                         |
| `utils/video.py:39-186`                                                                                                    | Модульные функции ffmpeg/ffprobe (`ffmpeg_available`, `probe_duration`, `probe_video_info`, `count_frames`, `frame_command`, `parse_rate`) + модульные кэши `_DURATION_CACHE`, `_VIDEO_INFO_CACHE`; рядом `has_novatel_subfolder`, `find_video_file`. |
| `trajectory.py:15-43`                                                                                                      | `decode_track` + `export_trajectory` + константы формата — одна тема, две свободные функции.                                                                                                                                                          |
| `common.py` целиком                                                                                                        | Три несвязанные темы в одном модуле функциями: настройки (`load_settings`/`save_settings`), подключение (`pick_driver`/`make_engine`), UI (`load_ui`/`load_style`/`logo_icon`).                                                                       |
| `models/road.py:19-111`                                                                                                    | `_thin`, `_median`, `_shift_to_track`, `align_to_track`, `to_xy`, `median_dist`, `get_track` — геометрия трека/оси рядом с ORM-моделью; `align_to_track` импортируется ещё и в `track_page.py`.                                                       |

---

## 1. Целевая структура

```
common.py                    -> Settings, Db, Ui          (этап 2)
ui/                          -> все виджеты и оформление   (этап 3)
pages/dialog_base.py  (new)  -> JobDialog, WorkerCloseGuard, JobQueue   (этап 4)
pages/roads_table.py  (new)  -> RoadsTable (вид таблицы дорог)          (этап 5)
repositories/         (new)  -> RoadsRepository (запросы по дорогам/съёмкам) (этап 5)
pages/frame_label.py  (new)  -> FrameLabel (QLabel с перемоткой)        (этап 3)
pages/track_renderer.py(new) -> TrackMapRenderer (folium/JS)            (этап 6)
utils/geo.py          (new)  -> GeoMath / Route                         (этапы 6, 8)
utils/video.py               -> FfmpegProbe, VideoLocator + существующие VideoFrameController/VideoConverter (этап 7)
trajectory.py                -> Trajectory                              (этап 8)
pages/track_page.py          -> TrackMap = координатор (карта+видео+курсор)
```

Правила размещения после рефакторинга:

- виджет, его геометрия, отступы, шрифт, цвет — только `.ui`/`style/app.qss`;
- в коде — только данные (текст, элементы списка, pixmap кадра) и логика;
- каждый класс — одна бизнес-тема; классы не объявляются внутри функций;
- одинаковое поведение диалогов — в базовом классе, не копипастой.

---

## 2. Этапы

### Этап 1. Базовый класс диалогов с фоновой задачей (правило 3) — самый большой выигрыш

Новый `pages/dialog_base.py`:

- `WorkerCloseGuard(QObject)` — вынести из `__init__` четырёх страниц; параметр политики:
  `on_close="cancel"` (convert/report/svpd) или `on_close="block"` (svpd_import, где вызов
  процедуры прервать нельзя, возвращаем `True` и пишем статус).
- `JobQueue` — состояние очереди: `reset(items)`, `next()`, `current`, `total`, `cancelled`,
  `progress_base(step)` (сейчас `(self._current - 1) * STEPS` считается в двух местах).
- `JobDialog` — общий каркас: `dlg`, `worker`, `exec()`, `_set_running()`, `_log()`,
  `_browse(caption, start_env)`, `_on_progress()` -> `_on_step()`, `_on_done()` -> `_on_result()`,
  `_finish()`, `_cancel()`, размер прогресс-бара, тексты «Отменено/Готово».
  Наследники задают: имя `.ui`, набор управляемых виджетов (`controls`), `steps_per_item`,
  `make_worker()`, `format_result()`.

Миграция: `convert_page.py`, `report_page.py`, `svpd_page.py`, `svpd_import_page.py`
становятся маленькими классами (только то, что специфично: какие виджеты блокировать,
какой worker создавать, что писать в лог по результату).

Проверка: в `pages/` не остаётся `class CloseGuard`, `_set_running` встречается один раз.

### Этап 2. `common.py` -> три класса (правило 3)

- `Settings` — `load()`, `save(**updates)`, `DEFAULT_SERVER`, путь к `settings.json`.
- `Db` — `pick_driver()`, `make_engine(server, database, login, password)`.
- `Ui` — `load(name, parent)`, `style()`, `logo()`, `UI_DIR/STYLE_DIR/RES_DIR`.

Старые имена оставить тонкими обёртками на один релиз не нужно: файл небольшой,
обновляем импорты в 7 файлах сразу. Точки входа: `main.py`, `connection_page`,
`roads_page`, `report_page`, `convert_page`, `svpd_page`, `svpd_import_page`.

### Этап 3. Дизайн — в `.ui` (правило 2)

1. `pages/frame_label.py`: `FrameLabel(QLabel)` — вся логика кадра: колесо/клики,
   `resized`-сигнал, хранение `raw`/`frame_box`, `set_frame(pixmap, text, time)`.
   Вместо `_lbl_start._track_map = self` — сигнал `step_requested(role, direction, frames, seconds)`,
   который `TrackMap` подключает к своему обработчику.
2. `ui/main_window.ui`:
    - `lblStartPhoto` -> `<widget class="FrameLabel" name="lblStartPhoto">` + `customwidgets`
      (`extends QLabel`, `header pages/frame_label.h`); `common.Ui.load()` вызывает
      `loader.registerCustomWidget(FrameLabel)` — тогда класс создаётся загрузчиком, а не подменой.
    - добавить `lblFrameDistance` (QLabel) первым элементом `framesLayout`;
      оформление (`font-weight:700`, `indent`, `minimumHeight`, `sizePolicy`) — в `.ui`,
      шрифтовые правила — в `style/app.qss` по `#lblFrameDistance`.
    - пропорции колонок главного окна (stretch 0/0/1) — свойствами `<item>` в `.ui`.
3. Папки съёмок: вместо генерации кнопок — `QListWidget foldersList` + `QPushButton btnOpenFolder`
   в `.ui` (элементы списка — данные, не компоненты); оформление `#foldersList`/`#btnOpenFolder`
   переносим из `QPushButton#btnFolder` в `app.qss`.
4. Иконки кнопок `roads_page.py:47-54`: вариант A (предпочтительный) — `resources/icons.qrc`
    + `pyside6-rcc` -> `resources_rc.py`, иконки прописать в `.ui`; вариант B — один помощник
      `Ui.apply_icons(win)` с таблицей «кнопка -> файл», вызываемый из `Ui.load()`.
      Решение фиксирую отдельно перед этим шагом.
5. Ширина колонок `QTableWidget` в Designer не хранится — оставляем в коде, но переносим
   в `RoadsTable` (этап 5), чтобы это было одно место, а не размазано по странице.
6. Удалить `ui/database_dialog.ui` (не используется) и строку о нём из `README.md`.

Итог этапа: в `pages/` и `utils/` нет `QLabel(`, `QPushButton(`, `QVBoxLayout(`, `setStyleSheet(`.

### Этап 4. `roads_page.py` -> сервис + вид (правило 3)

- `repositories/roads_repository.py`: `RoadsRepository(engine)` — `list_roads()`,
  `surveys_by_road(ids)`, `roads_by_ids(ids)`; убирает SQL из `refresh()`, `convert_page`
  и `report_page` (там одинаковый join `Survey_Item -> Survey_Section -> High -> Way -> Road`).
- `pages/roads_table.py`: `RoadsTable(QTableWidget)` — `fill(rows, checked_ids)`,
  `selected_road_ids()`, `set_all(state)`, `apply_filter(text)`, `update_count()`,
  `apply_column_widths()`. Три копии «собрать отмеченные id» и три копии «ничего не отмечено»
  сворачиваются в `selected_road_ids()` + один помощник показа сообщения.
- `RoadsPage` остаётся координатором: подписки на кнопки, вызовы диалогов, `_reconnect`.

### Этап 5. `track_page.py` -> геометрия, маршрут, рендер (правила 2 и 3)

- `utils/geo.py`:
    - `GeoMath`: `xy_to_latlon`, `densify`, `cumulative_distance`, `distance_to_between`,
      `format_distance`, `decode_image_points` (формат `Image_Points` — константы внутри класса).
    - `Route`: `points`, `cum`, `total`; методы `point_at_fraction()`, `fraction_at_point(p, max_m)`,
      `is_empty`. Убирает ветвление `_current_mode == "camera"` из 4 методов и три копии сброса.
- `pages/track_renderer.py`: `TrackMapRenderer(view)` — `render_combined(rows, attr_points)`,
  `render_attr(points)`, `cursor` (маркер), `fit()`, `set_placeholder(text)`.
  Наружу — только `view`, `bounds`, `map_name`; folium-объекты не покидают класс.
- `TrackMap`: сброс состояния -> `_reset_state()`; `_replace_label`/`_add_distance_label`/
  `show_folders` удаляются (этап 3); остаются загрузка съёмки (`show_track`), режим «по дороге»
  (`show_road_track`), связка с `VideoFrameController`, `step_frame`, `_export`.

### Этап 6. `utils/video.py` -> `FfmpegProbe` + `VideoLocator` (правило 3)

- `FfmpegProbe`: `available()`, `duration(path)`, `rate(value)`, `info(path)`, `count_frames(path)`,
  `frame_command(path, seek, out)`; кэши `_DURATION_CACHE`/`_VIDEO_INFO_CACHE` — поля класса,
  а не модульные глобалы.
- `VideoLocator`: `CAMERAS`, `VIDEO_SUFFIXES`, `has_novatel(folder)`, `camera_file(folder)`.
- `VideoFrameController`, `VideoConverter`, `FrameWorker`/`FramesWorker`/`ScrollWorker` уже классы —
  не трогаем, только переводим их на `FfmpegProbe`/`VideoLocator`.
- `ffmpeg_available()` в `convert_page.py` заменяется на `FfmpegProbe.available()`.

### Этап 7. `trajectory.py` -> `Trajectory` (правило 3)

`Trajectory`: `HEADER_SIZE`, `EPOCH_DT`, `decode(blob)`, `export(engine, survey_id, road_name, desc, path)`,
`rows`. Использование: `track_page.show_track`, `models/road.py::get_track`, `TrackMap._export`.

### Этап 8. `models/road.py` -> геометрия в `utils/geo.py` (правило 3)

`_thin`, `_median`, `_shift_to_track`, `align_to_track`, `to_xy`, `median_dist`, `get_track`
переносятся в `GeoMath`/`TrackAlign` в `utils/geo.py`; импорт `align_to_track` в `track_page`
меняется на класс. `Road` остаётся ORM-моделью (`get_main_axe`, `get_length`,
`get_main_axe_coordinates`).

---

## 3. Что НЕ трогаем

- `table_generators/*` и `generators/*` — уже классы, дублей нет; правки только если
  понадобятся из-за смены `RoadsDB`/`Trajectory`.
- `utils/svpd_service.py` — уже `SVPDService` + воркеры; правим только точку вызова из `svpd_page`.
- Схему БД, SQL-процедуры, формат `.svpd`, шаблоны `.docx`.
- Поведение UI (тексты, hotkeys, отмена) — рефакторинг без изменения функционала.

## 4. Порядок и проверки

Порядок: 1 -> 2 -> 3 -> 4 -> 5 -> 6 -> 7 -> 8 (каждый этап самостоятелен и запускаем).

После каждого этапа:

1. `python -m compileall` по изменённым файлам (или `get_compilation_errors`).
2. Ручная проверка сценария: подключение -> список дорог -> выбор -> карта/видео (колесо,
   Shift, Ctrl, resize окна) -> конвертация -> отчёт -> выгрузка СВПД -> импорт СВПД.
3. Контрольные grep-и (правило 2): нет `QLabel(`/`QPushButton(`/`QVBoxLayout(`/`setStyleSheet(`
   в `pages/`; нет `class X` внутри функций (правило 3).
4. Показать diff, дождаться одобрения, только потом коммит.

## 5. Риски

- `QUiLoader.registerCustomWidget` — обязателен для `FrameLabel`; если в дизайнере файл
  открывается без плагина, widget покажется обычным `QLabel` (визуально не ломается).
- `QTableWidget` и `QWebEngineView` в `.ui` уже используются — новых зависимостей нет.
- Перенос stretch в `.ui` может изменить минимальные размеры окна: сравнить скриншотом до/после.
- `svpd_import` нельзя прерывать на середине — политика `on_close="block"` сохраняется в базовом классе.
