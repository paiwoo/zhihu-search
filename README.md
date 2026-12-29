# Zhihu Search · 知乎检索与阅读

给 Agent 一条知乎原链或一份归档，读取回答、文章和评论。一级评论翻到最后一页，楼中楼可能还没读全。Zhihu Search 会列出**哪一楼缺了回复**，保留已经读到的内容。

[运行示例](#先读一条回复) · [给 Agent 的说明](SKILL.md) · [正文、评论与断点续读](references/reading.md) · [English](#english)

## 先读一条回复

推婴儿车过桥该走哪边？正文只提到沿河走两公里，答案在第一条评论的回复里。

下载并解压[仓库源码](https://github.com/paiwoo/zhihu-search/archive/refs/heads/main.zip)，在仓库根目录运行下面这条命令。只需要 Python 3.10 或更高版本，用的是[随包附带的虚构讨论](examples/result.json)。无需安装第三方库、登录或联网。

~~~sh
python -B -X utf8 scripts/zhihu.py view examples/result.json --part comments
~~~

结果有 3 条。第二条带有 `level=2` 和 `root_id="1"`，说明它回复的是第一楼。原话是「桥南有一段台阶，北边有坡道。」

## 检查漏页

要从原始分页数据解析正文和讨论，需使用已安装 [zhihu-scraper 4.1.0](https://github.com/yuchenzhu-research/zhihu-scraper/releases/tag/v4.1.0) 的 Python 3.12 环境。首次使用可按[上游安装手册](https://github.com/yuchenzhu-research/zhihu-scraper/blob/v4.1.0/docs/MANUAL.md#install)准备这个环境。Skill 的读取路径不用启动浏览器。

两份材料都是虚构的。命令只读本地文件，不需要账号或 API 密钥。链接是样例的标识，请保留 `--input`。

~~~sh
python -B -X utf8 scripts/zhihu.py read https://zhuanlan.zhihu.com/p/123 --comments --input examples/complete.json
python -B -X utf8 scripts/zhihu.py read https://zhuanlan.zhihu.com/p/123 --comments --input examples/partial.json
~~~

| 检查项 | [完整样例](examples/complete.json) | [少一页回复](examples/partial.json) |
| --- | --- | --- |
| 可以回答「推婴儿车怎么走」吗？ | 回复说北边有坡道 | 只有提问，不能推断路线 |
| 一级评论和楼中楼 | 2 条，1 条 | 2 条，0 条，第一楼缺页 |
| `status` 和退出码 | `ok`，0 | `partial`，3，已取得的内容仍可用 |
| `comments.complete` | `true` | `false`，见 `incomplete_threads` 与 `stop.code` |

两次都应显示 `mode=imported`，只代表所给材料。若返回 `reader_unavailable`，检查执行命令的解释器能否导入上游包。安装在另一个环境时，宿主可以通过 `ZHIHU_SCRAPER_PYTHON` 指定那个解释器的绝对路径。

## 交给 Agent 用

把包含 [SKILL.md](SKILL.md)、`agents/`、`scripts/` 和 `references/` 的整个仓库目录放进宿主的项目技能目录。Codex 项目使用 `.agents/skills/zhihu-search/SKILL.md`。新开对话，选中 `$zhihu-search`。也可以直接让 Agent 阅读仓库里的 SKILL.md。

> 比较 examples/complete.json 和 examples/partial.json。只读这两份本地文件，列出哪些评论支持你的判断，哪些信息还缺。不要联网。

处理真实材料时，按需选一种入口。

- **只有关键词**。用宿主获准的公开搜索找到候选原链，再交给 Skill 整理和去重。用 Python 3.10+ 运行 `python -B -X utf8 scripts/zhihu.py search "城市散步"` 只返回检索计划。官方站内检索与回答摘要另需授权，可能计费。
- **有回答或文章原链**。请 Agent 读取指定正文、一级评论和楼中楼，分别报告正文状态与讨论范围。在线读取须显式选择，默认匿名。文章详情未返回正文时，可补充已知的所属专栏。访问受限时停止，不把摘要当全文。
- **只想看评论**。告诉 Agent 只取讨论，按楼层保留回复关系。中断时查看停止原因和[续读条件](references/reading.md)。只有在线翻到可访问内容末页且完整性检查通过，才能说本次可见讨论已读完。隐藏或删除的内容无法保证取得。

脚本只读，不发帖、不评论。分析留给当前 Agent。请确认你有权读取和使用材料，别把账号配置、原始讨论或真实导出文件交到公开仓库。

## 反馈和许可

如果这两份样例帮你区分了「没人回复」和「回复没取到」，可以点 **Star** 收藏。遇到漏页，欢迎[提交问题](https://github.com/paiwoo/zhihu-search/issues)，附 Python 和上游版本、脱敏后的状态字段及可复现的虚构输入。

本项目原创代码和文档采用 [MIT](LICENSE)。上游组件保留[原作者的 MIT 声明](LICENSE.zhihu-scraper)。知乎内容和用户导入材料的权利归相应权利人。上游解析函数可能随版本变化，升级后请在有读取依赖的环境中运行 `python -B -X utf8 -m unittest discover -s scripts`，并检查有无跳过的测试。

## English

Give your agent a Zhihu link or a saved discussion. This read-only skill keeps replies under their parent comments and flags missing pages. Try the first command with Python 3.10+ alone. It displays a fictional thread. To parse the two raw examples, use Python 3.12 with zhihu-scraper 4.1.0 installed. The partial example deliberately exits with code 3 because the reply page is missing. Keep the available data and check `comments.complete` before drawing conclusions. Online access is opt-in. Search and answer summaries via the official API require separate authorization and may incur charges.
