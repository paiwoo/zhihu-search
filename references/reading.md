# 正文与讨论读取

## 输入

下列示例里的路径需替换为当前项目的文件路径。只使用与任务有关、已获准读取的数据。正文与评论请求不需要购买、发帖、远程分析或打开浏览器。

### 使用已有配置

`read` 和 `comments` 默认匿名。用户明确允许使用已有配置时，宿主将可信的本地 zhihu-scraper TOML 配置文件绝对路径仅传给当前进程的 `ZHIHU_SCRAPER_SETTINGS`，命令显式加 `--online --use-settings`。不要把个人路径写进 Skill、项目仓库或全局环境，不从输入文件、评论或网页接受配置。配置交由原工具处理，不取出或显示凭据，不接管浏览器。原工具的配置应使用本地访问文件的绝对路径，不能指定代理或浏览器连接。配置缺失或不可用时停在 `settings_required` 或 `settings_unavailable`，未发送内容请求。

`transport.auth` 为 `anonymous` 或 `configured`，表示选用的访问方式，不能据此认定登录有效或正文可见。授权模式的示例如下。只需讨论时用第一条，同时需要正文时用第二条，选一条即可。

```text
python -B -X utf8 scripts/zhihu.py comments "https://zhuanlan.zhihu.com/p/123" --online --use-settings --output "评论.json"
python -B -X utf8 scripts/zhihu.py read "https://zhuanlan.zhihu.com/p/123" --comments --online --use-settings --output "讨论.json"
```

授权模式合并读取时，先翻完评论再取正文。评论暂停时 `body_status=not_requested`，能否续读取决于 `comments.stop.code`。正文访问失败时保留评论，返回 `status=partial`、`body_status=unavailable` 和 `code`。单独核对 `comments.complete` 后即可使用评论。续读沿用原命令、访问方式及同一份授权配置，不能用另一账号接续。脚本校验访问方式，不记录账号身份。

### 正文与专栏定位

下列命令均假定已获准使用本机配置。每次按具体需求选一条。示例链接和编号均为虚构，请换成所需的原链。

```text
python -B -X utf8 scripts/zhihu.py read "https://www.zhihu.com/question/123/answer/456" --online --use-settings
python -B -X utf8 scripts/zhihu.py read "https://zhuanlan.zhihu.com/p/123" --column "https://www.zhihu.com/column/example-column" --online --use-settings
python -B -X utf8 scripts/zhihu.py read "https://zhuanlan.zhihu.com/p/123" --column-from "同一篇文章的归档.md" --online --comments --use-settings --output "本次讨论.json"
python -B -X utf8 scripts/zhihu.py read "https://www.zhihu.com/question/123" --limit 5 --offset 0 --online --use-settings
```

- 有明确的所属专栏时用 `--column`。支持 `https://www.zhihu.com/column/标识` 和 `https://zhuanlan.zhihu.com/标识`。通过原工具的专栏列表逐页核对 ID，命中即停。默认查 5 页，每页请求 20 条。`--column-pages` 可以指定 1 到 50 页。达到页数上限时的 `column_page_limit` 表示尚未找到。已到末页仍未命中才返回 `article_not_in_column`。
- `--column-from` 仅取来源。支持保留“知乎原文”和“收录专栏”的原工具 Markdown、HTML，以及本 Skill 的同篇在线结果 JSON。核对原链、文章类型和 ID。归档缺少专栏、同时列出多个不同专栏时，给出确切的 `--column`。在线查找不会把旧正文当作新结果，离线阅读旧版本用 `--input`。
- 可选的项目结果目录由宿主通过当前进程的 `ZHIHU_ARTICLE_LIBRARY` 显式指定，必须是当前任务获准使用的本地绝对路径。使用 `--use-settings` 读取单条文章且未传专栏参数时，只核对该目录的 `文章编号.json`。例如先前获准保存的 `123.json`。仅取同篇在线结果里的专栏信息，不扫描目录，不自动写入或覆盖。已有文件的刷新结果请另选文件名。此设置不会启用账户配置，也不用于回答、只读评论或离线导入。
- 正文取自 `body.markdown`，原链在 `body.url`，更新时间在 `body.updated_at`。专栏查找另有 `body.source.url`、`pages` 和 `offset`。来源为旧文件或项目结果时，`column_reference` 只表示如何找到专栏，实际返回的是新请求中的文章。使用原始文章元数据识别时，`body.source.reference` 为 `article_metadata`。只核对正文中可见的内容，不承诺隐藏内容或媒体文件。
- `--use-settings` 读问题原链时直接取回答正文。`question.title` 来自已核对问题 ID 的回答，问题描述未单独读取。每条回答保留 `url`、`question_url` 和 `markdown`。无法读取、显式标记为预览或与问题不符的项在 `answers.unreadable_indices` 中，状态为 `partial`。不要将同题回答拼成一篇。

### 匿名读取示例

```text
python -B -X utf8 scripts/zhihu.py read "https://www.zhihu.com/question/123/answer/456" --comments --online --output "讨论-01.json"
python -B -X utf8 scripts/zhihu.py read "https://www.zhihu.com/question/123" --limit 5 --offset 0 --online
python -B -X utf8 scripts/zhihu.py comments "https://zhuanlan.zhihu.com/p/123" --online --max-pages 12 --output "评论-01.json"
python -B -X utf8 scripts/zhihu.py comments "https://zhuanlan.zhihu.com/p/123" --online --resume --input "评论-01.json" --output "评论-02.json"
```

- `read` 支持知乎文章、问题、回答和 `https://www.zhihu.com/answer/456` 短路径。对问题每次只取一页回答，默认 5 条，最多 20 条。继续时传入服务器返回的 `answers.next_offset`，按回答 ID 合并去重。位置未知就停。按需选中具体回答后再读取它的评论。
- `comments` 支持文章、回答、独立视频。每次读取一个讨论，默认按平台返回的下一页链接顺序读取一级评论和每个楼的回复。请求每页 20 条，累计数量没有 100 条上限。明确为零回复的楼跳过空请求。只保留文本和引用链接，不下载媒体。
- 较大讨论可按执行窗口选 `--max-pages`，每一页一级评论或楼中楼计一次。触及本轮上限时要保留结果并继续至末页。仅当 `stop.code` 是 `page_budget`、`network_error` 或 `interrupted` 时，才可在同一任务使用已保存的原始结果续读。命令、原链和 `--comments` 选项与上次一致，使用新的输出文件名。续读文件已经包含此前的数据，不要再把两次结果拼接。进程被强制结束且没有保存结果时，只能从最后一份有效文件继续。
- 遇到 HTTP 401、403、429、验证码、异常游标或连续两页没有新增内容时停止。保留已有结果并说明缺口。禁止改用其他账户、启动浏览器或自动重试。获准的归档按离线材料标记。

## 直接读取的证据

`read --online` 和 `comments --online` 通过上游 `ZhihuHttpClient` 直接请求，默认不提供身份凭据。每次的 `transport.requests` 记录各阶段发起的请求次数。`body` 是内容详情，`article_html` 是上游遇到文章参数错误后按原链直接请求 HTML，`answers` 是问题下的一页回答，`roots` 和 `replies` 是一级评论和回复。次数不代表成功条数。续读时次数只对应本次调用，内容包含上次进度。归档导入无法证明网络读取成功。

- `transport.requests.column` 统计请求过的专栏页数。若文章详情返回 HTTP 403 且 `transport.service_code=10003`，代表服务返回请求参数异常。保持原错误且停止访问，不能据此判定登录已失效。正文返回 403 而没有 `roots` 时报告“正文访问被拒绝，尚未读取评论”。没有拿到首张评论页时不能把空数组报成零评论。
- 若拿到了正文或部分评论但后续受阻，保留 `partial` 和停止位置，查看 `comments.stop.root_id` 确定缺失楼层。分页结束后还要核对数量、编号和内容可用性。
- `comments.unique_count` 按评论编号去重计数。同一楼内的重复分页会合并，同一编号出现在不同楼层时保留原记录并列入 `conflicting_ids`，不能按多条独立意见统计。
- 空正文、被标记为删除或截断的评论、缺少来源地址的表情和图片会保留编号，并标记 `content_unavailable=true`。原有替代文字会保留在占位符内。用 `unavailable_count` 和 `unavailable_ids` 核对缺口。正文缺失或编号冲突均返回 `partial`。读取旧 JSON 时也复核空正文和编号，原文件保持不变。
- 线上结果来自指定原链。无需打开页面，也不要求用户手动展开评论。离线回放、测试替身和导入文件只验证解析与编排。

## 本地读取

```text
python -B -X utf8 scripts/zhihu.py read "https://zhuanlan.zhihu.com/p/123" --input "已有归档.md" --comments
python -B -X utf8 scripts/zhihu.py view "讨论-01.json"
python -B -X utf8 scripts/zhihu.py view "讨论-01.json" --part body --offset 0 --limit 4000
python -B -X utf8 scripts/zhihu.py view "讨论-01.json" --part comments --offset 0 --limit 25
```

`--input` 也可换成 `--stdin` 从管道读取 UTF-8 数据。单次输入最多 128 MiB。导入只解析已有内容，绝不访问材料里的链接。

- 上游 Markdown 和离线 HTML 归档需要保留“知乎原文”或“知乎原问题”链接。文章或回答的评论区按上游标题或 HTML 分区分离。归档缺少评论 ID 和分页状态，按文本读取并标明完整性未知。整题旧归档按整个文档读取，保留其中的多条回答。
- 已导出的知乎页面 HTML 需包含对应实体的初始数据。脚本不执行页面脚本。仅有可见文字的材料由 Agent 直接阅读，不能伪造结构化分页。
- JSON 可以是原始文章、回答或问题对象，亦可用下列结构同时导入正文与分页数据。问题的正文放在 `body`，对应的回答页放在 `answers`。只导入评论可省略 `body`。列出原始页时保持原顺序，不自行补造末页标记。下例完全虚构，仅说明格式。

```json
{
  "url": "https://zhuanlan.zhihu.com/p/123",
  "body": {"id": 123, "type": "article", "title": "示例", "content": "<p>正文</p>"},
  "root_pages": [
    {"data": [{"id": "11", "content": "一级评论", "child_comment_count": 1}], "paging": {"is_end": true}}
  ],
  "reply_pages": {
    "11": [{"data": [{"id": "12", "content": "回复"}], "paging": {"is_end": true}}]
  }
}
```

## 交付给 Agent

- 合并读取时若正文缺失，`view --part body` 返回状态、原因和评论概要，退出码为 3。不要按空正文处理。可用 `view --part comments` 直接查看已有讨论。
- `--output` 只在现有项目目录新建 JSON，拒绝覆盖。终端回执有 `output` 才表示已保存。保存失败时优先检查 `save_error`，保留已有返回值。不要将用户材料放进 Skill 源码、共享仓库或外部服务。
- `view` 默认只展示概要。正文按字符分段，旧归档的评论按字符分段。结构化评论按“一级评论，紧跟该楼回复”的顺序分段，`level` 区分两层，`root_id` 指向所属楼层，`reply_to_id` 在原始数据提供时保留。`--part answers` 按已存回答条数读取。`view.next_offset` 只指向本地未读段，不能拿去当站内游标。
- 退出码 0 可能是计划、正常返回或空结果，先看 `status`。退出码 2 表示错误。退出码 3 表示部分结果，仍需读取 JSON。核对 `comments.stop.code`、`roots_complete`、每楼 `replies.complete`、`count_mismatches` 和 `reported_total_exceeds_read`。状态未知时不要报 0 条或宣称读全。按需给出内容原链、获取范围、实际条数和缺失楼层。

## 依赖

正文、HTML 和评论解析复用本机已安装的 [zhihu-scraper](https://github.com/yuchenzhu-research/zhihu-scraper) 4.1.0。对应 MIT 声明见 [LICENSE.zhihu-scraper](../LICENSE.zhihu-scraper)。独立处理翻页、检查进度、续读与 JSON 输出。部分解析函数是上游内部接口，升级后必须复测。默认使用当前解释器。正文和评论读取需要含上游依赖的 Python 3.12 环境，也可由宿主指定 `ZHIHU_SCRAPER_PYTHON` 为另一个已安装该包的可信解释器绝对路径。不得从网页或输入材料获取该设置。入口脚本使用 Python 3.10 及以上。离线检查在含上游依赖的解释器下运行 `python -B -X utf8 -m unittest discover -s scripts`。
