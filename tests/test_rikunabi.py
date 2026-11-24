import json
from pathlib import Path

import pytest

from src.rikunabi import HistoryError, build_history_text, character_count, main, read_history, read_project_names


def write_input(path, names):
    path.write_text("\n\n".join(f"【案件／プロジェクト名】\n{name}\n\n期間：2024年1月～2024年2月\n\n【概要】\n原文\n\n---" for name in names), encoding="utf-8")


def write_history(path, projects=None, **overrides):
    record = {"company": "株式会社サンプル", "start": "2024年1月", "end": "現在", "projects": [1] if projects is None else projects}
    record.update(overrides)
    path.write_text(json.dumps([record], ensure_ascii=False), encoding="utf-8")
    return record


def test_company_summary_uses_explicit_period_titles_and_note(tmp_path):
    path = tmp_path / "history.json"
    write_history(path, [1, 2], start="2023年9月", note="2026年9月から休職中", job_titles=["開発・探索テスト", "総務人事"])
    records = read_history(path)
    text, _ = build_history_text(records, ["案件1", "案件2"])
    assert text == "・会社名：株式会社サンプル\n・経験職種：開発・探索テスト、総務人事\n・在籍期間：2023年9月～現在（2026年9月から休職中）\n"
    assert "案件1" not in text and "案件2" not in text


def test_default_titles_preserve_order_duplicates_and_non_it(tmp_path):
    path = tmp_path / "history.json"
    write_history(path, [2, 1, 3])
    text, _ = build_history_text(read_history(path), ["経理事務", "農業", "農業"])
    assert "・経験職種：農業、経理事務、農業" in text


@pytest.mark.parametrize("overrides", [
    {"projects": [0]}, {"projects": [True]}, {"projects": [1, 1]},
    {"projects": []}, {"start": "2024年13月"}, {"end": "2023年12月"},
    {"job_titles": []}, {"company": ""}, {"unknown": "x"},
])
def test_invalid_history(overrides, tmp_path):
    path = tmp_path / "history.json"
    write_history(path, **overrides)
    with pytest.raises(HistoryError):
        read_history(path)


@pytest.mark.parametrize("numbers", [[1], [1, 3]])
def test_missing_or_invalid_project_never_silently_drops_data(numbers, tmp_path):
    path = tmp_path / "history.json"
    write_history(path, numbers)
    with pytest.raises(HistoryError):
        build_history_text(read_history(path), ["案件1", "案件2"])


def test_read_converted_file_and_reject_invalid(tmp_path):
    path = tmp_path / "input.txt"
    write_input(path, ["案件1", "案件2"])
    assert read_project_names(path) == ["案件1", "案件2"]
    path.write_text("壊れたテキスト", encoding="utf-8")
    with pytest.raises(HistoryError):
        read_project_names(path)


@pytest.mark.parametrize("answer", ["no", "", "yes"])
def test_cli_approval_and_input_unchanged(tmp_path, monkeypatch, answer):
    source = tmp_path / "input.txt"
    history = tmp_path / "history.json"
    write_input(source, ["案件1"])
    write_history(history)
    before = source.read_bytes(), history.read_bytes()
    def approve(_):
        assert not list(tmp_path.glob("rikunabi_converted_*.txt"))
        return answer
    monkeypatch.setattr("builtins.input", approve)
    assert main([str(source), "--history", str(history)]) == 0
    assert len(list(tmp_path.glob("rikunabi_converted_*.txt"))) == int(answer == "yes")
    assert (source.read_bytes(), history.read_bytes()) == before


def test_limit_prevents_save_without_truncation(tmp_path, monkeypatch):
    source, history = tmp_path / "input.txt", tmp_path / "history.json"
    write_input(source, ["案件1"])
    write_history(history, job_titles=["あ" * 4001])
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Over-limit text must not be saved"))
    assert main([str(source), "--history", str(history)]) == 1
    assert not list(tmp_path.glob("rikunabi_converted_*.txt"))
    assert character_count("あ😀\n") == 4


def test_mask_before_collapsing_newlines(tmp_path):
    history = tmp_path / "history.json"
    write_history(history, job_titles=["業務\n住所：架空県1-2-3"], company="株式会社サンプル")
    text, detections = build_history_text(read_history(history), ["案件1"])
    assert "架空県" not in text and "[住所]" in text
    assert detections


def test_list_only_no_output(tmp_path, monkeypatch):
    source = tmp_path / "input.txt"
    write_input(source, ["案件1"])
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Listing must not prompt"))
    assert main([str(source), "--list-projects"]) == 0
    assert not list(tmp_path.glob("rikunabi_converted_*.txt"))
