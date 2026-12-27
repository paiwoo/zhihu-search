"""Read-only Zhihu retrieval for agents. No network unless --online is selected."""

import argparse
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urlencode

from results import Problem, check_response, identify, normalize, number


SORTS = {"relevance": None, "votes": "VoteUpCount:desc", "comments": "CommentCount:desc",
         "newest": "CreateTime:desc", "updated": "EditTime:desc"}
HOST = "developer.zhihu.com"
MAX_BYTES = 4 * 1024 * 1024


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Problem("invalid_arguments", "参数不符合要求，请运行对应命令的 -h 查看用法。")


def parse(argv):
    parser = Parser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser("search", allow_abbrev=False, help="按关键词检索知乎内容")
    search.add_argument("query")
    search.add_argument("--kind", choices=["all", "question", "answer", "article"], default="all")
    search.add_argument("--sort", choices=SORTS, default="relevance")
    search.add_argument("--require", action="append", default=[], help="在标题或摘要中核对关键词，可重复")
    answers = commands.add_parser("answers", allow_abbrev=False, help="列出一个问题的回答摘要")
    answers.add_argument("url", help="知乎问题或回答原链")
    answers.add_argument("--offset", type=int, default=0)
    for cmd, maximum in ((search, 10), (answers, 50)):
        cmd.add_argument("--limit", type=int, default=5, help=f"1 到 {maximum}，默认 5")
        source = cmd.add_mutually_exclusive_group()
        source.add_argument("--stdin", action="store_true", help="读取标准输入 JSON，不联网")
        source.add_argument("--online", action="store_true", help="获准后查询知乎开放平台一次，先查额度")
    view = commands.add_parser("view", allow_abbrev=False, help="分段查看已保存的结果，全程离线")
    view.add_argument("file", help="本 Skill 保存的 JSON 文件")
    view.add_argument("--part", choices=("summary", "body", "answers", "comments"), default="summary")
    view.add_argument("--offset", type=int, default=0)
    view.add_argument("--limit", type=int, help="正文按字符计，回答和评论按条计")
    read = commands.add_parser("read", allow_abbrev=False, help="读取文章、指定回答或问题下的一页回答正文")
    read.add_argument("--comments", action="store_true", help="同时读一级评论和楼中楼。使用 --use-settings 时先读评论，正文受阻仍保留评论")
    column = read.add_mutually_exclusive_group()
    column.add_argument("--column", help="文章所属的知乎专栏原链，按文章 ID 在该专栏中精确查找")
    column.add_argument("--column-from", help="从同篇文章的原工具归档或 Skill 在线结果中识别所属专栏，仅取来源")
    read.add_argument("--column-pages", type=int, help="查找指定文章的专栏页数上限，默认 5 页，每页 20 条")
    read.add_argument("--limit", type=int, help="只对问题链接有效，每页 1 到 20 个回答，默认 5")
    read.add_argument("--offset", type=int, help="问题回答起点，默认 0")
    comments = commands.add_parser("comments", allow_abbrev=False, help="只读文章或回答的评论与楼中楼")
    for cmd in (read, comments):
        cmd.add_argument("url", help="知乎 HTTPS 内容原链")
        source = cmd.add_mutually_exclusive_group()
        source.add_argument("--online", action="store_true", help="只读，默认匿名，遇到拒绝访问或限流即停")
        source.add_argument("--stdin", action="store_true", help="从标准输入读取已有归档或 JSON，全程离线")
        cmd.add_argument("--use-settings", action="store_true",
                         help="仅配合 --online，显式选用宿主已授权的 zhihu-scraper 配置")
        cmd.add_argument("--input", help="读取本地归档、HTML、分页 JSON 或上次的续读文件")
        cmd.add_argument("--output", help="将完整结果写入指定的新 JSON 文件，终端只返回摘要")
        cmd.add_argument("--resume", action="store_true", help="从 --input 或标准输入接收上次未完成结果，配合 --online 使用")
        cmd.add_argument("--max-pages", type=int, help="本次主动暂停的评论页数，默认翻至末页")
    return parser.parse_args(argv)


def plan(args):
    if args.command == "search":
        query = " ".join(args.query.split())
        if not query or not 1 <= args.limit <= 10 or any(not s.strip() for s in args.require):
            raise Problem("invalid_arguments", "关键词不能为空，检索条数需在 1 到 10 之间。")
        params = {"Query": query, "Count": 10 if args.kind != "all" or args.require else args.limit}
        if SORTS[args.sort]:
            params["SortBy"] = SORTS[args.sort]
        searches = []
        if args.kind != "article":
            searches.append(f"site:www.zhihu.com/question/ {query}")
        if args.kind in ("all", "article"):
            searches.append(f"site:zhuanlan.zhihu.com/p/ {query}")
        return "zhihu_search", params, searches, {"limit": args.limit, "kind": args.kind,
                                                  "required": args.require}

    ref = identify(args.url)
    if not ref or not ref[2]:
        raise Problem("invalid_url", "请使用知乎问题或回答的 HTTPS 原文链接。")
    if not (0 <= args.offset < 2**63 and 1 <= args.limit <= 50):
        raise Problem("invalid_arguments", "偏移需为非负整数，回答条数需在 1 到 50 之间。")
    question = ref[2]
    params = {"QuestionUrl": f"https://www.zhihu.com/question/{question}",
              "Offset": args.offset, "Limit": args.limit}
    searches = [f"site:www.zhihu.com/question/{question}/answer/"]
    return "question_answers", params, searches, {"limit": args.limit, "question": question, "offset": args.offset}


def read_json(stream):
    raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise Problem("too_large", "响应超过 4 MiB，请缩小检索范围。")
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise Problem("invalid_json", "需要 UTF-8 编码的 JSON 数据。") from None


def get_json(route, params, secret):
    # HTTPSConnection does not follow redirects or load cookies and credentials.
    conn = http.client.HTTPSConnection(HOST, timeout=12)
    headers = {"Authorization": f"Bearer {secret}", "Content-Type": "application/json",
               "X-Request-Timestamp": str(int(time.time()))}
    try:
        conn.request("GET", "/api/v1/" + route + "?" + urlencode(params), headers=headers)
        response = conn.getresponse()
        if response.status != 200:
            raise Problem("http_error", f"知乎服务返回 HTTP {response.status}，已停止。")
        return read_json(response)
    except (OSError, http.client.HTTPException, ValueError):
        raise Problem("network_error", "连接或读取失败，未重试。") from None
    finally:
        conn.close()


def fetch(endpoint, params):
    secret = os.environ.get("ZHIHU_ACCESS_SECRET", "")
    if not secret or not secret.isascii() or not secret.isprintable() or " " in secret:
        raise Problem("auth_required", "缺少可用的本机知乎授权。请勿在对话中发送密钥。")
    group = {"zhihu_search": "zhihu_search", "question_answers": "question_discovery"}[endpoint]
    data = check_response(get_json("quota", {"APIIDs": group}, secret))
    rows = [r for r in data if isinstance(r, dict) and r.get("APIID") == group] if isinstance(data, list) else []
    if len(rows) != 1:
        raise Problem("quota_unknown", "无法确认对应的限免额度，未发起检索。")
    total, used, left = (number(rows[0].get(k)) for k in ("TotalQuota", "TotalUsed", "RemainingQuota"))
    if None in (total, used, left) or left != max(0, total - used):
        raise Problem("quota_unknown", "额度返回不完整或不一致，未发起检索。")
    if left <= 1:
        raise Problem("quota_low", "限免余量不足，保留最后一次，未发起检索。")
    return get_json("content/" + endpoint, params, secret)


def reader(args, stdin):
    # Keep search usable in the host Python. Only the reader needs the existing scraper environment.
    from reader import execute, request_spec
    spec = request_spec(args)
    if spec["mode"] == "plan":
        return {"status": "plan", "searched": False, **spec}
    interpreter = Path(os.environ.get("ZHIHU_SCRAPER_PYTHON") or sys.executable)
    if not interpreter.is_absolute() or not interpreter.is_file() or interpreter == Path(sys.executable):
        return execute(spec, stdin)
    path = Path(__file__).resolve().with_name("reader.py")
    try:
        child = subprocess.run([str(interpreter), "-I", "-B", "-X", "utf8", str(path), json.dumps(spec)],
                               stdin=stdin if args.stdin or (args.resume and not args.input) else subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        result = json.loads(child.stdout)
        if child.returncode != 0 or not isinstance(result, dict):
            raise ValueError
    except (OSError, ValueError, KeyboardInterrupt):
        raise Problem("reader_failed", "正文读取器中断或无法启动，请检查本机 zhihu-scraper 环境。") from None
    if result.get("status") == "error":
        raise Problem(result["code"], result["message"], transport=result.get("transport"))
    return result


def run(argv, stdin):
    args = parse(argv)
    if args.command == "view":
        from local_result import view
        return view(args)
    if args.command in ("read", "comments"):
        return reader(args, stdin)
    endpoint, params, searches, filters = plan(args)
    if not args.online and not args.stdin:
        return {"status": "plan", "searched": False, "web_queries": searches,
                "api": endpoint, "params": params, "filters": filters}
    payload = fetch(endpoint, params) if args.online else read_json(stdin)
    if args.online and isinstance(payload, list):
        raise Problem("invalid_response", "知乎服务返回格式异常。")
    result = normalize(payload, **filters)
    result["mode"] = "online" if args.online else "imported"
    return result


def main():
    try:
        output = run(sys.argv[1:], sys.stdin.buffer)
        status = 3 if output.get("status") == "partial" else 0
    except Problem as problem:
        output = problem.as_json()
        status = 2
    sys.stdout.buffer.write((json.dumps(output, ensure_ascii=False) + "\n").encode("utf-8", "backslashreplace"))
    return status


if __name__ == "__main__":
    sys.exit(main())
