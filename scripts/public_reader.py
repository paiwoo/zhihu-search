"""Read via the installed scraper. Anonymous unless explicitly configured. No browser."""

from collections import Counter
from dataclasses import replace
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from results import Problem


def open_client():
    from zhihu_scraper.http import ZhihuHttpClient
    return ZhihuHttpClient(cookies={}, max_retries=0, timeout=15, request_interval=0.8,
                           request_jitter=0, sleep=time.sleep)


def configured_workflow():
    """Use the scraper's own profile handling. Never accept a profile from input material."""
    from zhihu_scraper.facade import build_workflow
    from zhihu_scraper.settings import BrowserFallback, load_settings
    name = os.environ.get("ZHIHU_SCRAPER_SETTINGS")
    if not name:
        raise Problem("settings_required", "宿主未指定已授权的 zhihu-scraper 配置，未发起请求。")
    try:
        path = Path(name)
        if (not path.is_absolute() or path.suffix.lower() != ".toml" or path.drive.startswith("\\")
                or path.is_symlink() or not path.is_file() or path.resolve().drive.startswith("\\")):
            raise ValueError
        config = load_settings(path)
        if config.proxy or config.cdp_url or config.cookie_file is None:
            raise ValueError
        if not config.cookie_file.is_absolute() or config.cookie_file.drive.startswith("\\"):
            raise ValueError
        # Use only the existing local application's configured access. Never invoke archive or login.
        config = replace(config, browser_fallback=BrowserFallback.NEVER, media_download=False,
                         output_dir=Path.cwd(), markdown=True, html=False, pdf=False, retries=0,
                         timeout=15, request_interval=max(0.8, config.request_interval))
        return build_workflow(config)
    except Exception:
        # Upstream exceptions can include paths. Keep the error report free of profile details.
        raise Problem("settings_unavailable", "原工具无法使用指定的本地配置，未切换访问方式。") from None


def _payload(client, address, html):
    """Apply identical status and size checks to the upstream client in both modes."""
    from zhihu_scraper.http import InvalidResponseError, ZhihuHttpError
    from zhihu_scraper.source import _is_article_parameter_error
    accept = ("text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8" if html
              else "application/json, text/plain, */*")
    response = client._get(address, accept=accept)
    if len(response.content) > 12 * 1024 * 1024:
        raise Problem("page_too_large", "单页响应超过 12 MiB，已停止解析。")
    if response.status_code != 200:
        if response.status_code == 400 and address.startswith("/api/v4/articles/"):
            try:
                error = response.json()
                if _is_article_parameter_error(error):
                    return error
            except ValueError:
                pass
        raise ZhihuHttpError(response.status_code, "Unexpected HTTP status")
    if html:
        return response.text
    try:
        return response.json()
    except ValueError:
        raise InvalidResponseError("Invalid JSON") from None


class _ArticleResponse:
    """Recognize a documented parameter error before upstream discards a 403 payload."""

    def __init__(self, session):
        self._session = session
        self.bad_parameters = False

    def get(self, *args, **kwargs):
        response = self._session.get(*args, **kwargs)
        if response.status_code == 403 and len(response.content) <= 16384:
            try:
                data = response.json()
                error = data.get("error") if isinstance(data, dict) else None
                self.bad_parameters = isinstance(error, dict) and error.get("code") == 10003
            except ValueError:
                pass
        return response


class PublicReader:
    def __init__(self, *, use_settings=False):
        self.auth = "configured" if use_settings else "anonymous"
        self._workflow = None
        self._client = None
        self._parameter_error = False
        self._requests = Counter()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._workflow is not None or self._client is not None:
            from zhihu_scraper.http import TransportError
            try:
                (self._workflow if self._workflow is not None else self._client).close()
            except TransportError:
                if exc is None:
                    raise Problem("close_failed", "上游 HTTP 客户端关闭异常。") from None

    def receipt(self):
        receipt = {"client": "zhihu_scraper.http.ZhihuHttpClient", "browser_used": False,
                   "auth": self.auth, "requests": dict(self._requests)}
        if self._parameter_error:
            receipt["service_code"] = 10003
        return receipt

    def _article_payload(self, address):
        # Per-client observation only. Keep the exact request, status and no-retry policy.
        session = getattr(self._client, "_session", None)
        if session is None:
            return _payload(self._client, address, False)
        probe = _ArticleResponse(session)
        self._client._session = probe
        try:
            return _payload(self._client, address, False)
        finally:
            self._client._session = session
            self._parameter_error = probe.bad_parameters

    @staticmethod
    def _stage(address, html):
        try:
            url = urlsplit(address)
        except ValueError:
            raise Problem("unsafe_link", "无效的内容地址。") from None
        host = "zhuanlan.zhihu.com" if html else "www.zhihu.com"
        path = (r"/p/[0-9]+" if html else
                r"/api/v4/(?:(?:articles|answers)/[0-9]+|questions/[0-9]+(?:/answers)?|columns/[A-Za-z0-9_-]{1,128}/items|"
                r"comment_v5/(?:(?:articles|answers|zvideos)/[0-9]+/root_comment|comment/[0-9]+/child_comment))")
        if (url.scheme not in {"", "https"} or url.netloc not in {"", host} or url.fragment
                or not re.fullmatch(path, url.path) or re.search(r"[\x00-\x20\x7f\\]", address)):
            raise Problem("unsafe_link", "只能读取知乎原内容与对应的讨论。")
        if html:
            return "article_html"
        suffix = url.path.rsplit("/", 1)[-1]
        return {"answers": "answers", "items": "column", "root_comment": "roots",
                "child_comment": "replies"}.get(suffix, "body")

    def _read(self, address, html=False):
        stage = self._stage(address, html)
        from zhihu_scraper.http import InvalidResponseError, TransportError, UnsafeZhihuUrlError, ZhihuHttpError
        from zhihu_scraper.source import _is_article_parameter_error
        try:
            if self._client is None:
                if self.auth == "configured":
                    self._workflow = configured_workflow()
                    # 4.1.0 shares this native client between source and comment reads.
                    self._client = getattr(self._workflow, "_comment_client", None)
                    if not callable(getattr(self._client, "_get", None)):
                        raise Problem("reader_unavailable", "原工具的读取接口不兼容，已停止。")
                else:
                    self._client = open_client()
            self._requests[stage] += 1
            payload = (self._article_payload(address) if address.startswith("/api/v4/articles/")
                       else _payload(self._client, address, html))
            if html:
                return payload
            if isinstance(payload, dict):
                if "error" not in payload:
                    return payload
                if address.startswith("/api/v4/articles/") and _is_article_parameter_error(payload):
                    return payload  # let upstream parse the public article HTML
            raise Problem("unavailable", "未取得可用的公开数据，已停止。")
        except ZhihuHttpError as exc:
            code = exc.status_code
            if code == 403 and self._parameter_error:
                raise Problem("http_403", "知乎文章接口返回 HTTP 403，服务码 10003（请求参数异常）。未取得正文。"
                              "如有已核实的所属专栏或该文的旧结果，可在读取时指定 --column 或 --column-from。") from None
            raise Problem(f"http_{code}", f"知乎返回 HTTP {code}，已停止访问。") from None
        except TransportError:
            raise Problem("network_error", "知乎连接异常，未自动重试。") from None
        except UnsafeZhihuUrlError:
            raise Problem("unsafe_link", "被上游拒绝的链接。") from None
        except InvalidResponseError:
            raise Problem("invalid_response", "知乎响应异常或发生重定向，已停止。") from None

    def get_html(self, url):
        return self._read(url, html=True)

    def get_json(self, url):
        return self._read(url)

    def comment_page(self, cursor, root, index):
        return self.get_json(cursor)
