"""Ручная проверка вопроса: есть ли он в локальной базе и что скажет внешний источник.

    python scripts/check_question.py "Какие требования к паролям?"
    python scripts/check_question.py            # спросит вопрос в консоли

Сценарий 1: слова вопроса находятся в корпусе -> печатаются документы, где они есть.
Сценарий 2: слов в корпусе нет -> тот же вопрос уходит в РуВики.

Ранжирования здесь нет: инструмент показывает, есть ли предмет вопроса в базе,
и отдаёт внешний источник вызывающему коду. Подбор фрагментов под вопрос — задача поиска.

Коды возврата: 0 — слова вопроса есть в корпусе, 1 — нет, 2 — неверный ввод.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from ragkb.display import page_label, short_detail
from ragkb.external.query import content_words
from ragkb.external.settings import external_config
from ragkb.external.wiki import WikiSource
from ragkb.tokenize import tokenize

# Слова вопроса, которые не сужают предмет: без их отсева порог покрытия бесполезен.
SCAFFOLD = frozenset("""что такое скажите расскажи расскажите подскажи подскажите объясни
    поясни можно нужно есть ли бывает какой какие какая сколько где когда""".split())
# Покрытие округляется вниз: 1 из 2 термов ещё не повод говорить «в базе есть».
COVERAGE_MIN = 0.5
SNIPPET_CHARS = 170


def load_chunks(out_dir: Path) -> tuple[list[dict[str, Any]], list[set[str]]]:
    """Читает фрагменты и заранее считает наборы основ: на 1809 фрагментах это 4 секунды."""
    path = out_dir / "index" / "chunks.jsonl"
    if not path.is_file():
        raise SystemExit(f"фрагменты не найдены: {path}\n"
                         f"соберите: .venv\\Scripts\\python.exe scripts\\ingest_cli.py build "
                         f"--out {out_dir}")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows, [set(tokenize(row.get("text") or "")) for row in rows]


def question_terms(question: str) -> list[str]:
    """Основы содержательных слов вопроса без вопросительной оболочки."""
    terms: list[str] = []
    for word in content_words(question):
        if word.lower() in SCAFFOLD:
            continue
        for stem in tokenize(word):
            if stem not in terms:
                terms.append(stem)
    if terms:
        return terms
    return list(dict.fromkeys(tokenize(question)))


def related(term: str, other: str) -> bool:
    """Одна лемма: совпадение основы.

    Сравнение по префиксу пробовали и отказались: на этом корпусе 5 символов путали
    «университет» с «универсальный», 6 — «командировка» с «командир». Точное равенство
    проверено на десяти контрольных вопросах: вердикт верный во всех десяти.
    """
    return term == other


def analyse(rows: list[dict[str, Any]], stems: list[set[str]], terms: list[str]) -> dict[str, Any]:
    """Где встречаются основы вопроса: по словам и лучший фрагмент по числу совпавших."""
    per_term = {}
    for term in terms:
        ids = [index for index, chunk_stems in enumerate(stems)
               if any(related(term, stem) for stem in chunk_stems)]
        per_term[term] = ids
    counts: dict[int, int] = {}
    for ids in per_term.values():
        for index in ids:
            counts[index] = counts.get(index, 0) + 1
    best_index = max(counts, key=lambda index: (counts[index], -index)) if counts else None
    best = counts[best_index] if best_index is not None else 0
    coverage = best / len(terms) if terms else 0.0
    return {
        "per_term": per_term,
        "absent": [term for term, ids in per_term.items() if not ids],
        "best_index": best_index,
        "best": best,
        "coverage": coverage,
        "in_corpus": coverage >= COVERAGE_MIN,
    }


def snippet(text: str, terms: list[str], limit: int = SNIPPET_CHARS) -> str:
    """Подстрока вокруг первого совпавшего слова, чтобы было видно контекст."""
    lowered = text.lower().replace("ё", "е")
    for term in terms:
        key = term[:5].replace("ё", "е")
        index = lowered.find(key)
        if index >= 0:
            start = max(0, index - limit // 3)
            piece = " ".join(text[start:start + limit].split())
            return ("…" if start else "") + piece + "…"
    return " ".join(text[:limit].split()) + "…"


def render_local(rows: list[dict[str, Any]], terms: list[str], found: dict[str, Any]) -> str:
    """Сценарий 1: слова вопроса есть в базе — показываем, где именно."""
    lines = [f"Термины:   {', '.join(terms)}", ""]
    if found["best_index"] is not None:
        row = rows[found["best_index"]]
        lines.append(f"Лучший фрагмент: {row['chunk_id']} · {row['doc_id']} · "
                     f"{page_label(row.get('page'))} · совпало {found['best']} из {len(terms)}")
        lines.append(f"  «{snippet(row.get('text') or '', terms)}»")
        lines.append("")
    shared = sum(1 for ids in found["per_term"].values() if ids)
    lines.append(f"Вердикт: слова вопроса есть в локальной базе — {shared} из {len(terms)} "
                 f"встречаются, покрытие {found['coverage']:.2f}")
    lines.append("")
    lines.append("Документы, где встречаются слова вопроса:")
    by_doc: dict[str, list[str]] = {}
    for term, ids in found["per_term"].items():
        for index in ids:
            doc_id = rows[index]["doc_id"]
            by_doc.setdefault(doc_id, [])
            if term not in by_doc[doc_id]:
                by_doc[doc_id].append(term)
    ranked = sorted(by_doc.items(), key=lambda item: (-len(item[1]), item[0]))
    for doc_id, hits in ranked[:10]:
        lines.append(f"  {doc_id:14s} совпало {len(hits)}: {', '.join(hits)}")
    if len(ranked) > 10:
        lines.append(f"  … и ещё {len(ranked) - 10} документов")
    return "\n".join(lines)


def render_external(status: Any) -> str:
    """Сценарий 2: что вернул внешний источник, включая отказ и сбой."""
    head = (f"Статус:    {status.status} · {status.confidence_label or '—'} "
            f"({status.confidence:.2f}) · {status.latency_ms} мс")
    lines = [head]
    if status.query_used:
        lines.append(f"Запрос:    {status.query_used!r}")
    if status.detail:
        lines.append(f"Детали:    {short_detail(status.detail)}")
    for passage in status.passages:
        lines += ["", f"  {passage.title} · оценка {passage.score:.2f} · {passage.lang or '—'}",
                  f"  {passage.url}",
                  f"  {' '.join(passage.text.split())[:SNIPPET_CHARS]}…"]
    return "\n".join(lines)


def ask_once(question: str, out_dir: Path, external: bool, base_url: str | None) -> int:
    """Один вопрос: сначала локальная база, при отсутствии слов — внешний источник."""
    started = time.perf_counter()
    rows, stems = load_chunks(out_dir)
    print(f"Индекс: {len(rows)} фрагментов загружен за {time.perf_counter() - started:.1f} с")
    print(f"Вопрос: {question}")
    terms = question_terms(question)
    if not terms:
        print("В вопросе нет слов, которые можно искать. Пример: check.bat \"отпуск\"")
        return 2
    found = analyse(rows, stems, terms)
    if found["in_corpus"]:
        print()
        print("--- Сценарий 1: ответ есть в локальной базе ---")
        print(render_local(rows, terms, found))
        return 0

    print()
    print("--- Слова вопроса в локальной базе не найдены ---")
    if found["absent"]:
        print(f"Нет ни разу: {', '.join(found['absent'])}")
    if not external:
        print("Внешний источник выключен: check.bat \"вопрос\" --external")
        return 1

    print()
    print("--- Сценарий 2: тот же вопрос уходит в РуВики ---")
    on_wire = " ".join(content_words(question)) or question
    print(f"Наружу уходит только: {on_wire!r}; локальные документы не передаются")
    try:
        source = WikiSource(external_config(base_url=base_url))
        status = source.search(question, k=2)
    except Exception as exc:  # noqa: BLE001 — сбой сети не должен ронять инструмент
        print(f"Внешний источник недоступен: {type(exc).__name__}: {exc}")
        return 2
    print(render_external(status))
    return 0 if status.status == "ok" else 1


def _repl(out_dir: Path, external: bool, base_url: str | None) -> int:
    """Интерактивный режим: вопрос за вопросом, :quit для выхода."""
    rows, stems = load_chunks(out_dir)
    print(f"{len(rows)} фрагментов в базе. Команды: :ext — внешний источник вкл/выкл, "
          f":docs — документы, :quit — выход")
    while True:
        try:
            raw = input("\nВопрос> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not raw:
            continue
        if raw.startswith(":"):
            command = raw[1:].strip().lower()
            if command in {"quit", "q", "exit"}:
                return 0
            if command == "ext":
                external = not external
                print(f"внешний источник: {'включён' if external else 'выключен'}")
            elif command == "docs":
                docs = sorted({row["doc_id"] for row in rows})
                print(f"{len(docs)} документов: {', '.join(docs[:40])}")
            else:
                print("неизвестная команда: :ext, :docs, :quit")
            continue
        terms = question_terms(raw)
        if not terms:
            print("в вопросе нет слов для поиска")
            continue
        found = analyse(rows, stems, terms)
        print(f"Термины: {', '.join(terms)}")
        if found["in_corpus"]:
            row = rows[found["best_index"]]
            print(f"В базе есть: {row['doc_id']} · {row['chunk_id']} · {page_label(row.get('page'))}")
            print(f"  «{snippet(row.get('text') or '', terms)}»")
            continue
        print(f"В базе нет: {', '.join(found['absent'])}")
        if external:
            status = WikiSource(external_config(base_url=base_url)).search(raw, k=2)
            print(f"РуВики: {status.status} · {status.confidence_label} · {status.latency_ms} мс")
            for passage in status.passages:
                print(f"  {passage.title}: {' '.join(passage.text.split())[:SNIPPET_CHARS]}…")
        else:
            print("внешний источник выключен, :ext включает")


def main(argv: list[str] | None = None) -> int:
    """Точка входа: ручная проверка вопроса по двум сценариям."""
    parser = argparse.ArgumentParser(prog="check_question", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("question", nargs="*", help="вопрос; без него откроется интерактивный режим")
    parser.add_argument("--out", default="out/dataset_a", help="папка собранного корпуса")
    parser.add_argument("--external", action="store_true", help="при отсутствии слов идти в РуВики")
    parser.add_argument("--base-url", default=None, help="адрес MediaWiki вместо значения из конфига")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    out_dir = Path(args.out) if Path(args.out).is_absolute() else REPO_ROOT / args.out
    question = " ".join(args.question).strip()
    # Аргумент передан, но пустой — это неверный ввод, а не приглашение к диалогу.
    if args.question and not question:
        print("Пустой вопрос. Пример: check.bat \"отпуск\"")
        return 2
    if question:
        return ask_once(question, out_dir, args.external, args.base_url)
    # Вопроса нет вовсе — режим подряд идущих вопросов: на демонстрации так удобнее.
    return _repl(out_dir, args.external, args.base_url)


if __name__ == "__main__":
    raise SystemExit(main())
