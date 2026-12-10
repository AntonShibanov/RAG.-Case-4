# Подготовка локальных документов и внешнего источника

Превращает папку с `.docx` во фрагменты для поиска, отчёт о качестве данных
и адаптер РуВики. Набор документов задаётся конфигом, код при смене не меняется.

## Архитектура

```
src/ragkb/contracts.py          Block / Document / Chunk, read_jsonl / write_jsonl
src/ragkb/normalize.py          чистка текста, страницы, оглавления, junk_ratio
src/ragkb/tokenize.py           основы слов, стоп-слова, слова-обёртки, same_term
src/ragkb/chunking.py           чанкинг по разделам, breadcrumb, страница фрагмента
src/ragkb/config.py             YAML + ${VAR} + приведение типов, строгие ключи
src/ragkb/display.py            подписи для консоли: страница, число фрагментов, текст ошибки
src/ragkb/ingest/loaders.py     реестр LOADERS: docx, txt, md
src/ragkb/ingest/pipeline.py    файлы -> документы -> дедуп -> фрагменты -> отчёт
src/ragkb/external/query.py     вопрос -> поисковые запросы
src/ragkb/external/settings.py  политика внешнего источника: YAML + EXTERNAL_*
src/ragkb/external/wiki.py      MediaWiki: релевантность, breaker, дедлайн, кэш
scripts/ingest_cli.py           build | validate | external | smoke
scripts/inspect_cli.py          просмотр корпуса: docs | show | chunk | find | stats | check
scripts/check_question.py      ручная проверка вопроса: база -> РуВики
scripts/demo.py                 самопроверка шести сценариев без GPU и LLM
configs/                        dataset_a.yaml, dataset_b.yaml - отличаются путями
```

## Что отдаётся дальше

`ingest_cli.py build` пишет в `out/<корпус>/`:

| файл | назначение | поля |
|---|---|---|
| `index/chunks.jsonl` | вход поискового индекса: по этим строкам строится индекс и берутся цитаты | `chunk_id`, `doc_id`, `title`, `topic`, `section`, `page`, `order`, `n_chars`, `breadcrumb`, `text` |
| `documents.jsonl` | паспорт документа для ссылок на источник и отчётов | `doc_id`, `title`, `topic`, `path`, `source_format`, `ocr`, `sha256`, `n_chars`, `n_blocks` |
| `ingest_report.json` | качество корпуса и проблемные файлы для страницы проверки | `n_files_found`, `n_documents`, `n_chunks`, `load_errors`, `unsupported_files`, `empty_documents`, `short_documents`, `duplicates`, `near_duplicates`, `quality`, `topics`, `elapsed_s` |

`chunk_id` уникален, `doc_id` - имя файла без расширения, `page` - страница
первого блока фрагмента (фрагмент может занимать несколько страниц) или `null`,
если в документе не было маркеров `[страница N]`. `breadcrumb` - заголовочный
путь документа отдельным полем: в `text` он не входит, иначе каждый фрагмент
получал бы ~170 символов служебного шума. Состав полей фиксирован: по нему
строятся индекс, цитаты и ссылки. Фрагменты лежат только в `index/`.

Размер фрагмента не превышает `max_chars` (по умолчанию 1400) при любом
`overlap_chars`, включая склейку коротких хвостов внутри раздела; неверные
значения размеров (`0`, `target_chars > max_chars`, `overlap_chars` больше
половины `max_chars`) отклоняются при загрузке конфига, а не урезаются молча.

Внешний источник отдаёт один объект на вопрос; решение «хватает ли данных»
принимает вызывающий код по `confidence`:

```python
from ragkb.external.settings import external_config
from ragkb.external.wiki import WikiSource

status = WikiSource(external_config()).search(question, k=2)
# status.status -> ok | empty | unavailable | disabled | not_needed
# status.confidence, status.confidence_label, status.query_used, status.passages
```

## Команды

| файл | что делает |
|---|---|
| `setup.bat` | создаёт `.venv` и ставит зависимости |
| `demo.bat` | тесты, сборка корпуса, проверки приёмки, демонстрация |
| `check.bat` | ручная проверка вопроса: локальная база, при отсутствии слов автоматически РуВики |
| `ext.bat` | один запрос к внешнему источнику |
| `swap.bat` | собирает индекс по другому корпусу и проверяет его |

## Ручная проверка вопроса

```
check.bat "Какие требования к паролям?"                  -> сценарий 1: слова есть в базе
check.bat "Что такое фотосинтез?" --external             -> сценарий 2: слов нет, идём в РуВики
```

Инструмент отвечает на вопрос «есть ли предмет вопроса в базе» по
вхождению основ слов в текст фрагментов и печатает документы, где они встречаются.
Если ни одно слово вопроса в корпусе не найдено, тот же вопрос уходит в РуВики -
наружу отправляется только текст вопроса, локальные документы не передаются.
Вердикт считается по лучшему фрагменту: доля слов вопроса, совпавших в одном
фрагменте, не меньше 0.5. Сбой внешнего источника не прерывает работу: печатается
`unavailable`, код возврата 1, исключения нет.

Коды возврата: 0 — слова вопроса есть в базе или внешний источник ответил,
1 — ни в базе, ни во внешнем источнике, 2 — неверный ввод.

## Другой корпус (Dataset B)

```bat
swap.bat C:\path\to\Dataset_B\documents
```

То же через CLI, если нужен свой каталог вывода:

```bat
.venv\Scripts\python.exe scripts\ingest_cli.py build --config configs\dataset_b.yaml --out out\dataset_b
.venv\Scripts\python.exe scripts\ingest_cli.py validate --report out\dataset_b\ingest_report.json
```

Манифест читается в `utf-8-sig`, битая строка манифеста
попадает в `load_errors` с номером строки и не прерывает прогон.

`build` берёт путь из `RAG_DOCUMENTS_PATH` или YAML; остальные переменные:
`RAG_MANIFEST_PATH`, `EXTERNAL_ENABLED`, `EXTERNAL_BASE_URL`, `EXTERNAL_TIMEOUT_SEC`.
Переменные `EXTERNAL_*` читает `external` в CLI; пустое значение переменной
не отменяет значение из YAML. Без манифеста `doc_id` берётся
из имени файла, битые и пустые файлы попадают в `load_errors`, файлы незнакомого
формата - в `unsupported_files`, прогон не прерывается.

Два файла с одинаковым именем в разных папках дают одинаковый `doc_id` — прогон
останавливается с `doc_id collision`. Лечится `dataset.id_from: relpath` в конфиге.

## Контракт передачи

Файл `out/<корпус>/index/chunks.jsonl` (поля описаны выше) и объект
`WikiSource` со статусами `ok | empty | unavailable | disabled | not_needed` и полем
`confidence`.

## Ограничения

- Таблицы индексируются плоским текстом через `|`; структура ячеек не восстанавливается.
- В корпусе один заголовок на документ, поэтому раздел совпадает с его названием
  и `breadcrumb` выглядит как «документ › документ».
- Номер страницы есть только там, где были маркеры `[страница N]`, иначе `null`.
- Кэш внешнего источника живёт в памяти процесса: 900 с, не больше 256 записей,
  breaker после 3 сбоев, дедлайн 5 с на весь запрос. `cache_max_entries: 0`
  выключает кэш, `timeout_s` вне `(0, 60]` отклоняется конфигом.
- Шаблонные фразы ищутся только на корпусе из трёх и более документов
  (`ingest.boilerplate_min_documents`): на меньшем «повторяется везде» и
  «содержательное» неразличимы.
- Объединённая ячейка таблицы попадает в текст один раз, а не по числу колонок.
- Поддерживаются `.docx` и `.txt`/`.md`, т.к. на них держатся `smoke` и тесты битых файлов. 
  Остальные форматы попадают в `unsupported_files`.
