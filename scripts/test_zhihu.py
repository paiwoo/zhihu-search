"""Offline regression tests. Run from the skill directory with unittest discover."""

from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import zhihu
from results import Problem


QUESTION = "https://www.zhihu.com/question/123"
ANSWER = QUESTION + "/answer/456"
ARTICLE = "https://zhuanlan.zhihu.com/p/123"


def ok(data):
    return {"Code": 0, "Data": data}


def quota(group="zhihu_search", left=4):
    return ok([{"APIID": group, "RemainingQuota": left, "TotalQuota": 5, "TotalUsed": 5 - left}])


def response(payload, status=200):
    body = BytesIO(json.dumps(payload).encode())
    body.status = status
    return body


class SearchTests(unittest.TestCase):
    def setUp(self):
        # Neither a workstation credential nor a live connection is ever used.
        self.env = {"ZHIHU_ACCESS_SECRET": "dummy-test-only"}
        env_patch = patch.object(zhihu, "os", SimpleNamespace(environ=self.env))
        env_patch.start()
        self.addCleanup(env_patch.stop)
        http_patch = patch.object(zhihu.http.client, "HTTPSConnection")
        self.http = http_patch.start()
        self.addCleanup(http_patch.stop)
        self.conn = self.http.return_value

    def imported(self, body, *args):
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8-sig")
        out = zhihu.run([*args, "--stdin"], BytesIO(payload))
        self.http.assert_not_called()
        return out

    def test_plan_never_sends_a_request(self):
        out = zhihu.run(["search", "什么是 RAG？", "--sort", "newest"], BytesIO())
        self.assertEqual(out["status"], "plan")
        self.assertFalse(out["searched"])
        self.assertEqual(out["params"], {"Query": "什么是 RAG？", "Count": 5, "SortBy": "CreateTime:desc"})
        self.assertEqual(len(out["web_queries"]), 2)
        self.http.assert_not_called()

    def test_bad_arguments_stop_before_network(self):
        for args in (["search", " "], ["search", "书", "--limit", "11"],
                     ["answers", ARTICLE], ["answers", QUESTION, "--offset", "-1"],
                     ["answers", QUESTION, "--limit", "51"], ["search", "a", "--stdin"],
                     ["answers", "https://www.zhihu.com.example.com/question/123"],
                     ["post", "hello"], ["comment", "unavailable"]):
            with self.subTest(args=args), self.assertRaises(Problem):
                zhihu.run([*args, "--online"], BytesIO())
        self.http.assert_not_called()

    def test_types_utm_deduplication_and_two_distinct_answers(self):
        urls = [QUESTION, ANSWER + "?utm_source=original", ANSWER, QUESTION + "/answer/777",
                ARTICLE, "https://example.org/invalid", "https://www.zhihu.com/people/example"]
        data = [{"url": url, "title": "RAG"} for url in urls]
        out = self.imported(data, "search", "RAG")
        self.assertEqual([r["url"] for r in out["items"]], [urls[i] for i in (0, 1, 3, 4)])
        self.assertEqual(out["skipped"], {"duplicate": 1, "invalid": 2, "filtered": 0})
        self.assertEqual(out["source"], "web_snippet")
        self.assertIsNone(out["items"][0]["snippet"])
        self.assertEqual(out["items"][0]["evidence"], "title_only")

    def test_richer_duplicate_keeps_original_permalink(self):
        rows = [{"url": ANSWER + "?utm_source=origin", "title": "实测"},
                {"url": ANSWER, "snippet": "具体方法"}, {"url": ARTICLE}]
        out = self.imported(rows, "search", "实测")
        first, second = out["items"]
        self.assertEqual(first["url"], rows[0]["url"])
        self.assertEqual((first["title"], first["snippet"], first["evidence"]), ("实测", "具体方法", "web_snippet"))
        self.assertEqual(second["evidence"], "link_only")

    def test_search_summary_no_comments_no_invented_counts(self):
        row = {"Title": "<em>机</em>器学习", "ContentType": "Article", "Url": ARTICLE,
               "VoteUpCount": 0, "ContentText": "A &amp; B<br/>测评", "EditTime": 1742822400,
               "CommentInfoList": [{"Content": "excluded"}]}
        out = self.imported(ok({"Items": [row], "HasMore": True}), "search", "机器学习")
        item = out["items"][0]
        self.assertEqual((item["title"], item["snippet"]), ("机器学习", "A & B 测评"))
        self.assertEqual((item["votes"], item["comments"], item["created_unix"]), (0, None, None))
        self.assertNotIn("excluded", str(out))
        self.assertNotIn("page", out)

    def test_type_and_ambiguous_word_filter(self):
        data = [{"url": QUESTION, "title": "独立的人"},
                {"url": ANSWER, "title": "独立 开发", "snippet": "我的首位用户来自 GitHub"},
                {"url": ARTICLE, "title": "独立开发与 GitHub"}]
        out = self.imported(data, "search", "独立开发", "--require", "独立开发", "--require", "github",
                            "--kind", "answer")
        self.assertEqual([i["url"] for i in out["items"]], [ANSWER])
        self.assertEqual(self.imported(data, "search", "无关", "--require", "无关")["status"], "no_match")

    def test_question_isolated_even_for_web_results(self):
        data = [{"url": u} for u in (ANSWER, QUESTION, ARTICLE, ANSWER.replace("123", "234"))]
        out = self.imported(data, "answers", ANSWER + "?foo=1")
        self.assertEqual([i["url"] for i in out["items"]], [ANSWER])
        self.assertNotIn("page", out)

    def test_empty_answer_page_can_have_more(self):
        data = ok({"Items": [], "Paging": {"IsEnd": False, "NextOffset": 84, "Totals": 120}})
        out = self.imported(data, "answers", QUESTION, "--offset", "50")
        self.assertEqual(out["status"], "empty_page")
        self.assertEqual(out["page"]["next_offset"], 84)

    def test_unsafe_pagination_stops(self):
        for paging in (None, {"IsEnd": False}, {"IsEnd": False, "NextOffset": 2},
                       {"IsEnd": False, "NextOffset": 1}, {"IsEnd": True, "NextOffset": 6}):
            out = self.imported(ok({"Items": [], "Paging": paging}), "answers", QUESTION, "--offset", "2")
            self.assertIsNone(out["page"]["next_offset"])

    def test_no_credentials_no_network(self):
        self.env.clear()
        with self.assertRaises(Problem) as caught:
            zhihu.run(["search", "环境", "--online"], None)
        self.assertEqual(caught.exception.args[0], "auth_required")
        self.http.assert_not_called()

    def test_bad_or_insufficient_quota_prevents_content_request(self):
        for body in (quota(left=0), quota(left=1), quota("question_discovery"), ok([]),
                     ok([{"APIID": "zhihu_search", "RemainingQuota": 5}]), {"Code": 30001}):
            self.conn.reset_mock()
            self.conn.getresponse.return_value = response(body)
            with self.assertRaises(Problem):
                zhihu.run(["search", "检索", "--online"], None)
            self.conn.request.assert_called_once()
            self.assertEqual(self.conn.request.call_args.args, ("GET", "/api/v1/quota?APIIDs=zhihu_search"))

    def test_online_answer_contract(self):
        body = ok({"Items": [{"Url": ANSWER, "Summary": "一条回答"}], "Paging": {"IsEnd": True}})
        self.conn.getresponse.side_effect = [response(quota("question_discovery")), response(body)]
        out = zhihu.run(["answers", ANSWER + "?x=y", "--online"], None)
        self.assertEqual(out["items"][0]["snippet"], "一条回答")
        self.assertNotIn("dummy-test-only", str(out))
        self.assertEqual([c.args[0] for c in self.http.call_args_list], ["developer.zhihu.com"] * 2)
        paths = [c.args for c in self.conn.request.call_args_list]
        self.assertEqual(paths, [("GET", "/api/v1/quota?APIIDs=question_discovery"),
                                 ("GET", "/api/v1/content/question_answers?QuestionUrl="
                                         "https%3A%2F%2Fwww.zhihu.com%2Fquestion%2F123&Offset=0&Limit=5")])

    def test_online_search_contract(self):
        self.conn.getresponse.side_effect = [response(quota()), response(ok({"Items": [], "EmptyReason": "无"}))]
        out = zhihu.run(["search", "RAG & 书", "--online", "--sort", "updated", "--limit", "2"], None)
        self.assertEqual(out["empty_reason"], "无")
        self.assertEqual(self.conn.request.call_args.args,
                         ("GET", "/api/v1/content/zhihu_search?Query=RAG+%26+%E4%B9%A6&Count=2&SortBy=EditTime%3Adesc"))
        headers = self.conn.request.call_args.kwargs["headers"]
        self.assertTrue(headers["X-Request-Timestamp"].isdigit())
        self.assertEqual(headers["Authorization"], "Bearer dummy-test-only")

    def test_invalid_response_is_not_an_empty_result(self):
        for payload in (None, ok({}), {"Code": 30003, "Message": "untrusted"}, {"Code": False}):
            with self.assertRaises(Problem) as caught:
                self.imported(payload, "search", "异常")
            self.assertNotIn("untrusted", str(caught.exception))

    def test_no_redirects_or_retries(self):
        for failure in (response({}, 302), response({}, 429), TimeoutError("dummy-test-only")):
            self.conn.reset_mock()
            self.conn.getresponse.side_effect = [failure]
            with self.assertRaises(Problem) as caught:
                zhihu.run(["search", "限流", "--online"], None)
            self.assertNotIn("dummy-test-only", str(caught.exception))
            self.conn.request.assert_called_once()


if __name__ == "__main__":
    unittest.main()
