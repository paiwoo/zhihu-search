"""Bridge the local zhihu-scraper environment and the skill's JSON interface."""

from contextlib import nullcontext
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    # The isolated interpreter ignores cwd, PYTHONPATH and user site-packages.
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from columns import archived_column, column_url, known_column
from documents import answer_page, archive_html, archive_markdown, read_body
from local_result import SCHEMA, read_file, read_input, summary
from public_reader import PublicReader
from results import Problem, identify
from threads import collect


def request_spec(args):
    ref = identify(args.url)
    if not ref:
        short = re.fullmatch(r"https://(?:www\.|m\.)?zhihu\.com/(answer|zvideo)/([0-9]+)/?(?:[?#][^\s]*)?", args.url)
        if not short:
            raise Problem("invalid_url", "请给出知乎的 HTTPS 文章、回答或问题原链。")
        ref = short[1], short[2], None
    kind, ident, qid = ref
    if len(ident) > 32 or (qid and len(qid) > 32):
        raise Problem("invalid_url", "无效的知乎编号。")
    body = args.command == "read"
    discussion = not body or args.comments
    if discussion and kind == "question":
        raise Problem("answer_required", "请用 read 选定具体回答，再以该回答链接读取评论。")
    if body and kind == "zvideo":
        raise Problem("invalid_url", "独立视频只支持用 comments 读取评论。")
    if body and kind != "question" and (args.limit is not None or args.offset is not None):
        raise Problem("invalid_arguments", "limit 与 offset 只用于问题的回答列表。")
    if args.max_pages is not None and (not discussion or args.max_pages <= 0):
        raise Problem("invalid_arguments", "max-pages 仅用于评论，需为正整数。")
    if args.input and (args.stdin or (args.online and not args.resume)):
        raise Problem("invalid_arguments", "--input 用来离线读取，在线仅用于 --resume 续读。")
    if args.resume and not (discussion and args.online):
        raise Problem("invalid_arguments", "恢复评论进度时请配合 --online 及原来的命令。")
    if args.use_settings and not args.online:
        raise Problem("invalid_arguments", "--use-settings 只能配合 --online 使用。")
    base = "https://www.zhihu.com"
    if kind == "article":
        url = f"https://zhuanlan.zhihu.com/p/{ident}"
    elif kind == "answer" and qid:
        url = f"{base}/question/{qid}/answer/{ident}"
    else:
        url = f"{base}/{kind}/{ident}"
    spec = {"type": kind, "id": ident, "url": url, "question_id": qid,
            "read_body": body, "comments": discussion,
            "input": args.input, "mode": "online" if args.online else "imported" if args.stdin or args.input else "plan",
            "max_pages": args.max_pages, "resume": args.resume, "output": args.output,
            "use_settings": args.use_settings}
    if body and (args.column is not None or args.column_from is not None or args.column_pages is not None):
        if (kind != "article" or args.input and not args.resume or args.stdin
                or not (args.column or args.column_from)):
            raise Problem("invalid_arguments", "专栏查找仅用于指定文章的在线读取，需要给出所属专栏或来源归档。")
        limit = args.column_pages if args.column_pages is not None else 5
        if not 1 <= limit <= 50:
            raise Problem("invalid_arguments", "专栏查找页数须为 1 到 50。")
        spec["column_pages"] = limit
        if args.column:
            spec["column"] = column_url(args.column)
        else:
            spec["column_from"] = args.column_from
    if kind == "question":
        limit = 5 if args.limit is None else args.limit
        offset = 0 if args.offset is None else args.offset
        if not (1 <= limit <= 20 and 0 <= offset < 2**63):
            raise Problem("invalid_arguments", "问题回答每页 1 到 20 条，offset 需为非负整数。")
        spec.update(limit=limit, offset=offset)
    return spec


def _output_path(requested):
    if not requested:
        return None
    path = Path(requested)
    if os.name == "nt" and (path.drive.startswith("\\") or ":" in path.name or path.is_reserved()):
        raise Problem("invalid_output", "请选择项目中的本地 JSON 文件。")
    try:
        parent = path.parent.resolve(strict=True)
        if (not parent.is_dir() or path.suffix.lower() != ".json" or path.exists() or path.is_symlink()
                or (os.name == "nt" and parent.drive.startswith("\\"))):
            raise ValueError
        return parent / path.name
    except (OSError, ValueError, RuntimeError):
        raise Problem("invalid_output", "请使用已存在的项目目录和全新的 .json 文件名，不覆盖旧文件。") from None


def _load_backend():
    try:
        from importlib.metadata import version
        from zhihu_scraper.comments import _next_comment_page, _normalize_comment, _page
        from zhihu_scraper.http import ZhihuHttpClient, InvalidResponseError, UnsafeZhihuUrlError
        from zhihu_scraper.render import _blocks_to_markdown
        from zhihu_scraper.source import ZhihuSource, extract_entity_payload, _is_article_parameter_error
        from zhihu_scraper.normalize import normalize_answer, normalize_article, normalize_question
        return version("zhihu-scraper")
    except (ImportError, SyntaxError, AttributeError):
        raise Problem("reader_unavailable", "未找到兼容的 zhihu-scraper 环境，已验证版本为 4.1.0。") from None


def _import_pages(data, spec):
    if data.get("url") != spec["url"]:
        raise Problem("identity_mismatch", "评论分页输入必须注明与请求一致的规范原链。")

    def read(cursor, root, index):
        pages = data.get("root_pages")
        if root is not None:
            replies = data.get("reply_pages")
            pages = replies.get(root) if isinstance(replies, dict) else None
        if not isinstance(pages, list) or index >= len(pages):
            raise Problem("missing_page", "缺少对应的下一页评论。")
        return pages[index]
    return read


def _after_comments(spec, client, out):
    """Keep a usable discussion even when its separate body request is refused."""
    stop = out["comments"].get("stop")
    if stop:
        out.update(status="partial", body_status="not_requested",
                   warning="评论读取已停止，尚未请求正文。")
        return
    try:
        out["body"] = read_body(spec, client, {})
    except Problem as exc:
        out.update(status="partial", code=exc.args[0], body_status="unavailable",
                   warning="已保留评论，正文未取得。" + exc.args[1])
    except (ValueError, TypeError, KeyError, AttributeError, RuntimeError, OverflowError, RecursionError):
        out.update(status="partial", code="invalid_content", body_status="unavailable",
                   warning="已保留评论，正文结构无法核实。")
    except KeyboardInterrupt:
        out.update(status="partial", code="interrupted", body_status="unavailable",
                   warning="已保留评论，正文读取已中断。")


def _result(spec, stream, client):
    if spec.get("input"):
        data = read_file(spec["input"], result_only=spec["resume"])
    else:
        data = read_input(stream) if spec["mode"] == "imported" or spec["resume"] else {}
    out = {"schema": SCHEMA, "status": "ok", "mode": spec["mode"], "url": spec["url"],
           "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "type": spec["type"], "id": spec["id"]}
    archive = None
    if spec["mode"] == "imported" and isinstance(data.get("archive"), str):
        archive = archive_markdown(spec, data["archive"])
    elif spec["mode"] == "imported" and "html" in data:
        out["backend_version"] = _load_backend()
        archive = archive_html(spec, data["html"])
    if archive:
        out["archive"] = archive
        if spec["comments"]:
            out.update(status="partial", warning="旧归档的评论完整性未知，不可当作全量样本。")
        return out
    out["backend_version"] = _load_backend()
    if spec.get("column_from"):
        spec = {**spec, "column": archived_column(spec["column_from"], spec["id"])}
        out["column_reference"] = "selected_file"
    elif spec.get("column"):
        out["column_reference"] = "explicit"
    elif client and spec["read_body"] and spec["type"] == "article" and spec["use_settings"]:
        if spec["resume"]:
            column = column_url(data["source_column"]) if data.get("source_column") else None
        else:
            column = known_column(spec["id"])
        if column:
            spec = {**spec, "column": column, "column_pages": 5}
            out["column_reference"] = "checkpoint" if spec["resume"] else "project_result"
    if spec.get("column"):
        out["source_column"] = spec["column"]
    previous = None
    # Configured readers can have access to a discussion but not to its article.
    comments_first = bool(spec.get("use_settings") and spec["read_body"] and spec["comments"])
    if spec["resume"]:
        body_state = data.get("body_status")
        missing_body = body_state in ("not_requested", "unavailable")
        if (data.get("schema") != SCHEMA or data.get("url") != spec["url"]
                or data.get("source_column") != spec.get("column")
                or data.get("status") != "partial" or data.get("mode") != "online"
                or not isinstance(data.get("comments"), dict)
                or spec["read_body"] != ("body" in data or missing_body)
                or (missing_body and ("body" in data or not comments_first))):
            raise Problem("invalid_resume", "只接受此前同一目标、同一命令的未完成在线结果。")
        original_auth = data.get("transport", {})
        if not isinstance(original_auth, dict) or original_auth.get("auth", "anonymous") != client.auth:
            raise Problem("resume_auth_mismatch", "续读必须沿用原来的访问方式，不能切换身份补读。")
        if body_state == "unavailable":
            raise Problem("resume_blocked", "正文未取得。续读只恢复中断的评论分页，已有评论可用 view 查看。")
        previous = data["comments"]
        stop = previous.get("stop") or {}
        if not isinstance(stop, dict) or stop.get("code") not in {"page_budget", "network_error", "interrupted"}:
            raise Problem("resume_blocked", "仅能续读主动暂停、网络中断或手动中断的任务。")
        if spec["read_body"] and not missing_body:
            if (not isinstance(data["body"], dict) or data["body"].get("id") != spec["id"]
                    or data["body"].get("type") != spec["type"] or not data["body"].get("markdown")):
                raise Problem("invalid_resume", "续读文件中的正文与目标不符。")
            out["body"] = data["body"]
        out["resumed"] = True
        out["started_at"] = data.get("started_at", out["started_at"])
    elif client and spec["type"] == "question" and spec["use_settings"]:
        # The answer list supplies its own question reference and complete answer fields.
        page = answer_page(spec, client, data, None)
        out["answers"] = page
        if page["items"]:
            out["question"] = {"id": spec["id"], "url": spec["url"], "evidence": "answer_context",
                               "title": page["items"][0]["title"]}
        if not page["page_ok"]:
            out.update(status="partial", warning="本页回答正文或续页位置不完整。")
    elif spec["read_body"] and not comments_first:
        out["body"] = read_body(spec, client, data)
        if spec["type"] == "question":
            try:
                page = answer_page(spec, client, data, out["body"])
                if page is not None:
                    out["answers"] = page
                    if not page["page_ok"]:
                        out.update(status="partial", warning="本页回答正文或续页位置不完整。")
                else:
                    out.update(status="partial", warning="只有问题详情，未提供回答页。")
            except Problem as problem:
                out.update(status="partial", warning=problem.args[1], code=problem.args[0])
    if spec["comments"]:
        if not client and "body" in out and not data.get("root_pages"):
            out.update(status="partial", warning="已读取正文，输入未包含评论分页数据。")
            return out
        fetch_page = client.comment_page if client else _import_pages(data, spec)
        state = collect(spec, fetch_page, previous)
        if state["pages"] == 0 and "stop" in state and "body" not in out:
            raise Problem(state["stop"]["code"], state["stop"]["message"])
        out["comments"] = state
        if comments_first and "body" not in out:
            _after_comments(spec, client, out)
        reported = out.get("body", {}).get("reported_comments")
        if reported is not None and reported > state["root_count"] + state["reply_count"]:
            state["reported_total_exceeds_read"] = True
            state["complete"] = False
        if not state["complete"]:
            out["status"] = "partial"
    return out


def _save(path, out):
    try:
        with path.open("x", encoding="utf-8", errors="backslashreplace") as file:
            json.dump(out, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.write("\n")
    except (OSError, ValueError):
        out["save_error"] = "未能写出完整文件，以此处返回的数据为准。"
        return out
    return {**summary(out), "output": str(path)}


def execute(spec, stream):
    path = _output_path(spec.get("output"))
    client = PublicReader(use_settings=spec.get("use_settings", False)) if spec["mode"] == "online" else None
    try:
        with client if client is not None else nullcontext():
            out = _result(spec, stream, client)
        if client:
            out["transport"] = client.receipt()
        out["processed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    except Problem as exc:
        if client:
            exc.transport = client.receipt()
        raise
    except (ValueError, TypeError, KeyError, AttributeError, RuntimeError, OverflowError, RecursionError):
        raise Problem("invalid_content", "内容结构无效、缺少正文或与当前解析器不兼容。",
                      transport=client.receipt() if client else None) from None
    return _save(path, out) if path else out


if __name__ == "__main__":
    try:
        payload = execute(json.loads(sys.argv[1]), sys.stdin.buffer)
    except Problem as exc:
        payload = exc.as_json()
    except (IndexError, KeyError, TypeError, ValueError):
        payload = {"status": "error", "code": "invalid_request", "message": "请使用 zhihu.py 调用。"}
    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode("utf-8", "backslashreplace"))
