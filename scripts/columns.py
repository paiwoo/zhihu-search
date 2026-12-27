"""Resolve an explicitly identified public column. Return only the requested article."""

import os
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from local_result import SCHEMA, read_file
from results import Problem, identify


def column_url(link):
    if not isinstance(link, str) or len(link) > 2048 or re.search(r'[\s\\<>"\x00-\x1f]', link):
        raise Problem("invalid_column", "请提供知乎专栏原链。")
    # Never forward tracking parameters or a host supplied by an archive.
    match = re.fullmatch(
        r"https://(?:(?:www\.)?zhihu\.com/column/|api\.zhihu\.com/columns/|zhuanlan\.zhihu\.com/(?!p(?:/|$)))"
        r"([A-Za-z0-9_-]{1,128})/?(?:[?#].*)?", link)
    if not match:
        raise Problem("invalid_column", "需要知乎专栏链接，不能用文章、作者主页或其他站点代替。")
    return "https://www.zhihu.com/column/" + match[1]


def archived_column(path, article_id):
    """Take only source metadata. The article body must come from a fresh online response."""
    data = read_file(path)
    links = []
    source = None
    if data.get("schema") == SCHEMA:
        body = data.get("body")
        if (data.get("type") != "article" or data.get("id") != article_id
                or data.get("mode") != "online" or data.get("status") not in ("ok", "partial")
                or not isinstance(body, dict) or body.get("id") != article_id
                or body.get("type") != "article" or body.get("url") != data.get("url")
                or body.get("evidence") != "body" or not isinstance(body.get("markdown"), str)
                or not body["markdown"].strip()):
            raise Problem("identity_mismatch", "旧结果缺少这篇文章的原链和在线正文。")
        source = body["url"]
        ref = body.get("source")
        if isinstance(ref, dict) and ref.get("kind") == "column":
            links.append(ref.get("url"))
            if data.get("source_column"):
                links.append(data["source_column"])
        elif isinstance(body.get("columns"), list):
            links.extend(body["columns"])
    elif isinstance(data.get("archive"), str):
        header = data["archive"].split("\n", 20)[:20]
        if header and header[0].startswith("# "):
            for line in header[1:]:
                if line.strip() and not line.startswith("> "):
                    break
                match = re.fullmatch(r"> 知乎原文：\[.*?\]\((https://[^\s)]+)\)\s*", line)
                if match:
                    if source and source != match[1]:
                        raise Problem("identity_mismatch", "这份归档有多个不同原链，无法确认来源。")
                    source = match[1]
                if line.startswith(("> 收录专栏：", "> 本次归档自：")):
                    links.extend(re.findall(r"\]\((https://[^\s)]+)\)", line))
    elif isinstance(data.get("html"), str):
        from bs4 import BeautifulSoup
        doc = BeautifulSoup(data["html"], "html.parser")
        article = doc.find("article")
        if article:
            ref = article.select_one(":scope > section.metadata a[href]")
            if ref and ref.get_text(strip=True) == "知乎原文":
                source = ref["href"]
            for p in article.select(":scope > aside.archive-context > p"):
                if p.get_text(strip=True).startswith(("收录专栏：", "本次归档自：")):
                    links.extend(a["href"] for a in p.select("a[href]"))
    if identify(source) != ("article", article_id, None):
        raise Problem("identity_mismatch", "归档原链未指向这篇文章，未访问专栏。")
    valid = {column_url(link) for link in links}
    if len(valid) != 1:
        raise Problem("column_required", "归档未标明唯一的所属专栏，请用 --column 指定已核实的专栏原链。")
    return valid.pop()


def known_column(article_id):
    """One exact filename in a host-selected library, no scanning and no implicit writes."""
    folder = os.environ.get("ZHIHU_ARTICLE_LIBRARY")
    if not folder:
        return None
    try:
        base = Path(folder)
        if (not base.is_absolute() or base.drive.startswith("\\") or base.is_symlink()
                or base.resolve().drive.startswith("\\") or not base.is_dir()
                or not re.fullmatch(r"[0-9]{1,32}", article_id)):
            raise ValueError
        candidate = base / (article_id + ".json")
        if not candidate.exists():
            return None
        try:
            return archived_column(candidate, article_id)
        except Problem as error:
            if error.args[0] == "column_required":
                # A correctly matched direct result may have no unique column reference.
                return None
            raise
    except (OSError, ValueError, RuntimeError):
        raise Problem("invalid_library", "请核对宿主为当前项目指定的本地知乎结果目录。") from None


class _ColumnPages:
    """Limit the native iterator to the selected column, moving numeric offsets and page budget."""

    def __init__(self, client, token, limit):
        self.client = client
        self.endpoint = f"/api/v4/columns/{token}/items"
        self.limit = limit
        self.pages = 0
        self.offset = -1

    def get_json(self, cursor):
        if self.pages >= self.limit:
            raise Problem("column_page_limit", "已到专栏本次查找上限，尚未找到指定文章，不能判定文章不存在。")
        try:
            uri = urlsplit(cursor)
            params = parse_qs(uri.query, keep_blank_values=True, max_num_fields=12)
            positions = params.get("offset", [])
            if (uri.path != self.endpoint or uri.scheme not in ("", "https") or uri.fragment
                    or uri.netloc not in ("", "www.zhihu.com") or len(positions) != 1
                    or not re.fullmatch(r"[0-9]{1,18}", positions[0]) or int(positions[0]) <= self.offset):
                raise ValueError
            self.offset = int(positions[0])
        except (TypeError, ValueError):
            raise Problem("invalid_column_cursor", "专栏分页位置异常，已停止。") from None
        # Only a bounded, numeric offset can affect the request. No supplied URL is fetched.
        page = self.client.get_json(f"{self.endpoint}?limit=20&offset={self.offset}")
        if (not isinstance(page, dict) or not isinstance(page.get("data"), list)
                or not isinstance(page.get("paging"), dict) or type(page["paging"].get("is_end")) is not bool):
            raise Problem("invalid_column_page", "专栏分页状态未知，不能确认是否到达末页。")
        self.pages += 1
        return page


def column_article(spec, client):
    from zhihu_scraper.source import InvalidZhihuPayloadError, PaginationLoopError, ZhihuSource
    column = spec["column"]
    pages = _ColumnPages(client, column.rsplit("/", 1)[-1], spec["column_pages"])
    try:
        for item in ZhihuSource(pages).iter_column_article_payloads(column, page_size=20):
            if str(item.get("id")) == spec["id"] and item.get("type", "article") == "article":
                return item, {"kind": "column", "url": column, "pages": pages.pages, "offset": pages.offset}
    except (InvalidZhihuPayloadError, PaginationLoopError, ValueError, TypeError):
        raise Problem("invalid_column_page", "专栏返回的文章列表或分页信息异常。") from None
    raise Problem("article_not_in_column", "所选专栏的可见列表中未找到指定文章，未用其他文章替代。")
