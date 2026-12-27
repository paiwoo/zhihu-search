"""Normalize untrusted search snippets without fetching their URLs."""

import html
import re
from urllib.parse import urlsplit


class Problem(Exception):
    """Only controlled error codes and messages should leave this process."""

    def __init__(self, code, message, *, transport=None):
        super().__init__(code, message)
        self.transport = transport

    def as_json(self):
        result = {"status": "error", "code": self.args[0], "message": self.args[1]}
        if self.transport is not None:
            result["transport"] = self.transport
        return result


def clean(value, size=360):
    if not isinstance(value, str):
        return None
    text = re.sub(r"</?(?:em|strong|b)\s*>", "", value, flags=re.I)
    text = html.unescape(re.sub(r"<br\s*/?>", " ", text, flags=re.I))
    text = " ".join(text.split())
    return (text[:size] + "…" if len(text) > size else text) or None


def number(value):
    return value if type(value) is int and value >= 0 else None


def identify(url):
    """Return (type, stable content ID, question ID) only for Zhihu permalinks."""
    if not isinstance(url, str) or re.search(r'[\x00-\x20\x7f<>"\\]', url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https":
        return None
    host = parts.netloc.lower()
    if host == "zhuanlan.zhihu.com":
        match = re.fullmatch(r"/p/([0-9]+)/?", parts.path)
        if match:
            return "article", match[1], None
    if host in {"www.zhihu.com", "m.zhihu.com", "zhihu.com"}:
        match = re.fullmatch(r"/question/([0-9]+)(?:/answer/([0-9]+))?/?", parts.path)
        if match:
            question, answer = match.groups()
            return ("answer", answer, question) if answer else ("question", question, question)
    return None


def check_response(payload):
    if not isinstance(payload, dict) or type(payload.get("Code")) is not int:
        raise Problem("invalid_response", "缺少有效的知乎响应状态。")
    code = payload["Code"]
    if code != 0:
        reason = {10001: "参数有误或问题不存在", 20001: "鉴权或授权失败",
                  30001: "频率或当日额度受限", 30002: "累计次数已用完",
                  30003: "平台拒绝请求", 90001: "服务异常"}.get(code, "未知错误")
        raise Problem("api_error", f"知乎服务返回 {code}，{reason}。")
    return payload.get("Data")


def pagination(data, offset):
    info = data.get("Paging")
    page = {"is_end": None, "next_offset": None}
    if isinstance(info, dict) and type(info.get("IsEnd")) is bool:
        page["is_end"] = info["IsEnd"]
        page["total_reported"] = number(info.get("Totals"))
        if page["is_end"]:
            return page
        nxt = number(info.get("NextOffset"))
        if nxt is not None and offset < nxt <= 2**63 - 1:
            page["next_offset"] = nxt
            return page
    page["warning"] = "分页信息缺失或偏移未前进，停止翻页。"
    return page


def normalize(payload, *, limit, kind="all", question=None, offset=0, required=()):
    web = isinstance(payload, list)
    if web:
        data = {"Items": payload}
        source = "web_snippet"
    else:
        data = check_response(payload)
        source = "zhihu_answer_summary" if question else "zhihu_search_summary"
    if not isinstance(data, dict) or not isinstance(data.get("Items"), list):
        raise Problem("invalid_response", "缺少结果列表，无法判断是否有匹配项。")

    rows = data["Items"]
    items, seen = [], {}
    skipped = {"invalid": 0, "filtered": 0, "duplicate": 0}
    for row in rows:
        url = row.get("url" if web else "Url") if isinstance(row, dict) else None
        ref = identify(url)
        if not ref:
            skipped["invalid"] += 1
            continue
        content_type, content_id, parent = ref
        if (kind != "all" and content_type != kind) or (
                question and (content_type != "answer" or parent != question)):
            skipped["filtered"] += 1
            continue
        snippet_key = "snippet" if web else ("Summary" if question else "ContentText")
        title = clean(row.get("title" if web else "Title"), 180)
        snippet = clean(row.get(snippet_key))
        evidence = "\n".join("".join((s or "").casefold().split()) for s in (title, snippet))
        if any("".join(word.casefold().split()) not in evidence for word in required):
            skipped["filtered"] += 1
            continue
        if ref[:2] in seen:
            skipped["duplicate"] += 1
            first = seen[ref[:2]]
            if not first["title"] and title:
                first["title"] = title
            if not first["snippet"] and snippet:
                first["snippet"] = snippet
            continue
        item = {"type": content_type, "id": content_id, "url": url,
                "title": title, "snippet": snippet}
        seen[ref[:2]] = item
        if parent:
            item["question_url"] = f"https://www.zhihu.com/question/{parent}"
        if not web and not question:
            item.update(author=clean(row.get("AuthorName"), 80),
                        votes=number(row.get("VoteUpCount")), comments=number(row.get("CommentCount")),
                        created_unix=number(row.get("CreateTime")), updated_unix=number(row.get("EditTime")))
        items.append(item)

    status = "ok" if items else ("no_match" if rows else "empty_page")
    result = {"status": status, "source": source, "received": len(rows),
              "matched": len(items), "skipped": skipped, "items": items[:limit]}
    for item in result["items"]:
        item["evidence"] = source if item["snippet"] else ("title_only" if item["title"] else "link_only")
    if question and not web:
        result["page"] = pagination(data, offset)
    if not rows and data.get("EmptyReason"):
        result["empty_reason"] = clean(data["EmptyReason"], 160)
    return result
