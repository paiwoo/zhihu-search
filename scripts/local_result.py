"""Local input and bounded views of a saved, user-selected result. No network."""

from pathlib import Path
import json
import os

from results import Problem
from threads import audit_content


SCHEMA = "zhihu-content/1"


def read_input(stream):
    size = 128 * 1024 * 1024
    raw = stream.read(size + 1)
    if len(raw) > size:
        raise Problem("input_too_large", "输入超过 128 MiB，请分批读取。")
    try:
        text = raw.decode("utf-8-sig").strip()
        if text.startswith("# "):
            return {"archive": text}
        if text.startswith("<"):
            return {"html": text}
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (ValueError, RecursionError):
        raise Problem("invalid_input", "请输入 UTF-8 编码的归档 Markdown、正文 HTML 或 JSON 对象。") from None


def read_file(name, result_only=False):
    try:
        path = Path(name)
        suffixes = {".json"} if result_only else {".json", ".md", ".html", ".htm"}
        if path.suffix.casefold() not in suffixes or (os.name == "nt" and (
                path.drive.startswith("\\") or ":" in path.name or path.is_reserved())):
            raise ValueError
        if not path.is_file() or path.is_symlink() or path.resolve().drive.startswith("\\"):
            raise ValueError
        with path.open("rb") as stream:
            return read_input(stream)
    except (OSError, ValueError, RuntimeError):
        raise Problem("invalid_input", "请选择可读的本地知乎归档或结果文件。") from None


def summary(out):
    fields = ("schema", "status", "mode", "url", "id", "type", "backend_version", "warning", "code", "resumed",
              "started_at", "processed_at", "transport", "body_status", "source_column", "column_reference", "question")
    result = {key: out[key] for key in fields if key in out}
    if "body" in out:
        result["title"] = out["body"]["title"]
        result["body_chars"] = len(out["body"]["markdown"])
        if "source" in out["body"]:
            result["body_source"] = out["body"]["source"]
    elif "question" in out:
        result["title"] = out["question"]["title"]
    if "archive" in out:
        archived = out["archive"]
        result["archive"] = {"body_chars": len(archived.get("markdown", "")),
                             "comments_chars": len(archived.get("comments_markdown") or ""),
                             "comments_complete": archived.get("comments_complete")}
    if "comments" in out:
        result["comments"] = {k: v for k, v in out["comments"].items() if k not in {"items", "next"}}
    if "answers" in out:
        result["answers"] = {k: v for k, v in out["answers"].items() if k != "items"}
        result["answers"]["count"] = len(out["answers"]["items"])
    return result


def _rows(roots):
    for root in roots:
        yield {k: v for k, v in root.items() if k != "replies"} | {"level": 1}
        for reply in root["replies"]["items"]:
            yield reply | {"level": 2}


def _section(out, part):
    if part == "body":
        return out.get("body", out.get("archive", {})).get("markdown")
    if part == "comments":
        if "comments" in out:
            return list(_rows(out["comments"]["items"]))
        return out.get("archive", {}).get("comments_markdown")
    return out.get("answers", {}).get("items")


def view(args):
    data = read_file(args.file, result_only=True)
    if data.get("schema") != SCHEMA or data.get("status") not in ("ok", "partial"):
        raise Problem("invalid_result", "请选择由 read 或 comments 保存的完整 JSON 文件。")
    try:
        if "comments" in data:
            audit_content(data["comments"])
            if not data["comments"].get("complete"):
                data["status"] = "partial"
        receipt = summary(data)
        if args.part == "summary":
            return receipt
        values = _section(data, args.part)
        if (args.part == "body" and values is None
                and data.get("body_status") in ("not_requested", "unavailable")):
            # Keep the reason and the discussion receipt. Never invent an empty article.
            return {**receipt, "part": "body", "status": "partial"}
        if not isinstance(values, (str, list)):
            raise Problem("missing_section", "这份结果没有所选内容，请核对读取范围。")
        text = isinstance(values, str)
        limit = args.limit if args.limit is not None else (4000 if text else 20)
        if limit < 1 or args.offset < 0:
            raise Problem("invalid_arguments", "offset 需非负，limit 需为正。")
        end = args.offset + limit
        result = {k: receipt[k] for k in ("url", "status", "warning", "mode", "title", "code", "body_status",
                                          "body_source", "source_column", "column_reference")
                  if k in receipt}
        result.update(part=args.part, unit="characters" if text else "items", offset=args.offset,
                      total=len(values), next_offset=end if end < len(values) else None)
        result["markdown" if text else "items"] = values[args.offset:end]
        if args.part == "comments":
            result["comments_complete"] = data.get("comments", {}).get("complete")
            if "comments" in data:
                result["unavailable_count"] = data["comments"]["unavailable_count"]
        return result
    except (TypeError, KeyError, AttributeError, OverflowError):
        raise Problem("invalid_result", "这份 JSON 缺少必要的内容或状态。") from None
