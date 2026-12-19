# План рефакторинга — статус

Пожелание пользователя: существующие комментарии не удалять, оставлять на русском. Новые комментарии и docstring добавлять на русском. Коммиты без согласия не выполнять.

## Выполнено

### Видео
- `utils/video_timeline.py: VideoTimeline`: расчеты временной шкалы видео и маршрута отделены; `utils/video.py: VideoFrameController` делегирует им расчет.
- `utils/video_ffmpeg.py: FfmpegProbe`: ffprobe, кэширование метаданных, разбор частоты и построение команды извлечения кадра выделены из `utils/video.py`; старый импорт `utils.video.FfmpegProbe` сохранен.

### Геометрия и генераторы таблиц
- `utils/geo.py: GeoMath`, `TrackAlign`, `Route`: вычисления геометрии, выравнивания оси и навигации по маршруту организованы по классам. `TrackAlign.track_of` сохранен как используется в `models/road.py`; импорт `Trajectory` внутри метода сделан локальным для предотвращения циклического импорта.
- `table_generators/generators.py: _positive_length_items(items)`: объединена фильтрация положительной длины для трех генераторов; пороговая классификация в `_prepare_ranges` упрощена с сохранением границ и ключей результата.

### SVPD
- `utils/svpd_file.py: inspect_svpd_file(path)`: проверка Access-файла и предупреждения выделены в отдельный модуль; импорт через `utils.svpd_service` сохранен.
- `utils/svpd_schema.py`: выделены `access_type`, `normalize`, `svpd_bytes`, `svpd_guid`, `IMPORT_CONVERTERS`; прежние функции доступны через `utils.svpd_service`.
- Добавлены `tests/test_svpd_file.py`, `tests/test_svpd_schema.py`.

### Excel
- `generators/excel_styles.py`: выделены стили, форматтеры и проверка имен листов.
- `generators/excel_report_generator.py` использует вынесенные помощники; публичные `check_sheet_names`, `SHEET_NAME_MAX`, `SHEET_NAME_FORBIDDEN` сохранены импортами из прежнего модуля.
- Добавлен `tests/test_excel_styles.py`.

### Тесты и проверки
- Новые файлы тестов: `tests/test_geo.py`, `tests/test_video_ffmpeg.py`, `tests/test_video_timeline.py`, `tests/test_svpd_file.py`, `tests/test_svpd_schema.py`, `tests/test_excel_styles.py`.
- `.venv\\Scripts\\python.exe -m compileall -q .` — успешно.
- `.venv\\Scripts\\python.exe -m unittest discover -s tests -v` — все 37 тестов проходят.
- Совместимость старых импортов ffmpeg/SVPD проверена.

## Осталось выполнить

1. Видео: вынести workers и конвертер в отдельные модули, добавить тесты отмены и файловой конвертации.
2. SVPD: выделить операции импорта/экспорта и метаданных; покрыть транзакционные ветки и отмену.
3. Трек: разделить загрузку маршрута, карту, навигацию по папкам/экспорт и видео; требуется Qt/UI-проверка.
4. Excel: дальнейшее отделение сбора данных от форматирования и проверка эталонных файлов.
5. Остальные страницы: аудит SQL и обработчиков, перенос доменной логики в repositories/services.
6. Полная приемка UI, БД, видео, SVPD и тестов.

План еще не завершен: оставшиеся пункты требуют отдельных правок и проверки реальных сценариев.
