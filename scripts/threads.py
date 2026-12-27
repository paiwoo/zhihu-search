"""Collect one public discussion. Page size is independent of total comment count."""

import re
from urllib.parse import parse_qsl, urlsplit

from results import Problem, number


class Stopped(Problem):
    """Preserve successfully read pages, without exposing raw server errors."""


def _page_state():
    return {"items": [], "pages": 0, "end": False, "complete": False}


def _key(value):
    if isinstance(value, (int, str)) and re.fullmatch(r"[0-9]{1,32}", str(value)):
        return str(value)
    raise Stopped("invalid_comment_id", "评论缺少有效编号。")


def _cursor(link, first):
    """Only follow a cursor within the original public thread, including on resume."""
    from zhihu_scraper.comments import _next_comment_page
    if not isinstance(link, str) or not link or len(link) > 4096 or re.search(r"[\s\\#]", link):
        raise Stopped("invalid_cursor", "评论页地址无效。")
    try:
        _next_comment_page(link, first)
        parsed = urlsplit(link)
        params = parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=24)
        if (parsed.path != urlsplit(first).path or (parsed.scheme and parsed.scheme != "https")
                or (parsed.netloc and parsed.netloc != "www.zhihu.com") or not parsed.query
                or any(k.lower() in {"authorization", "cookie", "access_token", "token", "secret"}
                       for k, _ in params)):
            raise ValueError
        return parsed.path + "?" + parsed.query
    except ValueError:
        raise Stopped("invalid_cursor", "下页不属于原讨论或游标无效。") from None


def _comment_text(content):
    """Keep alt text in place when upstream would discard a source-less image."""
    if not isinstance(content, str):
        return "", True
    if "<img" not in content.lower():
        return content, False
    from bs4 import BeautifulSoup
    doc = BeautifulSoup(content, "html.parser")
    missing = False
    for image in doc.find_all("img"):
        if any(url and not url.casefold().startswith("data:") for url in
               (str(image.get(k) or "").strip() for k in ("src", "data-original", "data-actualsrc"))):
            continue
        label = "表情贴纸" if "sticker" in image.get("class", []) else "图片"
        alt = " ".join(str(image.get("alt") or "").split())
        image.replace_with(f"〔{label} {alt}〕" if alt else f"〔{label}〕")
        missing = True
    return (str(doc), True) if missing else (content, False)


def _comment(raw, root_id):
    from zhihu_scraper.comments import _normalize_comment
    from zhihu_scraper.render import _blocks_to_markdown
    content, missing = _comment_text(raw.get("content"))
    item = _normalize_comment({**raw, "content": content})
    value = {"id": _key(item.id), "author": item.author.name if item.author else None,
             "created_at": item.created_at.isoformat() if item.created_at else None,
             "likes": number(raw.get("like_count")),
             "markdown": _blocks_to_markdown(item.blocks, paths={})}
    if missing or raw.get("is_deleted") or raw.get("is_truncated") or raw.get("is_preview"):
        value["content_unavailable"] = True
    if root_id is None:
        count = number(raw.get("child_comment_count"))
        if count == 0 and raw.get("child_comments"):
            count = None
        value["reported_replies"] = count
        value["replies"] = _page_state()
        if count == 0:
            value["replies"].update(end=True, complete=True)
    else:
        value["root_id"] = root_id
        parent = raw.get("reply_to_comment_id")
        if isinstance(parent, (str, int)) and re.fullmatch(r"[1-9][0-9]{0,31}", str(parent)):
            value["reply_to_id"] = str(parent)
    return value


def _collect(state, first, root_id, read, budget):
    from zhihu_scraper.comments import _page
    if state["end"]:
        return
    seen = {x["id"] for x in state["items"]}
    visited = set()
    while True:
        if budget[0] == 0:
            raise Stopped("page_budget", "已达到指定的本次页数，保留未完成的讨论。")
        cursor = _cursor(state.get("next", first), first)
        if cursor in visited:
            raise Stopped("cursor_loop", "分页地址重复，已停止。")
        visited.add(cursor)
        page = read(cursor, root_id, state["pages"])
        if budget[0] is not None:
            budget[0] -= 1
        # Even a damaged continuation can accompany usable data on the current page.
        if not isinstance(page, dict) or not isinstance(page.get("data"), list) or "error" in page:
            raise Stopped("invalid_page", "未取得有效评论列表。")
        data = page["data"]
        batch = []
        for raw in data:
            if not isinstance(raw, dict):
                raise Stopped("invalid_comment", "评论格式异常。")
            cid = _key(raw.get("id"))
            if cid not in seen:
                batch.append(_comment(raw, root_id))
                seen.add(cid)
        state["items"].extend(batch)
        state["pages"] += 1
        _, end, following = _page(page)
        total = number(page["paging"].get("totals"))
        if total is not None:
            state["reported_total"] = max(total, state.get("reported_total", 0))
        if end:
            state.pop("next", None)
            state.pop("stagnant", None)
            state.update(end=True, complete=True)
            return
        state["next"] = _cursor(following, first)
        state["stagnant"] = 0 if batch else state.get("stagnant", 0) + 1
        if state["stagnant"] >= 2:
            raise Stopped("no_progress", "连续两页没有新增评论。")


def _check_state(state, root_id=None):
    if (not isinstance(state, dict) or not isinstance(state.get("items"), list)
            or type(state.get("end")) is not bool or number(state.get("pages")) is None
            or number(state.get("stagnant", 0)) is None
            or (not state["end"] and state["pages"] and not state.get("next"))):
        raise ValueError
    seen = set()
    for item in state["items"]:
        if not isinstance(item, dict) or not isinstance(item.get("markdown"), str):
            raise ValueError
        key = _key(item.get("id"))
        if key in seen or key != item["id"]:
            raise ValueError
        seen.add(key)
        if root_id is None:
            _check_state(item.get("replies"), key)
        elif item.get("root_id") != root_id:
            raise ValueError


def audit_content(state):
    """Also check older saved snapshots. A page end alone cannot prove readable content."""
    seen, missing, conflicts = set(), [], set()

    def check(row, bucket):
        cid = row["id"]
        if cid in seen:
            conflicts.add(cid)
            bucket["complete"] = False
        seen.add(cid)
        if row.get("content_unavailable") or not re.sub(r"[\s\u200b-\u200f\u2060\ufeff]", "", row["markdown"]):
            row["content_unavailable"] = True
            missing.append(cid)
            bucket["complete"] = False

    for root in state["items"]:
        check(root, state)
        replies = root["replies"]
        for reply in replies["items"]:
            check(reply, replies)
    state.update(unavailable_count=len(missing), unavailable_ids=missing,
                 unique_count=len(seen), conflicting_ids=sorted(conflicts))
    if conflicts or missing:
        state["complete"] = False


def collect(spec, read, previous=None):
    """Read roots and then each reply thread. No automatic retry on denial or stalls."""
    group = {"article": "articles", "answer": "answers", "zvideo": "zvideos"}[spec["type"]]
    prefix = "/api/v4/comment_v5/"
    first = f"{prefix}{group}/{spec['id']}/root_comment?limit=20&offset="
    state = _page_state() if previous is None else previous
    try:
        _check_state(state)
    except (ValueError, Stopped):
        raise Problem("invalid_resume", "无法验证上次评论数据。") from None
    budget = [spec.get("max_pages")]
    state.pop("stop", None)
    state.pop("reported_total_exceeds_read", None)
    active = None
    try:
        _collect(state, first, None, read, budget)
        for item in state["items"]:
            active = item["id"]
            link = f"{prefix}comment/{active}/child_comment?limit=20&offset="
            _collect(item["replies"], link, active, read, budget)
    except Problem as problem:
        state["stop"] = {"code": problem.args[0], "message": problem.args[1], "root_id": active}
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        state["stop"] = {"code": "invalid_page", "message": "评论格式或分页信息异常。", "root_id": active}
    except KeyboardInterrupt:
        state["stop"] = {"code": "interrupted", "message": "读取已中断。", "root_id": active}

    pending, mismatch = [], []
    replies = reply_pages = 0
    for item in state["items"]:
        sub = item["replies"]
        expected = item.get("reported_replies")
        actual = len(sub["items"])
        replies += actual
        reply_pages += sub["pages"]
        sub["complete"] = sub["end"] and expected in (None, actual) and sub.get("reported_total", actual) == actual
        if sub["end"] and not sub["complete"]:
            mismatch.append(item["id"])
        elif not sub["end"]:
            pending.append(item["id"])
    # Zhihu versions differ in whether the headline total includes child replies.
    more_reported = state.get("reported_total", 0) > len(state["items"]) + replies
    state.update(root_count=len(state["items"]), reply_count=replies, reply_pages=reply_pages,
                 roots_complete=state["end"], incomplete_threads=pending, count_mismatches=mismatch,
                 complete=state["end"] and not pending and not mismatch and not more_reported and "stop" not in state)
    if more_reported:
        state["reported_total_exceeds_read"] = True
    audit_content(state)
    return state
