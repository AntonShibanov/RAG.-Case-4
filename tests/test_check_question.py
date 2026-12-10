# tests/test_check_question.py
"""Ручной инструмент check_question: вердикт «есть в базе» и переход в РуВики."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ragkb.external.base import ExternalPassage, ExternalStatus

import check_question as tool


def _corpus(tmp_path: Path) -> Path:
    """Собирает минимальный корпус фрагментов в формате контракта."""
    out = tmp_path / "out" / "demo"
    (out / "index").mkdir(parents=True)
    rows = [
        {"chunk_id": "D1::c0000", "doc_id": "D1", "title": "Пароли", "topic": "", "section": "",
         "page": 3, "order": 0, "n_chars": 40, "breadcrumb": "",
         "text": "Требования к паролям: длина не менее восьми символов."},
        {"chunk_id": "D2::c0000", "doc_id": "D2", "title": "Отпуск", "topic": "", "section": "",
         "page": None, "order": 0, "n_chars": 40, "breadcrumb": "",
         "text": "Отпуск предоставляется ежегодно по графику отпусков."},
    ]
    with (out / "index" / "chunks.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return out


def test_terms_drop_question_scaffold() -> None:
    """«установлены» и «требования» — оболочка вопроса, а не предмет поиска."""
    assert tool.question_terms("Какие требования к паролям установлены?") == ["парол"]


def test_corpus_word_gives_local_verdict(tmp_path: Path) -> None:
    """Слово найдено в базе: вердикт положительный, лучший фрагмент — с этим словом (сценарий 1)."""
    rows, stems = tool.load_chunks(_corpus(tmp_path))
    found = tool.analyse(rows, stems, tool.question_terms("Требования к паролям?"))
    assert found["in_corpus"] is True
    assert rows[found["best_index"]]["doc_id"] == "D1"


def test_missing_word_gives_negative_verdict(tmp_path: Path) -> None:
    """Слова нет в корпусе: вердикт отрицательный, слово попадает в absent (сценарий 2)."""
    rows, stems = tool.load_chunks(_corpus(tmp_path))
    found = tool.analyse(rows, stems, tool.question_terms("Что такое фотосинтез?"))
    assert found["in_corpus"] is False
    assert found["absent"] == ["фотосинтез"]


def test_partial_coverage_is_not_enough(tmp_path: Path) -> None:
    """Совпало меньше половины слов: «в базе есть» говорить нельзя, иначе вердикт обманет."""
    rows, stems = tool.load_chunks(_corpus(tmp_path))
    found = tool.analyse(rows, stems, ["парол", "отпуск", "фотосинтез", "бюро"])
    assert found["in_corpus"] is False


def test_related_compares_stems_exactly() -> None:
    """Основы сравниваются точно: префикс путал «университет» с «универсальный»."""
    assert tool.related("парол", "парол") is True
    assert tool.related("университет", "универсальн") is False
    assert tool.related("командировк", "командир") is False


def test_empty_question_is_bad_input(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """Переданный, но пустой аргумент — неверный ввод (код 2), а не приглашение к диалогу."""
    code = tool.main(["   ", "--out", str(_corpus(tmp_path))])
    assert code == 2
    assert "Пустой вопрос" in capsys.readouterr().out


def test_external_failure_does_not_raise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Сбой внешнего источника — статус unavailable и код 1, без исключения наружу."""
    class _Broken:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def search(self, query: str, k: int = 2) -> ExternalStatus:
            return ExternalStatus(status="unavailable", provider="wiki", detail="boom", attempts=2)

    monkeypatch.setattr(tool, "WikiSource", _Broken)
    code = tool.ask_once("Что такое фотосинтез?", _corpus(tmp_path), external=True, base_url=None)
    assert code == 1


def test_external_success_returns_article(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """Внешний источник ответил: печатается статья с адресом, код 0 (сценарий 2)."""
    class _Found:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def search(self, query: str, k: int = 2) -> ExternalStatus:
            return ExternalStatus(status="ok", provider="wiki", detail="1 passages", latency_ms=900,
                                  confidence=1.0, confidence_label="strong", query_used=query,
                                  passages=[ExternalPassage(source="wiki", title="Фотосинтез",
                                                            text="Фотосинтез — процесс.", url="https://ru.wikipedia.org/wiki/X",
                                                            lang="ru", score=1.0)])

    monkeypatch.setattr(tool, "WikiSource", _Found)
    code = tool.ask_once("Что такое фотосинтез?", _corpus(tmp_path), external=True, base_url=None)
    out = capsys.readouterr().out
    assert code == 0
    assert "Фотосинтез" in out and "ru.wikipedia.org" in out
