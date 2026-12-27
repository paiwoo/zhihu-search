"""Convert article, answer and question entities to unabridged, source-bound Markdown."""

import re
from urllib.parse import parse_qs, urlsplit

from results import Problem, identify, number


def _time(value):
    return value.isoformat() if value else None


def _check_target(row, kind, expected_id):
    if not isinstance(row, dict) or str(row.get("id")) != expected_id or not re.fullmatch(r"[0-9]+", expected_id):
        raise Problem("identity_mismatch", "返回的内容与指定链接不一致。")
    if row.get("type") and row["type"] != kind:
        raise Problem("identity_mismatch", "返回的内容类型不一致。")
    if (any(row.get(k) for k in ("is_truncated", "isTruncated", "is_preview", "isPreview", "is_paid",
                                 "isPaid", "is_paywall", "isPaywall", "is_deleted", "isDeleted"))
            or row.get("is_full") is False or row.get("isFull") is False):
        raise Problem("restricted_body", "内容为预览、截断或受限状态，无法确认正文。")


def _column_links(item):
    return sorted({"https://www.zhihu.com/column/" + col.token for col in item.columns
                   if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", col.token)})


def _check_rendered_body(markdown):
    # Some responses contain only invisible characters or a sign-in prompt in the content field.
    visible = re.sub(r"[\u200b-\u200f\u2060\ufeff]", "", markdown).strip()
    if not visible:
        raise Problem("body_unavailable", "没有取得正文，摘要不能替代原文。")
    last = re.sub(r"\s+", "", visible.splitlines()[-1])
    # Match only a standalone prompt or button, not an article discussing login or membership.
    last = re.sub(r"^\[(.{1,60})\]\([^\n]*\)$", r"\1", last).strip("*。！!，,：:")
    if re.fullmatch(r"(?:请先|请|立即)?(?:登录(?:知乎)?|开通(?:盐选)?会员|购买)(?:后|即可|后即可)?"
                    r"(?:查看|阅读|解锁|继续阅读|继续查看)(?:全部内容|全文|完整内容|完整回答|剩余内容|完整文章)", last):
        raise Problem("restricted_body", "返回内容包含独立的登录或付费阅读提示，无法确认正文。")


def document(row, kind, expected_id, question_id=None):
    from zhihu_scraper import normalize
    from zhihu_scraper.render import _blocks_to_markdown
    _check_target(row, kind, expected_id)
    item = {"article": normalize.normalize_article, "answer": normalize.normalize_answer,
            "question": normalize.normalize_question}[kind](row)
    if kind == "answer" and ((question_id and item.question.id != question_id)
                             or not re.fullmatch(r"[0-9]+", item.question.id)):
        raise Problem("identity_mismatch", "回答与目标问题不符。")
    question = kind == "question"
    md = _blocks_to_markdown(item.detail if question else item.blocks, paths={}).strip()
    if not question:
        _check_rendered_body(md)
    result = {"type": kind, "id": item.id, "url": item.source_url, "title": item.title,
              "author": item.author.name if row.get("author") and item.author else None,
              "published_at": _time(item.created_at if question else item.published_at),
              "updated_at": _time(item.updated_at), "markdown": md,
              "evidence": "question_detail" if question else "body"}
    if question:
        result["reported_answers"] = number(row.get("answer_count", row.get("answerCount")))
    else:
        result["votes"] = number(row.get("voteup_count", row.get("voteupCount")))
        result["reported_comments"] = number(row.get("comment_count", row.get("commentCount")))
    if kind == "answer":
        result["question_url"] = item.question.url
    if kind == "article" and item.columns:
        result["columns"] = _column_links(item)
    return result


def read_body(spec, client, data):
    from zhihu_scraper.source import ZhihuSource, extract_entity_payload
    kind, ident = spec["type"], spec["id"]
    if client and spec.get("column"):
        return _from_column(spec, client)
    if client:
        source = ZhihuSource(client)
        fetch = {"article": source.fetch_article_payload, "answer": source.fetch_answer_payload,
                 "question": source.fetch_question_payload}[kind]
        row = fetch(ident)
        if kind == "article" and isinstance(row, dict) and not row.get("content"):
            # Only normal, matched article metadata can establish the column. Never retry a denial.
            _check_target(row, kind, ident)
            if row.get("title") and (row.get("column") or row.get("columns") or row.get("contributions")):
                from zhihu_scraper.normalize import normalize_article
                links = _column_links(normalize_article(row))
                if len(links) == 1:
                    return _from_column({**spec, "column": links[0], "column_pages": 5}, client, from_metadata=True)
    elif "html" in data:
        row = extract_entity_payload(data["html"], collection=kind + "s", entity_id=ident)
    else:
        row = data.get("body", data)
    return document(row, kind, ident, spec.get("question_id"))


def _from_column(spec, client, *, from_metadata=False):
    from columns import column_article
    row, source = column_article(spec, client)
    if from_metadata:
        source["reference"] = "article_metadata"
    return {**document(row, "article", spec["id"]), "source": source}


def answer_page(spec, client, data, question):
    """One page only. Never promote a page of answers to a thread of comments."""
    ident, limit, offset = spec["id"], spec["limit"], spec["offset"]
    endpoint = f"/api/v4/questions/{ident}/answers"
    if client:
        payload = client.get_json(f"{endpoint}?limit={limit}&offset={offset}&platform=desktop"
                                  "&sort_by=default&include=data%5B%2A%5D.content%2Cvoteup_count%2Ccomment_count")
    else:
        payload = data.get("answers")
        if payload is None:
            return None
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise Problem("invalid_answers", "未取得问题下的回答列表。")
    items, errors, seen = [], [], set()
    for i, row in enumerate(payload["data"]):
        try:
            if not isinstance(row, dict):
                raise ValueError
            aid = str(row.get("id"))
            if aid in seen:
                continue
            if not row.get("question"):
                if not question:
                    raise ValueError
                row = {**row, "question": {"id": ident, "title": question["title"]}}
            items.append(document(row, "answer", aid, ident))
            seen.add(aid)
        except (Problem, ValueError, TypeError, OverflowError, RecursionError):
            errors.append(i)
    paging = payload.get("paging")
    paging = paging if isinstance(paging, dict) else {}
    end = paging.get("is_end")
    next_offset = None
    if end is False and isinstance(paging.get("next"), str):
        try:
            nxt = urlsplit(paging["next"])
            offsets = parse_qs(nxt.query, max_num_fields=30).get("offset", [])
            if (nxt.path in (endpoint, "") and nxt.netloc in ("www.zhihu.com", "") and not nxt.fragment
                    and nxt.scheme in ("https", "") and len(offsets) == 1 and offsets[0].isdecimal()
                    and offset < int(offsets[0]) < 2**63):
                next_offset = int(offsets[0])
        except ValueError:
            pass
    return {"items": items, "offset": offset, "is_end": end if type(end) is bool else None,
            "next_offset": next_offset, "unreadable_indices": errors,
            "page_ok": not errors and (end is True or next_offset is not None)}


def archive_markdown(spec, text):
    """Archived files do not carry the upstream per-thread completion flags."""
    source = re.search(r"^> (?:知乎原文|知乎原问题)：\[[^\n]*?\]\((https://[^\s)]+)\)\s*$", text, re.M)
    ref = identify(source[1]) if source else None
    if not ref or ref[:2] != (spec["type"], spec["id"]) or (spec.get("question_id") and ref[2] != spec["question_id"]):
        raise Problem("identity_mismatch", "归档来源与目标原链不一致或缺少原链。")
    heading = re.search(r"^## 评论\s*\n\s*> 已抓取 [0-9]+ 条一级评论", text, re.M)
    part = {"type": spec["type"], "id": spec["id"], "url": source[1], "evidence": "archive_markdown"}
    if spec["read_body"]:
        part["markdown"] = text[:heading.start() if heading else len(text)].strip()
    if spec["comments"]:
        part["comments_markdown"] = text[heading.start():].strip() if heading else None
        part["comments_complete"] = None
    return part


def archive_html(spec, text):
    """Read a rendered local archive without executing scripts or loading its assets."""
    from bs4 import BeautifulSoup
    from zhihu_scraper.content import parse_rich_text
    from zhihu_scraper.render import _blocks_to_markdown
    if not isinstance(text, str) or 'class="metadata"' not in text:
        return None
    doc = BeautifulSoup(text, "html.parser")
    article = doc.find("article")
    if not article:
        return None
    source = article.select_one("section.metadata a[href]")
    if not source or source.get_text(strip=True) not in ("知乎原文", "知乎原问题"):
        return None
    url = source["href"]
    ref = identify(url)
    if not ref or ref[:2] != (spec["type"], spec["id"]) or (spec.get("question_id") and ref[2] != spec["question_id"]):
        raise Problem("identity_mismatch", "HTML 归档与传入原链不符。")

    def as_markdown(element):
        blocks = parse_rich_text(element.decode_contents(), base_url=url)
        return _blocks_to_markdown(blocks, paths={}).strip()

    comments = article.find("section", class_="comments", recursive=False)
    if comments:
        comments.extract()
    part = {"type": spec["type"], "id": spec["id"], "url": url, "evidence": "archive_html"}
    if spec["read_body"]:
        part["markdown"] = as_markdown(article)
    if spec["comments"]:
        part["comments_markdown"] = as_markdown(comments) if comments else None
        part["comments_complete"] = None
    return part
