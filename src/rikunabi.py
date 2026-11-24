"""Combine converted project text and explicit employment history locally."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys

from .transfer import MaskConfigError, load_mask_config, mask_text


class HistoryError(ValueError):
    """Invalid employment history or project association."""


def read_project_names(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    header = "【案件／プロジェクト名】"
    chunks = re.split(r"(?m)^" + re.escape(header) + r"[ \t]*\r?$", text)
    if len(chunks) < 2 or chunks[0].strip():
        raise HistoryError("変換済みテキストの案件見出しを読み取れません。既存の変換出力を指定してください。")
    projects = []
    for chunk in chunks[1:]:
        match = re.fullmatch(r"\s*(.*?)\r?\n\s*期間：[\s\S]*", chunk)
        if not match or not match[1].strip():
            raise HistoryError("変換済みテキストの案件名・期間を読み取れません。")
        projects.append(" ".join(match[1].strip().splitlines()))
    return projects


def read_history(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (UnicodeError, ValueError) as exc:
        raise HistoryError("職歴JSONの形式を確認してください。") from exc
    if not isinstance(data, list) or not data:
        raise HistoryError("職歴JSONには1件以上の職歴の配列を指定してください。")
    used = set()
    for record in data:
        if not isinstance(record, dict) or set(record) - {"company", "start", "end", "note", "projects", "job_titles"}:
            raise HistoryError("職歴JSONの項目を確認してください。")
        for key in ("company", "start", "end"):
            if not isinstance(record.get(key), str) or not record[key].strip():
                raise HistoryError("会社名・開始年月・終了年月（または現在）は必須です。")
        date_pattern = r"[0-9]{4}年(?:[1-9]|1[0-2])月"
        if not re.fullmatch(date_pattern, record["start"]) or not (record["end"] == "現在" or re.fullmatch(date_pattern, record["end"])):
            raise HistoryError("在籍年月は YYYY年M月、終了年月は同形式または現在で指定してください。")
        def month(value):
            year, month = map(int, re.findall(r"\d+", value))
            return year * 12 + month
        if record["end"] != "現在" and month(record["start"]) > month(record["end"]):
            raise HistoryError("在籍終了年月が開始年月より前です。")
        if "note" in record and not isinstance(record["note"], str):
            raise HistoryError("注記は文字列で指定してください。")
        numbers = record.get("projects")
        if not isinstance(numbers, list) or not numbers or any(type(n) is not int or n < 1 for n in numbers):
            raise HistoryError("各職歴のprojectsに1から始まる案件番号の配列を指定してください。")
        for number in numbers:
            if number in used:
                raise HistoryError("案件番号が複数回指定されています。対応付けを確認してください。")
            used.add(number)
        titles = record.get("job_titles")
        if titles is not None and (not isinstance(titles, list) or not titles or any(not isinstance(t, str) or not t.strip() for t in titles)):
            raise HistoryError("job_titlesは空でない職種名の配列で指定してください。")
    return data


def build_history_text(records, projects, config=None, names=()):
    blocks = []
    used = set()
    detections = []
    def clean(value):
        return " ".join(mask_text(value, names, config, detections).splitlines()).strip()
    for record in records:
        numbers = record["projects"]
        if any(n > len(projects) for n in numbers):
            raise HistoryError("存在しない案件番号が指定されています。--list-projectsで確認してください。")
        used.update(numbers)
        titles = record.get("job_titles", [projects[n - 1] for n in numbers])
        period = f'{record["start"]}～{record["end"]}'
        if record.get("note"):
            period += f'（{record["note"]}）'
        blocks.append(f'・会社名：{clean(record["company"])}\n'
                      f'・経験職種：{"、".join(clean(t) for t in titles)}\n'
                      f'・在籍期間：{clean(period)}')
    missing = set(range(1, len(projects) + 1)) - used
    if missing:
        raise HistoryError("未対応の案件番号があります: " + ", ".join(map(str, sorted(missing))))
    return "\n\n".join(blocks) + "\n", detections


def character_count(text):
    # Browser maxlength counts UTF-16 code units, including line breaks.
    return len(text.encode("utf-16-le")) // 2


def main(argv=None):
    parser = argparse.ArgumentParser(description="変換済み案件テキストと職歴JSONからリクナビ向けテキストを生成")
    parser.add_argument("input", type=Path)
    parser.add_argument("--history", type=Path)
    parser.add_argument("--list-projects", action="store_true", help="対応付けに使う案件番号を表示（保存しない）")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--mask-name", action="append", default=[])
    args = parser.parse_args(argv)
    try:
        projects = read_project_names(args.input)
        config = load_mask_config(args.config)
        if args.list_projects:
            for number, name in enumerate(projects, 1):
                print(f"{number}: {mask_text(name, args.mask_name, config)}")
            return 0
        if args.history is None:
            raise HistoryError("--history に職歴JSONを指定してください。")
        records = read_history(args.history)
        text, detections = build_history_text(records, projects, config, args.mask_name)
        print("マスク対象の確認（端末表示のみ）:")
        for category, value in dict.fromkeys(detections):
            print(f"  {category}: {value!r} → [{category}]")
        if not detections:
            print("検出されたマスク対象はありません。出力全文を確認してください。")
        print("\n保存予定の全文:\n" + text)
        count = character_count(text)
        print(f"職歴: {len(records)}件 / 案件: {len(projects)}件 / 文字数: {count}/4000")
        if count > 4000:
            raise HistoryError("4000文字を超えています。job_titlesを明示指定するなど、設定を見直してください。切り捨てや保存は行いません。")
        print("経験職種の指定がない職歴は原文の案件・業務名を使用します。職種分類は推測しません。")
        try:
            answer = input("上記の内容で保存しますか？ yes と入力した場合のみ保存します [yes/NO]: ")
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer.strip().lower() != "yes":
            print("保存を中止しました。")
            return 0
        timestamp = datetime.now(timezone(timedelta(hours=9))).strftime("%Y%m%d_%H%M%S_%f")
        output = args.input.with_name(f"rikunabi_converted_{timestamp}.txt")
        with output.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        print(f"変換完了: {output.name}（入力テキストと同じフォルダ）")
        return 0
    except (HistoryError, MaskConfigError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1
    except (OSError, UnicodeError):
        print("エラー: 入出力ファイルの形式・存在・権限を確認してください。上書きはしません。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
