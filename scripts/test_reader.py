"""Offline contract checks. Use the zhihu-scraper interpreter for the full suite."""

from io import BytesIO
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

import reader
import zhihu
from results import Problem


ARTICLE = "https://zhuanlan.zhihu.com/p/123"
QUESTION = "https://www.zhihu.com/question/99"
ANSWER = QUESTION + "/answer/456"
ROOT = "/api/v4/comment_v5/articles/123/root_comment"
SUB = "/api/v4/comment_v5/comment/1/child_comment"
COLUMN = "https://www.zhihu.com/column/Example-Column_1"
COL_ITEMS = "/api/v4/columns/Example-Column_1/items"
HAS_BACKEND = sys.version_info >= (3, 12) and importlib.util.find_spec("zhihu_scraper") is not None


def article():
    return {"id": 123, "type": "article", "title": "测试标题", "author": {"name": "甲"},
            "content": "<p>前言 &amp; 开头</p><h2>小节</h2><p>" + "正文" * 1600 + "结尾</p>"}


def answer():
    return {"id": 456, "type": "answer", "question": {"id": 99, "title": "问题"},
            "created_time": 1700000000, "content": "<p>一个具体回答</p>"}


def stream(payload):
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return BytesIO(text.encode("utf-8-sig"))


def spec(*args):
    return reader.request_spec(zhihu.parse(args))


def comment(cid, children=0):
    return {"id": str(cid), "child_comment_count": children, "content": f"<p>第{cid}条</p>",
            "created_time": 1700000000, "like_count": 2, "author": {"member": {"name": "示例"}}}


def page(rows, link=None):
    return {"data": rows, "paging": {"is_end": link is None, "next": link}}


def pages(rows, prefix, size=20):
    if not rows:
        return [page([])]
    result = []
    for i in range(0, len(rows), size):
        cursor = f"{prefix}?offset={i+size}&limit={size}" if i + size < len(rows) else None
        result.append(page(rows[i:i+size], cursor))
    return result


def archive(roots, replies):
    main = [comment(i + 1, replies if not i else 0) for i in range(roots)]
    children = [comment(i + 500) for i in range(replies)]
    return {"url": ARTICLE, "body": article(), "root_pages": pages(main, ROOT),
            "reply_pages": {"1": pages(children, SUB)}}


class EntryTests(unittest.TestCase):
    def test_column_options_are_specific_to_online_article_lookup(self):
        for opts in (("read", ANSWER, "--column", COLUMN),
                     ("read", ARTICLE, "--column", "https://example.net/column/Example-Column_1"),
                     ("read", ARTICLE, "--column", "https://www.zhihu.com/column/x/../y"),
                     ("read", ARTICLE, "--column", COLUMN, "--stdin"),
                     ("read", ARTICLE, "--column", COLUMN, "--input", "x.md"),
                     ("read", ARTICLE, "--column-pages", "2"),
                     ("read", ARTICLE, "--column", COLUMN, "--column-pages", "0"),
                     ("read", ARTICLE, "--column", COLUMN, "--column-pages", "51")):
            with self.subTest(args=opts), self.assertRaises(Problem):
                spec(*opts)
        plan = zhihu.run(["read", ARTICLE, "--column", COLUMN + "?utm_source=search"], None)
        self.assertEqual(plan["status"], "plan")
        self.assertEqual(plan["column"], COLUMN)
        old = spec("read", ARTICLE, "--column", "https://zhuanlan.zhihu.com/Example-Column_1?from=elsewhere")
        self.assertEqual(old["column"], COLUMN)
        with self.assertRaises(Problem):
            spec("read", ARTICLE, "--column", ARTICLE)

    def test_quick_start_shows_the_answer_under_the_right_parent_without_a_backend(self):
        sample = Path(__file__).resolve().parents[1] / "examples" / "result.json"
        with patch.object(zhihu.subprocess, "run", side_effect=AssertionError("offline only")):
            out = zhihu.run(["view", str(sample), "--part", "comments"], None)
        self.assertEqual((out["mode"], out["total"]), ("imported", 3))
        self.assertEqual([row["level"] for row in out["items"]], [1, 2, 1])
        self.assertEqual(out["items"][1]["root_id"], out["items"][0]["id"])
        self.assertIn("北边有坡道", out["items"][1]["markdown"])

    def test_discovery_is_local(self):
        with patch.object(zhihu.subprocess, "run") as run:
            out = zhihu.run(["read", ANSWER + "?utm_source=123", "--comments"], None)
            self.assertEqual(out["url"], ANSWER)
            self.assertFalse(out["searched"])
            run.assert_not_called()

    def test_configured_access_is_an_explicit_online_option(self):
        self.assertFalse(spec("comments", ARTICLE, "--online")["use_settings"])
        self.assertTrue(spec("read", ARTICLE, "--use-settings", "--online")["use_settings"])
        for mode in ([], ["--stdin"], ["--input", "example.json"]):
            with self.assertRaises(Problem):
                spec("comments", ARTICLE, "--use-settings", *mode)
        with self.assertRaises(Problem):
            zhihu.parse(["search", "知乎", "--online", "--use-settings"])

    def test_rejects_non_content_links_and_unsupported_combinations(self):
        for args in (["read", "https://www.zhihu.com.user.example/question/1"],
                     ["read", "https://www.zhihu.com@elsewhere.example/question/1"],
                     ["read", "https://www.zhihu.com/people/x"], ["comments", QUESTION],
                     ["read", ARTICLE, "--limit", "10"], ["read", QUESTION, "--comments"],
                     ["comments", ANSWER, "--max-pages", "0"], ["read", ARTICLE, "--resume"],
                     ["read", QUESTION, "--offset", "-1"], ["read", QUESTION, "--limit", "21"]):
            with self.subTest(args=args), self.assertRaises(Problem):
                spec(*args)

    def test_archive_import_reports_unknown_not_complete(self):
        text = f"# 标题\n\n> 知乎原文：[{ARTICLE}]({ARTICLE})\n\n正文\n\n## 评论\n\n> 已抓取 2 条一级评论\n\n### 甲 · 4 赞\n\n原评论\n"
        result = reader.execute(spec("read", ARTICLE, "--stdin", "--comments"), stream(text))
        self.assertEqual(result["status"], "partial")
        self.assertIsNone(result["archive"]["comments_complete"])
        self.assertIn("原评论", result["archive"]["comments_markdown"])
        self.assertNotIn("原评论", result["archive"]["markdown"])
        with self.assertRaises(Problem):
            reader.execute(spec("read", ANSWER, "--stdin"), stream(text))

    def test_public_transport_refuses_other_routes_before_io(self):
        with patch("public_reader.open_client") as connection:
            for link in ("https://example.com/api/v4/articles/123", "/api/v4/me", "/account/login",
                         "https://www.zhihu.com:333/api/v4/articles/123", "/api/v4/articles/123/../me"):
                with self.subTest(link=link), self.assertRaises(Problem):
                    reader.PublicReader().get_json(link)
            connection.assert_not_called()

    def test_offline_import_does_not_create_a_client(self):
        text = f"# 标题\n\n> 知乎原文：[{ARTICLE}]({ARTICLE})\n\n内容"
        with patch("public_reader.open_client") as create:
            out = reader.execute(spec("read", ARTICLE, "--stdin"), stream(text))
            self.assertNotIn("transport", out)
            create.assert_not_called()

    def test_existing_file_not_overwritten(self):
        with self.assertRaises(Problem):
            reader._output_path(str(Path(__file__)))

    def test_view_rechecks_empty_rows_in_old_files_without_a_backend(self):
        from local_result import view
        data = {"schema": reader.SCHEMA, "status": "ok", "comments": {"complete": True, "items": [
            {"id": "1", "markdown": "正常", "replies": {"complete": True, "items": [
                {"id": "9", "markdown": " \u200b ", "root_id": "1"}]}}]}}
        with patch("local_result.read_file", return_value=data):
            receipt = view(zhihu.parse(["view", "old.json"]))
            rows = view(zhihu.parse(["view", "old.json", "--part", "comments"]))
        self.assertEqual(receipt["status"], "partial")
        self.assertEqual(receipt["comments"]["unavailable_ids"], ["9"])
        self.assertFalse(rows["comments_complete"])
        self.assertEqual(rows["unavailable_count"], 1)
        self.assertTrue(rows["items"][1]["content_unavailable"])


@unittest.skipUnless(HAS_BACKEND, "Use the installed zhihu-scraper Python for integration tests")
class ContentTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict("os.environ", {"ZHIHU_ARTICLE_LIBRARY": ""})
        env.start()
        self.addCleanup(env.stop)
        net = patch("socket.socket.connect", side_effect=AssertionError("tests are strictly offline"))
        net.start()
        self.addCleanup(net.stop)
        # curl_cffi does not use Python sockets. Replace the session at its actual I/O boundary.
        sessions = patch("zhihu_scraper.http.requests.Session", autospec=True)
        self.session = sessions.start().return_value
        self.session.get.side_effect = AssertionError("Unexpected outbound request")
        self.addCleanup(sessions.stop)
        for target in ("zhihu_scraper.facade.BrowserFallback", "zhihu_scraper.facade._configured_cookies",
                       "zhihu_scraper.http.load_cookies", "subprocess.Popen"):
            guard = patch(target, side_effect=AssertionError("unexpected browser, process or credential access"))
            guard.start()
            self.addCleanup(guard.stop)

    def response(self, body=None, status=200, text=""):
        return SimpleNamespace(status_code=status, text=text, content=text.encode(), headers={}, json=lambda: body)

    def test_environment_alone_never_enables_a_profile(self):
        self.session.get.side_effect = [self.response(page([]))]
        with patch.dict("os.environ", {"ZHIHU_SCRAPER_SETTINGS": "must-not-open.toml"}), \
             patch("public_reader.configured_workflow") as setup:
            out = reader.execute(spec("comments", ARTICLE, "--online"), None)
        setup.assert_not_called()
        self.assertEqual(out["transport"]["auth"], "anonymous")

    def test_article_error_10003_on_403_is_identified_but_never_retried(self):
        self.session.get.side_effect = [self.response({"error": {"code": 10003, "message": "private response"}}, status=403)]
        with self.assertRaises(Problem) as caught:
            reader.execute(spec("read", ARTICLE, "--online"), None)
        err = caught.exception.as_json()
        self.assertEqual(err["code"], "http_403")
        self.assertEqual(err["transport"]["service_code"], 10003)
        self.assertNotIn("private response", str(err))
        self.session.get.assert_called_once()
        self.session.close.assert_called_once()

    def test_column_uses_exact_id_over_title_and_never_fetches_other_articles(self):
        wrong = dict(article(), id=234, content="不应输出这一篇")
        cursor = "http://www.zhihu.com" + COL_ITEMS + "?offset=20&limit=20"
        first = page([wrong], cursor)
        second = page([wrong, article()], COL_ITEMS + "?offset=40")
        with self.configured(self.response(first), self.response(second)), patch("public_reader.time.sleep"):
            out = reader.execute(spec("read", ARTICLE, "--column", COLUMN, "--online", "--use-settings"), None)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["body"]["source"], {"kind": "column", "url": COLUMN, "pages": 2, "offset": 20})
        self.assertEqual(out["body"]["markdown"].count("正文"), 1600)
        self.assertNotIn("不应输出这一篇", str(out))
        self.assertEqual(out["transport"]["requests"], {"column": 2})
        self.assertEqual(self.session.get.call_args_list[1].args[0], "https://www.zhihu.com" + COL_ITEMS + "?limit=20&offset=20")

    def test_public_article_metadata_can_identify_just_one_column(self):
        meta = {"id": 123, "type": "article", "title": "标题", "column": {"slug": "Example-Column_1"}}
        with self.configured(self.response(meta), self.response(page([article()]))), patch("public_reader.time.sleep"):
            out = reader.execute(spec("read", ARTICLE, "--online", "--use-settings"), None)
        self.assertEqual(out["body"]["source"]["url"], COLUMN)
        self.assertEqual(out["body"]["source"]["reference"], "article_metadata")
        self.assertEqual(out["transport"]["requests"], {"body": 1, "column": 1})
        for bad in (dict(meta, id=999), dict(meta, is_preview=True), dict(meta, isPaywall=True),
                    dict(meta, columns=[{"slug":"ambiguous"}]), dict(meta, is_full=False)):
            self.session.get.reset_mock()
            with self.configured(self.response(bad)), self.assertRaises(Problem):
                reader.execute(spec("read", ARTICLE, "--online", "--use-settings"), None)
            self.session.get.assert_called_once()

    def test_unreliable_column_page_is_not_confused_with_missing_article(self):
        self.session.get.side_effect = [self.response({"data": []})]
        with self.assertRaises(Problem) as caught:
            reader.execute(spec("read", ARTICLE, "--column", COLUMN, "--online"), None)
        self.assertEqual(caught.exception.args[0], "invalid_column_page")

    def test_column_failures_stop_before_any_other_route(self):
        wrong = dict(article(), id=789)
        for payload, code in ((page([wrong]), "article_not_in_column"),
                              (page([dict(article(), isPreview=True)]), "restricted_body"),
                              (page([dict(article(), is_full=False)]), "restricted_body"),
                              (page([dict(article(), content="", excerpt="只有摘要")]), "body_unavailable"),
                              (page([wrong], "https://example.org" + COL_ITEMS + "?offset=20"), "invalid_column_page"),
                              (page([wrong], COL_ITEMS + "?offset=00"), "invalid_column_cursor"),
                              (page([wrong], COL_ITEMS + "?offset=5&offset=6"), "invalid_column_cursor"),
                              (page([wrong], "/api/v4/columns/other/items?offset=20"), "invalid_column_page")):
            self.session.get.reset_mock()
            self.session.get.side_effect = [self.response(payload)]
            with self.subTest(code=code), self.assertRaises(Problem) as err:
                reader.execute(spec("read", ARTICLE, "--column", COLUMN, "--online"), None)
            self.assertEqual(err.exception.args[0], code)
            self.session.get.assert_called_once()
        self.session.get.side_effect = [self.response(page([wrong], COL_ITEMS + "?offset=20"))]
        with self.assertRaises(Problem) as err:
            reader.execute(spec("read", ARTICLE, "--column", COLUMN, "--column-pages", "1", "--online"), None)
        self.assertEqual(err.exception.args[0], "column_page_limit")
        self.assertEqual(err.exception.transport["requests"], {"column": 1})

    def test_archived_column_uses_only_the_source_not_old_text(self):
        import tempfile
        from zhihu_scraper.normalize import normalize_article
        from zhihu_scraper.render import MarkdownRenderer, HtmlRenderer
        old = normalize_article(dict(article(), content="<p>旧文本</p>",
                                column={"title":"示例", "id":"Example-Column_1", "url":"https://api.zhihu.com/columns/Example-Column_1"}))
        for renderer, ext in ((MarkdownRenderer(), ".md"), (HtmlRenderer(), ".html")):
            with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent) as folder:
                path = Path(folder) / ("旧归档" + ext)
                path.write_text(renderer.render(old), encoding="utf-8")
                with self.configured(self.response(page([comment(1)])), self.response(page([article()]))), patch("public_reader.time.sleep"):
                    out = reader.execute(spec("read", ARTICLE, "--online", "--use-settings", "--comments", "--column-from", str(path)), None)
                self.assertEqual(out["transport"]["requests"], {"roots": 1, "column": 1})
                self.assertEqual(out["source_column"], COLUMN)
                self.assertTrue(out["body"]["markdown"].endswith("结尾"))
                self.assertNotIn("旧文本", str(out))
                self.assertNotIn(path.name, str(out))
                self.assertTrue(out["comments"]["complete"])
                with self.assertRaises(Problem) as caught:
                    reader.execute(spec("read", ARTICLE + "4", "--online", "--column-from", str(path)), None)
                self.assertEqual(caught.exception.args[0], "identity_mismatch")
                self.assertFalse(caught.exception.transport["requests"])

    def test_project_result_refreshes_a_single_url_without_reusing_the_text(self):
        import tempfile
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent) as folder:
            saved = Path(folder) / "123.json"
            with self.configured(self.response(page([dict(article(), content="<p>旧版本</p>")]))):
                receipt = reader.execute(spec("read", ARTICLE, "--online", "--use-settings", "--column", COLUMN,
                                              "--output", str(saved)), None)
            self.assertEqual(receipt["column_reference"], "explicit")
            previous = saved.read_bytes()
            for opts, evidence in (([], "project_result"), (["--column-from", str(saved)], "selected_file")):
                with self.configured(self.response(page([article()]))), \
                     patch.dict("os.environ", {"ZHIHU_ARTICLE_LIBRARY": folder}), \
                     patch.object(Path, "glob", side_effect=AssertionError("must not scan")), \
                     patch.object(Path, "iterdir", side_effect=AssertionError("must not enumerate")):
                    out = reader.execute(spec("read", ARTICLE, "--online", "--use-settings", *opts), None)
                self.assertEqual(out["transport"]["requests"], {"column": 1})
                self.assertEqual(out["column_reference"], evidence)
                self.assertEqual(out["body"]["markdown"].count("正文"), 1600)
                self.assertNotIn("旧版本", str(out))
                self.assertNotIn(folder, str(out))
                self.assertEqual(saved.read_bytes(), previous)
            mismatched = json.loads(previous)
            mismatched["body"]["id"] = "999"
            saved.write_text(json.dumps(mismatched), encoding="utf-8")
            with patch.dict("os.environ", {"ZHIHU_ARTICLE_LIBRARY": folder}), self.assertRaises(Problem) as caught:
                reader.execute(spec("read", ARTICLE, "--online", "--use-settings"), None)
            self.assertEqual(caught.exception.args[0], "identity_mismatch")
            self.assertFalse(caught.exception.transport["requests"])

    def test_source_directory_is_not_used_for_comments_offline_or_anonymous_access(self):
        with patch("reader.known_column", side_effect=AssertionError("unexpected local access")), \
             patch.dict("os.environ", {"ZHIHU_ARTICLE_LIBRARY": "untrusted"}), \
             self.configured(self.response(page([])), self.response(article())):
            self.imported(article(), "read", ARTICLE)
            reader.execute(spec("comments", ARTICLE, "--online", "--use-settings"), None)
            reader.execute(spec("read", ARTICLE, "--online"), None)
            self.assertEqual(self.session.get.call_count, 2)

    def test_column_checkpoint_keeps_the_original_source_after_pause(self):
        args = ("read", ARTICLE, "--comments", "--online", "--use-settings")
        with self.configured(self.response(page([comment(1,1)])), self.response(page([comment(7)])),
                             self.response(page([article()]))), patch("public_reader.time.sleep"):
            first = reader.execute(spec(*args, "--column", COLUMN, "--max-pages", "1"), None)
            with self.assertRaises(Problem) as err:
                reader.execute(spec(*args, "--resume", "--column", COLUMN + "2"), stream(first))
            self.assertEqual(err.exception.args[0], "invalid_resume")
            out = reader.execute(spec(*args, "--resume"), stream(first))
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["source_column"], COLUMN)
        self.assertEqual(out["column_reference"], "checkpoint")
        self.assertEqual(out["body"]["source"]["kind"], "column")
        self.assertEqual(out["transport"]["requests"], {"replies":1, "column":1})
        self.assertTrue(out["comments"]["complete"])

    def test_question_answer_read_never_needs_a_separate_question_request_in_configured_mode(self):
        rows = [answer(), dict(answer(), id=457, isTruncated=True), dict(answer(), id=458, question={"id":101,"title":"其他题目"})]
        with self.configured(self.response(page(rows, "/api/v4/questions/99/answers?offset=3"))):
            out = reader.execute(spec("read", QUESTION, "--online", "--limit", "3", "--use-settings"), None)
        self.assertEqual(out["transport"]["requests"], {"answers": 1})
        self.assertEqual(out["question"]["evidence"], "answer_context")
        self.assertEqual(out["question"]["id"], "99")
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["answers"]["next_offset"], 3)
        self.assertEqual(out["answers"]["unreadable_indices"], [1, 2])
        self.assertEqual(out["answers"]["items"][0]["markdown"], "一个具体回答")
        self.session.get.assert_called_once()

    def test_missing_profile_stops_before_network_without_falling_back(self):
        for name, code in (("", "settings_required"), ("untrusted.toml", "settings_unavailable"),
                           (str(Path(__file__).resolve()), "settings_unavailable")):
            with patch.dict("os.environ", {"ZHIHU_SCRAPER_SETTINGS": name}), self.assertRaises(Problem) as error:
                reader.execute(spec("comments", ARTICLE, "--online", "--use-settings"), None)
            self.assertEqual(error.exception.args[0], code)
            self.assertEqual(error.exception.transport["requests"], {})
        self.session.get.assert_not_called()

    def test_native_profile_kept_in_application_and_no_browser_on_denial(self):
        import tempfile
        from public_reader import open_client
        from zhihu_scraper.settings import ArchiveSettings, BrowserFallback
        native = open_client()
        workflow = SimpleNamespace(_comment_client=native, close=native.close)
        self.session.get.side_effect = [self.response(page([comment(1, 1)])), self.response(status=403)]
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent) as folder:
            path = Path(folder) / "test-only-settings.toml"
            path.touch()
            fake = ArchiveSettings(cookie_file=Path(folder) / "not-a-real-profile.json", retries=2)
            with patch.dict("os.environ", {"ZHIHU_SCRAPER_SETTINGS": str(path)}), \
                 patch("zhihu_scraper.settings.load_settings", return_value=fake), \
                 patch("zhihu_scraper.facade.build_workflow", return_value=workflow) as create:
                out = reader.execute(spec("comments", ARTICLE, "--online", "--use-settings"), None)
            config = create.call_args.args[0]
            self.assertIs(config.browser_fallback, BrowserFallback.NEVER)
            self.assertEqual(config.retries, 0)
            self.assertFalse(config.media_download)
            self.assertNotIn(path.name, json.dumps(out))
            self.assertNotIn(fake.cookie_file.name, json.dumps(out))
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["transport"]["auth"], "configured")
        self.assertFalse(out["transport"]["browser_used"])
        self.assertEqual(out["comments"]["stop"]["code"], "http_403")
        self.assertEqual(self.session.get.call_count, 2)
        self.session.close.assert_called_once()

    def test_resume_cannot_switch_between_configured_and_anonymous(self):
        self.session.get.side_effect = [self.response(page([comment(1, 1)]))]
        first = reader.execute(spec("comments", ARTICLE, "--online", "--max-pages", "1"), None)
        self.assertEqual(first["comments"]["stop"]["code"], "page_budget")
        with patch("public_reader.configured_workflow") as setup, self.assertRaises(Problem) as error:
            reader.execute(spec("comments", ARTICLE, "--online", "--use-settings", "--resume"), stream(first))
        self.assertEqual(error.exception.args[0], "resume_auth_mismatch")
        setup.assert_not_called()
        self.session.get.assert_called_once()

    def configured(self, *responses):
        from public_reader import open_client
        self.session.get.side_effect = list(responses)

        def workflow():
            native = open_client()
            return SimpleNamespace(_comment_client=native, close=native.close)

        return patch("public_reader.configured_workflow", side_effect=workflow)

    def test_combined_configured_resume_preserves_all_comments_when_body_denied(self):
        import tempfile
        from local_result import view
        # Synthetic replay of the observed counts, not a copy of the discussion.
        roots = [comment(i, 8 if i == 1 else 2 if i <= 14 else 0) for i in range(1, 25)]
        batches = pages(roots, ROOT, size=10)
        for root in roots[:14]:
            start = int(root["id"]) * 100
            batches.append(page([comment(start + j) for j in range(root["child_comment_count"])]))
        args = ("read", ARTICLE, "--online", "--use-settings", "--comments")
        with self.configured(*(self.response(p) for p in batches), self.response(status=403)), \
             patch("public_reader.time.sleep"), tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent) as d:
            first = reader.execute(spec(*args, "--max-pages", "2"), None)
            self.assertEqual(first["transport"]["requests"], {"roots": 2})
            self.assertEqual(first["body_status"], "not_requested")
            self.assertEqual(first["comments"]["root_count"], 20)
            self.assertEqual(first["comments"]["stop"]["code"], "page_budget")
            with self.assertRaises(Problem):
                reader.execute(spec("comments", ARTICLE, "--online", "--use-settings", "--resume"), stream(first))
            dst = str(Path(d) / "discussion.json")
            out = reader.execute(spec(*args, "--resume", "--output", dst), stream(first))
            self.assertEqual(out["transport"]["requests"], {"roots": 1, "replies": 14, "body": 1})
            self.assertEqual(out["status"], "partial")
            self.assertEqual(out["body_status"], "unavailable")
            self.assertEqual(out["code"], "http_403")
            self.assertNotIn("body_chars", out)
            self.assertTrue(out["comments"]["complete"])
            self.assertEqual(out["comments"]["unique_count"], 58)
            self.assertEqual(out["comments"]["unavailable_count"], 0)
            rows = view(zhihu.parse(["view", dst, "--part", "comments", "--limit", "60"]))
            self.assertEqual(len(rows["items"]), 58)
            self.assertEqual(rows["body_status"], "unavailable")
            self.assertEqual(rows["code"], "http_403")
            self.assertTrue(rows["comments_complete"])
            missing = view(zhihu.parse(["view", dst, "--part", "body"]))
            self.assertEqual(missing["status"], "partial")
            self.assertEqual(missing["code"], "http_403")
            self.assertTrue(missing["comments"]["complete"])
            self.assertNotIn("markdown", missing)
            with self.assertRaises(Problem) as caught:
                reader.execute(spec(*args, "--resume", "--input", dst), None)
            self.assertEqual(caught.exception.args[0], "resume_blocked")
            self.assertEqual(self.session.get.call_count, 18)
            self.assertEqual(self.session.close.call_count, 2)

    def test_configured_combined_fails_closed_at_denied_comment_page(self):
        args = ("read", ARTICLE, "--online", "--use-settings", "--comments")
        with self.configured(self.response(status=403)), self.assertRaises(Problem) as caught:
            reader.execute(spec(*args), None)
        self.assertEqual(caught.exception.transport["requests"], {"roots": 1})
        self.assertEqual(caught.exception.args[0], "http_403")
        with self.configured(self.response(page([comment(1, 2)])), self.response(status=429)), \
             patch("public_reader.time.sleep"):
            out = reader.execute(spec(*args), None)
            self.assertEqual(out["body_status"], "not_requested")
            self.assertFalse(out["comments"]["complete"])
            self.assertEqual(out["comments"]["stop"]["code"], "http_429")
            self.assertEqual(out["transport"]["requests"], {"roots": 1, "replies": 1})
            with self.assertRaises(Problem) as caught:
                reader.execute(spec(*args, "--resume"), stream(out))
            self.assertEqual(caught.exception.args[0], "resume_blocked")
        self.assertEqual(self.session.get.call_count, 3)

    def test_configured_combined_success_checks_body_and_totals(self):
        args = ("read", ANSWER, "--online", "--use-settings", "--comments")
        for n, expected in ((1, "ok"), (3, "partial")):
            with self.configured(self.response(page([comment(1)])), self.response(dict(answer(), comment_count=n))), \
                 patch("public_reader.time.sleep"):
                out = reader.execute(spec(*args), None)
            self.assertEqual(out["body"]["id"], "456")
            self.assertEqual(out["status"], expected)
            self.assertEqual(out["comments"]["complete"], n == 1)
            self.assertEqual(out["transport"]["requests"], {"roots": 1, "body": 1})

    def test_configured_combined_rejects_mismatched_body_without_losing_discussion(self):
        with self.configured(self.response(page([comment(1)])), self.response(dict(article(), id=99))), \
             patch("public_reader.time.sleep"):
            out = reader.execute(spec("read", ARTICLE, "--online", "--use-settings", "--comments"), None)
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["code"], "identity_mismatch")
        self.assertNotIn("body", out)
        self.assertTrue(out["comments"]["complete"])

    def test_http_is_native_and_uses_no_login_or_browser(self):
        from zhihu_scraper.http import ZhihuHttpClient
        from public_reader import open_client
        with open_client() as client:
            self.assertIsInstance(client, ZhihuHttpClient)
        self.session.reset_mock()
        data = archive(137, 126)
        self.session.get.side_effect = [self.response(x) for x in [article(), *data["root_pages"], *data["reply_pages"]["1"]]]
        with patch("zhihu_scraper.http.ZhihuHttpClient._get", autospec=True,
                   side_effect=ZhihuHttpClient._get) as native, patch("public_reader.time.sleep"):
            out = reader.execute(spec("read", ARTICLE, "--online", "--comments"), None)
        self.assertEqual(native.call_count, 15)
        self.assertEqual(out["transport"]["client"], "zhihu_scraper.http.ZhihuHttpClient")
        self.assertFalse(out["transport"]["browser_used"])
        self.assertEqual(out["transport"]["requests"], {"body": 1, "roots": 7, "replies": 7})
        self.assertTrue(out["comments"]["complete"])
        self.assertEqual((out["comments"]["root_count"], out["comments"]["reply_count"]), (137, 126))
        self.assertEqual(self.session.get.call_args_list[0].args[0], "https://www.zhihu.com/api/v4/articles/123")
        for request in self.session.get.call_args_list:
            self.assertFalse(request.kwargs["allow_redirects"])
            self.assertFalse(request.kwargs.get("cookies"))
            self.assertNotIn("Authorization", request.kwargs["headers"])
        self.session.close.assert_called_once()

    def test_denials_do_not_trigger_browser_retries_or_html(self):
        for status in (301, 401, 403, 429, 503):
            self.session.reset_mock()
            self.session.get.side_effect = [self.response(status=status)]
            with self.subTest(status=status), self.assertRaises(Problem) as caught:
                reader.execute(spec("read", ARTICLE, "--comments", "--online"), None)
            if status != 301:
                self.assertEqual(caught.exception.args[0], f"http_{status}")
            self.assertEqual(caught.exception.transport["requests"], {"body": 1})
            self.assertNotIn("Cookie", caught.exception.args[1])
            self.session.get.assert_called_once()
            self.session.close.assert_called_once()

    def test_article_parameter_response_uses_native_html_extraction_only(self):
        text = '<script id="js-initialData" type="text/json">'+json.dumps({"articles": {"123": article()}})+'</script>'
        self.session.get.side_effect = [self.response({"error": {"code": 10003}}), self.response(text=text)]
        with patch("public_reader.time.sleep"):
            out = reader.execute(spec("read", ARTICLE, "--online"), None)
        self.assertEqual(self.session.get.call_args_list[1].args[0], ARTICLE)
        self.assertEqual(out["transport"]["requests"], {"body": 1, "article_html": 1})
        self.assertTrue(out["body"]["markdown"].endswith("结尾"))

    def test_native_comments_independent_of_article_and_partial_when_denied(self):
        self.session.get.side_effect = [self.response(page([comment(1,3)])), self.response(status=403)]
        with patch("public_reader.time.sleep"):
            result = reader.execute(spec("comments", ARTICLE, "--online"), None)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["comments"]["stop"]["code"], "http_403")
        self.assertEqual(result["comments"]["incomplete_threads"], ["1"])
        self.assertEqual(result["transport"]["requests"], {"roots": 1, "replies": 1})
        self.assertFalse(result["comments"]["complete"])

    def test_unexpected_400_never_returns_an_article(self):
        for data in (article(), {"error": {"code": 20001}}, None):
            self.session.get.reset_mock()
            self.session.get.side_effect = [self.response(data, status=400)]
            with self.assertRaises(Problem) as error:
                reader.execute(spec("read", ARTICLE, "--online"), None)
            self.assertEqual(error.exception.args[0], "http_400")
            self.session.get.assert_called_once()
        text = '<script id="js-initialData" type="text/json">'+json.dumps({"articles": {"123": article()}})+'</script>'
        self.session.get.side_effect = [self.response({"error": {"code": 10003}}, status=400), self.response(text=text)]
        with patch("public_reader.time.sleep"):
            out = reader.execute(spec("read", ARTICLE, "--online"), None)
        self.assertTrue(out["body"]["markdown"].endswith("结尾"))

    def test_native_question_and_answer_discussion_are_distinct(self):
        self.session.get.side_effect = [self.response({"id": 99, "title": "问题"}), self.response(page([answer()])),
                                        self.response(answer()), self.response(page([comment(7, 1)])),
                                        self.response(page([dict(comment(8), reply_to_comment_id=7)]))]
        with patch("public_reader.time.sleep"):
            question = reader.execute(spec("read", QUESTION, "--online"), None)
            item = question["answers"]["items"][0]
            out = reader.execute(spec("read", item["url"], "--comments", "--online"), None)
        self.assertEqual(question["transport"]["requests"], {"body": 1, "answers": 1})
        self.assertEqual(out["transport"]["requests"], {"body": 1, "roots": 1, "replies": 1})
        self.assertIn("/answers/456/root_comment?", self.session.get.call_args_list[3].args[0])
        self.assertEqual(out["comments"]["items"][0]["replies"]["items"][0]["reply_to_id"], "7")
        self.assertTrue(out["comments"]["complete"])

    def test_denial_after_body_keeps_body_and_reports_unread_comments(self):
        self.session.get.side_effect = [self.response(article()), self.response(status=403)]
        with patch("public_reader.time.sleep"):
            out = reader.execute(spec("read", ARTICLE, "--comments", "--online"), None)
        self.assertEqual(out["status"], "partial")
        self.assertTrue(out["body"]["markdown"].endswith("结尾"))
        self.assertEqual(out["comments"]["stop"]["code"], "http_403")
        self.assertFalse(out["comments"]["roots_complete"])
        self.assertEqual(out["transport"]["requests"], {"body": 1, "roots": 1})

    def imported(self, data, *args):
        return reader.execute(spec(*args, "--stdin"), stream(data))

    def test_readme_examples_distinguish_missing_replies_from_no_replies(self):
        examples = Path(__file__).resolve().parents[1] / "examples"
        for name, complete in (("complete", True), ("partial", False)):
            with self.subTest(example=name):
                args = spec("read", ARTICLE, "--comments", "--input", str(examples / (name + ".json")))
                result = reader.execute(args, None)
                rows = result["comments"]
                self.assertEqual(result["mode"], "imported")
                self.assertEqual(result["status"], "ok" if complete else "partial")
                self.assertEqual((rows["pages"], rows["root_count"]), (2, 2))
                self.assertTrue(rows["roots_complete"])
                self.assertEqual(rows["complete"], complete)
                self.assertEqual(rows["reply_count"], int(complete))
                if complete:
                    self.assertIn("坡道", rows["items"][0]["replies"]["items"][0]["markdown"])
                else:
                    self.assertEqual(rows["incomplete_threads"], ["1"])
                    self.assertEqual(rows["stop"]["code"], "missing_page")

    def test_body_not_cut_off_like_a_snippet(self):
        result = self.imported(article(), "read", ARTICLE)
        body = result["body"]
        self.assertTrue(body["markdown"].endswith("结尾"))
        self.assertIn("## 小节", body["markdown"])
        self.assertEqual(body["markdown"].count("正文"), 1600)
        self.assertIsNone(body["votes"])
        self.assertNotIn("comments", result)

    def test_invisible_text_login_and_membership_prompts_are_not_full_bodies(self):
        for fragment, code in (("<p>\u200b\ufeff</p>", "body_unavailable"),
                               ("<p>登录后阅读全文</p>", "restricted_body"),
                               ("<p>前面可见</p><p>开通盐选会员查看完整内容</p>", "restricted_body"),
                               ('<a href="https://www.zhihu.com/">登录知乎后查看全文</a>', "restricted_body")):
            with self.subTest(fragment=fragment), self.assertRaises(Problem) as err:
                self.imported(dict(article(), content=fragment), "read", ARTICLE)
            self.assertEqual(err.exception.args[0], code)
        text = "不少人会问，为什么这里需要登录后阅读全文？"
        full = self.imported(dict(answer(), content=text), "read", ANSWER)
        self.assertEqual(full["body"]["markdown"], text)

    def test_column_math_and_illustrations_remain_in_place(self):
        content = ('<p>之前<img src="https://www.zhihu.com/equation?tex=x%2By"/>之后</p>'
                   '<figure><img alt="配图" src="https://picx.zhimg.com/placeholder.png" /></figure>')
        self.session.get.side_effect = [self.response(page([dict(article(), content=content)]))]
        out = reader.execute(spec("read", ARTICLE, "--column", COLUMN, "--online"), None)
        self.assertIn("之前$x+y$之后", out["body"]["markdown"])
        self.assertIn("https://picx.zhimg.com/placeholder.png", out["body"]["markdown"])
        self.session.get.assert_called_once()

    def test_read_specific_answer_and_short_link(self):
        for url in (ANSWER, "https://www.zhihu.com/answer/456"):
            out = self.imported(answer(), "read", url)
            self.assertEqual(out["body"]["url"], ANSWER)
            self.assertEqual(out["body"]["question_url"], QUESTION)
        for bad in (dict(answer(), id=999), dict(answer(), question={"id": 101, "title": "另一问题"}),
                    dict(answer(), content="", excerpt="仅摘要"), dict(answer(), is_preview=True)):
            with self.assertRaises(Problem):
                self.imported(bad, "read", ANSWER)

    def test_real_renderer_roundtrip_with_comments(self):
        from zhihu_scraper.render import MarkdownRenderer, HtmlRenderer
        from zhihu_scraper.normalize import normalize_article
        from zhihu_scraper.comments import fetch_comment_thread
        from dataclasses import replace
        from types import SimpleNamespace
        fake = SimpleNamespace(get_json=lambda url: page([comment(1, 1)]) if "root_comment" in url else page([comment(2)]))
        thread = fetch_comment_thread(fake, target_kind="article", target_id="123")
        content = replace(normalize_article(article()), comments=thread)
        for renderer in (MarkdownRenderer(), HtmlRenderer()):
            text = renderer.render(content)
            imported = self.imported(text, "read", ARTICLE, "--comments")
            self.assertIn("结尾", imported["archive"]["markdown"])
            self.assertNotIn("第1条", imported["archive"]["markdown"])
            self.assertIn("第1条", imported["archive"]["comments_markdown"])
            self.assertIn("第2条", imported["archive"]["comments_markdown"])
            self.assertIsNone(imported["archive"]["comments_complete"])

    def test_html_initial_state_is_parsed_without_executing_scripts(self):
        raw = json.dumps({"initialState": {"entities": {"articles": {"123": article()}}}})
        html = '<html><script id="js-initialData" type="text/json">' + raw + '</script></html>'
        result = self.imported(html, "read", ARTICLE)
        self.assertEqual(result["body"]["title"], "测试标题")
        partial = self.imported(html, "read", ARTICLE, "--comments")
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(partial["body"]["id"], "123")

    def test_question_is_a_single_page_and_reports_unreadable_rows(self):
        q = {"body": {"id": 99, "title": "问题", "detail": "描述"},
             "answers": page([answer(), answer()], "/api/v4/questions/99/answers?offset=17")}
        out = self.imported(q, "read", QUESTION)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(len(out["answers"]["items"]), 1)
        self.assertEqual(out["answers"]["next_offset"], 17)
        q["answers"]["data"].append({"id": 123, "excerpt": "只有摘要"})
        out = self.imported(q, "read", QUESTION)
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["answers"]["unreadable_indices"], [2])

    def test_unbounded_root_and_reply_pagination(self):
        data = archive(137, 126)
        out = self.imported(data, "read", ARTICLE, "--comments")
        state = out["comments"]
        self.assertTrue(state["complete"])
        self.assertEqual((state["root_count"], state["reply_count"]), (137, 126))
        self.assertEqual((state["pages"], state["reply_pages"]), (7, 7))
        self.assertEqual(state["items"][0]["replies"]["items"][-1]["root_id"], "1")
        self.assertEqual(state["items"][0]["replies"]["items"][-1]["markdown"], "第625条")

    def test_dedup_and_separate_reply_threads(self):
        data = archive(2, 2)
        data["root_pages"] = [page([comment(1, 2)], ROOT + "?offset=1"), page([comment(1, 2), comment(2, 1)])]
        data["reply_pages"] = {"1": [page([comment(3)], SUB + "?offset=1"), page([comment(3), comment(4)])],
                               "2": [page([dict(comment(5), reply_to_comment_id=2)])]}
        a = self.imported(data, "comments", ARTICLE)
        self.assertNotIn("body", a)
        state = a["comments"]
        self.assertTrue(state["complete"])
        self.assertEqual((state["root_count"], state["reply_count"]), (2, 3))
        self.assertEqual(state["items"][1]["replies"]["items"][0]["reply_to_id"], "2")

    def test_zero_comments_and_missing_page_are_distinct(self):
        done = self.imported(archive(0, 0), "comments", ARTICLE)
        self.assertTrue(done["comments"]["complete"])
        data = archive(80, 25)
        data["root_pages"] = data["root_pages"][:1]
        out = self.imported(data, "comments", ARTICLE)
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["comments"]["root_count"], 20)
        self.assertEqual(out["comments"]["stop"]["code"], "missing_page")
        self.assertFalse(out["comments"]["roots_complete"])

    def test_stickers_missing_text_and_truncated_replies_keep_their_ids(self):
        data = archive(5, 3)
        roots = data["root_pages"][0]["data"]
        roots[0]["content"] = '<p>正文<img class="sticker" alt="赞"></p>'
        roots[1]["content"] = '<img class="sticker" />'
        roots[2]["content"] = '<img />'
        roots[3]["content"] = '<img src="https://pic.zhimg.com/abc.jpg">'
        roots[4].pop("content")
        children = data["reply_pages"]["1"][0]["data"]
        children[0]["content"] = '<p></p>'
        children[1]["is_truncated"] = True
        out = self.imported(data, "comments", ARTICLE)
        state = out["comments"]
        self.assertEqual(out["status"], "partial")
        self.assertTrue(state["roots_complete"])
        self.assertFalse(state["complete"])
        self.assertFalse(state["items"][0]["replies"]["complete"])
        self.assertEqual(state["unavailable_count"], 6)
        self.assertEqual(set(state["unavailable_ids"]), {"1", "2", "3", "5", "500", "501"})
        self.assertEqual(state["unique_count"], 8)
        self.assertEqual(state["count_mismatches"], [])
        self.assertEqual(state["items"][0]["markdown"], "正文〔表情贴纸 赞〕")
        self.assertEqual(state["items"][1]["markdown"], "〔表情贴纸〕")
        self.assertEqual(state["items"][2]["markdown"], "〔图片〕")
        self.assertIn("https://pic.zhimg.com/abc.jpg", state["items"][3]["markdown"])
        self.session.get.assert_not_called()

    def test_conflicting_ids_across_threads_cannot_claim_completeness(self):
        data = archive(2, 1)
        data["root_pages"][0]["data"][1]["child_comment_count"] = 2
        data["reply_pages"]["2"] = [page([comment(500), comment(1)])]
        out = self.imported(data, "comments", ARTICLE)
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["comments"]["unique_count"], 3)
        self.assertEqual(out["comments"]["conflicting_ids"], ["1", "500"])
        self.assertFalse(out["comments"]["complete"])

    def test_reply_count_discrepancy_is_reported_even_at_last_page(self):
        data = archive(70, 101)
        data["reply_pages"]["1"] = pages([comment(1000+i) for i in range(100)], SUB)
        state = self.imported(data, "comments", ARTICLE)["comments"]
        self.assertTrue(state["roots_complete"])
        self.assertFalse(state["complete"])
        self.assertEqual(state["count_mismatches"], ["1"])
        self.assertEqual(state["reply_count"], 100)

    def test_incomplete_body_claim_is_never_marked_complete(self):
        data = archive(2, 3)
        data["body"]["comment_count"] = 8
        out = self.imported(data, "read", ARTICLE, "--comments")
        self.assertEqual(out["status"], "partial")
        self.assertTrue(out["comments"]["reported_total_exceeds_read"])

    def test_cursor_no_progress_and_cross_thread(self):
        for urls, code in (([ROOT + "?offset=1", ROOT + "?offset=1"], "cursor_loop"),
                           ([ROOT + "?offset=1", ROOT + "?offset=2", ROOT + "?offset=3"], "no_progress"),
                           (["https://example.org" + ROOT + "?offset=5"], "invalid_cursor"),
                           ([SUB + "?offset=5"], "invalid_cursor")):
            data = {"url": ARTICLE, "root_pages": [page([comment(1)], link) for link in urls]}
            state = self.imported(dict(data, body=article()), "read", ARTICLE, "--comments")
            self.assertEqual(state["comments"]["stop"]["code"], code)
            self.assertFalse(state["comments"]["complete"])

    def test_online_mock_pagination_and_resume_from_interrupted_reply(self):
        data = archive(21, 45)
        s = spec("read", ARTICLE, "--comments", "--online", "--max-pages", "3")
        with patch.object(reader.PublicReader, "get_json", return_value=article()) as body, \
             patch.object(reader.PublicReader, "comment_page", side_effect=data["root_pages"] + data["reply_pages"]["1"]) as pages_read:
            first = reader.execute(s, None)
            self.assertEqual(first["status"], "partial")
            self.assertEqual(first["comments"]["stop"]["code"], "page_budget")
            self.assertEqual(first["comments"]["reply_count"], 20)
            second = reader.execute(spec("read", ARTICLE, "--comments", "--online", "--resume"), stream(first))
            self.assertEqual(second["status"], "ok")
            self.assertEqual(second["comments"]["reply_count"], 45)
            self.assertTrue(second["comments"]["complete"])
            self.assertEqual(body.call_count, 1)
            self.assertEqual(pages_read.call_count, 5)
            self.assertEqual(pages_read.call_args_list[3].args[1:], ("1", 1))
            with self.assertRaises(Problem):
                reader.execute(spec("read", ANSWER, "--comments", "--online", "--resume"), stream(first))

    def test_denial_mid_thread_does_not_trigger_fallback(self):
        with patch.object(reader.PublicReader, "comment_page", side_effect=[page([comment(1, 22)]),
                          Problem("http_403", "无访问权限。")]) as fetch:
            out = reader.execute(spec("comments", ARTICLE, "--online"), None)
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(out["comments"]["root_count"], 1)
            self.assertEqual(out["comments"]["incomplete_threads"], ["1"])
            self.assertEqual(out["comments"]["stop"]["code"], "http_403")
            self.assertFalse(out["comments"]["complete"])


    def test_paging_total_at_end_and_missing_next_are_conservative(self):
        data = archive(2, 3)
        data["root_pages"][0]["paging"]["totals"] = 9
        out = self.imported(data, "comments", ARTICLE)
        self.assertEqual(out["status"], "partial")
        self.assertTrue(out["comments"]["reported_total_exceeds_read"])
        data["root_pages"][0]["paging"] = {"is_end": False}
        out = self.imported(data, "comments", ARTICLE)
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["comments"]["root_count"], 2)
        self.assertEqual(out["comments"]["stop"]["code"], "invalid_page")

    def test_403_cannot_resume_or_retry(self):
        with patch.object(reader.PublicReader, "comment_page", side_effect=Problem("http_403", "无访问权限。")) as fetch:
            with self.assertRaises(Problem) as blocked:
                reader.execute(spec("comments", ARTICLE, "--online"), None)
            self.assertEqual(blocked.exception.args[0], "http_403")
            self.assertEqual(fetch.call_count, 1)
        with patch.object(reader.PublicReader, "comment_page", side_effect=[page([comment(1, 2)]),
                          Problem("http_403", "无访问权限。")]) as fetch:
            out = reader.execute(spec("comments", ARTICLE, "--online"), None)
            with self.assertRaises(Problem) as caught:
                reader.execute(spec("comments", ARTICLE, "--online", "--resume"), stream(out))
            self.assertEqual(caught.exception.args[0], "resume_blocked")
            self.assertEqual(fetch.call_count, 2)

    def test_previous_stale_mismatch_cleared_on_resume(self):
        data = archive(21, 35)
        body = dict(article(), comment_count=56)
        with patch.object(reader.PublicReader, "get_json", return_value=body), \
             patch.object(reader.PublicReader, "comment_page", side_effect=data["root_pages"] + data["reply_pages"]["1"]):
            partial = reader.execute(spec("read", ARTICLE, "--comments", "--online", "--max-pages", "1"), None)
            self.assertTrue(partial["comments"]["reported_total_exceeds_read"])
            out = reader.execute(spec("read", ARTICLE, "--comments", "--online", "--resume"), stream(partial))
        self.assertTrue(out["comments"]["complete"])
        self.assertNotIn("reported_total_exceeds_read", out["comments"])

    def test_saved_json_and_bounded_views_end_to_end(self):
        import tempfile
        from local_result import view
        # Only fake text is written. The disposable directory stays inside the skill project.
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent) as d:
            source = Path(d) / "演示 输入.json"
            output = Path(d) / "处理结果 (1).json"
            source.write_text(json.dumps(archive(137, 126), ensure_ascii=False), encoding="utf-8")
            request = spec("read", ARTICLE, "--comments", "--input", str(source), "--output", str(output))
            receipt = reader.execute(request, None)
            self.assertNotIn("items", receipt["comments"])
            self.assertEqual(receipt["comments"]["reply_count"], 126)
            with self.assertRaises(Problem):
                reader.execute(request, None)
            self.assertEqual(receipt["output"], str(output))
            def inspect(*args):
                return view(zhihu.parse(["view", str(output), *args]))
            self.assertEqual(inspect()["title"], "测试标题")
            self.assertEqual(inspect("--part", "body", "--limit", "200")["next_offset"], 200)
            rows = []
            offset = 0
            while offset is not None:
                result = inspect("--part", "comments", "--limit", "31", "--offset", str(offset))
                self.assertTrue(result["comments_complete"])
                rows.extend(result["items"])
                offset = result["next_offset"]
            self.assertEqual(len(rows), 263)
            self.assertEqual(len({row["id"] for row in rows}), 263)
            self.assertEqual(rows[126]["root_id"], "1")
            self.assertEqual(rows[127]["id"], "2")
            self.assertEqual(rows[-1]["id"], "137")
            self.assertEqual(rows[-1]["level"], 1)

    def test_question_access_failure_preserves_question(self):
        with patch.object(reader.PublicReader, "get_json", side_effect=[{"id": 99, "title": "问题"},
                                                                       Problem("http_403", "无访问权限。")]):
            out = reader.execute(spec("read", QUESTION, "--online"), None)
            self.assertEqual(out["body"]["id"], "99")
            self.assertEqual(out["status"], "partial")
            self.assertNotIn("answers", out)


if __name__ == "__main__":
    unittest.main()

