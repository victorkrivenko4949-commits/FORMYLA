# Изменение точности времени активности в PostgreSQL

Для существующей таблицы нужна отдельная миграция. SQL ниже требует проверки на копии с той же схемой, что у выбранного развёртывания. Миграция автоматически не запускается. Если транзакция записи завершается ошибкой, сервис возвращает ноль за этот интервал.

## Почему это влияет на статистику

Клиент отправляет время примерно раз в 20 секунд. Сервис сверяет заявку с интервалом `now - last_beat + 3` и начисляет только целые секунды. В PostgreSQL тип [real занимает четыре байта, double precision восемь](https://www.postgresql.org/docs/current/datatype-numeric.html). В диапазоне Unix-времени 2026 года соседние значения binary32 отличаются на 128 секунд. На SQLite тип [REAL уже хранит binary64](https://www.sqlite.org/floatingpoint.html).

Пример из регрессионного теста. Четыре запроса по 20 секунд поступают с отсчётами 0, 20, 40 и 40,875 с от 1767261640,125. В binary32 все четыре значения превращаются в 1767261696. При старом типе сервер засчитает 20, 0, 0 и 0 секунд. С binary64 он засчитает 20, 20, 20 и 3. Последнее ограничение сохраняет действующий допуск +3 с для задержек сети. В другой части интервала округление вниз допускает завышение повторных заявок. Числа описывают один сценарий. По ним нельзя оценить долю потерь всей аудитории.

## Новая и существующая таблицы

`CREATE TABLE IF NOT EXISTS` только создаёт отсутствующие таблицы. Патч ставит `DOUBLE PRECISION` для новых PostgreSQL, сохраняет `REAL` для SQLite и не выполняет DDL миграции из веб-запроса. Для ранее развёрнутого PostgreSQL нужна отдельная операция оператора.

1. В той же схеме, что использует приложение, проверить структуру, размер, владельца таблицы, наличие зависимых представлений, резервной копии и места для переписывания. SQL ниже предполагает схему `public`. Если рабочая схема другая, указать её явно во всех выражениях. Сверить таблицу, которую разрешает `search_path` приложения. В запросах нет телефонов, ответов, идентификаторов пользователей или строк активности.

```sql
SELECT current_schema(), to_regclass('site_time_beat') = to_regclass('public.site_time_beat') AS expected_relation;
SELECT table_schema, data_type, is_nullable, column_default
FROM information_schema.columns
WHERE table_name = 'site_time_beat' AND column_name = 'last_beat';
SELECT pg_size_pretty(pg_total_relation_size('public.site_time_beat')) AS relation_size;
```

2. Если столбец уже `double precision`, операция не нужна. Если таблицы нет, её создаст обновлённый код. Для неожиданных схем, типов, секционирования, триггеров или зависимостей сначала проверить соответствие. При обычном `real NOT NULL DEFAULT 0` проверить переход на отдельной копии. Для расчёта окна учесть [перезапись таблицы и эксклюзивную блокировку ALTER TABLE](https://www.postgresql.org/docs/current/sql-altertable.html). Заранее приостановить обработку запросов времени и дождаться завершения долгих транзакций. Потери измерений во время паузы отметить как неполное покрытие.

3. Провести операцию один раз в согласованное окно обслуживания. Пример использует [локальные ограничения ожидания и длительности запроса](https://www.postgresql.org/docs/current/runtime-config-client.html). Значения 2 и 60 секунд задают бюджет этой попытки, его следует сверить с результатом репетиции. При тайм-ауте или ошибке выполнить `ROLLBACK` и перенести попытку. Отключать ограничения для продолжения работы сайта не требуется.

```sql
BEGIN;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '60s';
LOCK TABLE public.site_time_beat IN ACCESS EXCLUSIVE MODE;
DO $migration$
DECLARE old_type regtype;
BEGIN
  SELECT atttypid::regtype INTO STRICT old_type
  FROM pg_catalog.pg_attribute
  WHERE attrelid = 'public.site_time_beat'::regclass
    AND attname = 'last_beat' AND NOT attisdropped;
  IF old_type = 'real'::regtype THEN
    ALTER TABLE public.site_time_beat
      ALTER COLUMN last_beat TYPE double precision USING last_beat::double precision;
  ELSIF old_type <> 'double precision'::regtype THEN
    RAISE EXCEPTION 'Unexpected type of last_beat %', old_type;
  END IF;
END;
$migration$;
COMMIT;
ANALYZE public.site_time_beat (last_beat);
```

4. Повторить проверку метаданных. Убедиться в `double precision`, `NOT NULL` и нулевом значении по умолчанию. На тестовой схеме проверить два последовательных запроса с шагом в 20 секунд. После успешной проверки вернуть обработку запросов и проверить агрегаты ошибок.

Расширение типа сохраняет точные представимые старые значения, но не восстанавливает утраченные секунды, не корректирует историю и не пересчитывает серии. Первое обращение существующего пользователя может учитывать прежнюю округлённую отметку. При откате приложения более точный тип остаётся совместимым с предыдущей версией. Обратная конвертация в `real` снова потеряет точность.

## Воспроизведение без приложения

В папке этого предложения при установленном Python, Flask, Flask-Login, SQLAlchemy и pytest запустить `python -B -m pytest -q --noconftest -p no:cacheprovider tests/test_site_stats_precision.py`. Пакет читает локальную копию сервиса, использует SQLite в памяти и проверяет PostgreSQL DDL через перехват команд. Имитируется только округление прежнего типа. Реальный PostgreSQL и текст операторской миграции этим тестом не выполняются.
