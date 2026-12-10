# ADR 2026-12-10：通过 REST 导出无引用脚注的 Markdown

状态：已接受。

## 背景

思源 3.9.0 的 [MCP `export md`](https://github.com/siyuan-note/siyuan/blob/v3.9.0/kernel/mcp/tools/export.go) 固定使用 `BlockRefMode: 4` 和 `BlockEmbedMode: 0`，不读取用户的导出设置，也不接受覆盖参数。模式 4 会递归收集引用块，将块引用导出为脚注。

一次实测中，同一篇笔记经 MCP 导出得到超过 38,000 字符；输出截断前可见 156 处脚注引用和 38 条脚注定义。用文档 ID 调用 `block get_kramdown` 只返回约 5,800 字符，并保留块引用语法。截断导致 agent 无法解析 JSON，最后改为约 20 次逐块读取。`document get` 只返回元数据，不能代替正文读取。

## 决策

- 阅读整篇笔记用文档 ID 调用 `block get_kramdown`，不使用 MCP `export md`。
- 为 Pandoc 等外部工具提供 `syc export md ID [-o PATH]`，调用 [`POST /api/export/exportMdContent`](https://github.com/siyuan-note/siyuan/blob/v3.9.0/kernel/api/export.go)，固定传 `refMode=3`（仅锚文本）、`embedMode=0`（嵌入保留原始文本，与 MCP 一致）、`yfm=false`（不输出 YAML front matter）。
- 默认在 stdout 返回含 `hpath`、`content` 的 JSON；使用 `-o PATH` 时写入新的 Markdown 文件，不覆盖已有文件，stdout 改为返回 `hpath`、`path`、`bytes`。

## 退出条件

REST 命令是临时绕行方案。等上游 SiYuan MCP `export md` 支持指定引用模式后，切回 MCP 工具，并弃用或移除 `syc export md`。

上游 issue：[siyuan-note/siyuan#22019](https://github.com/siyuan-note/siyuan/issues/22019)。跟踪：[#1](https://github.com/TTTPOB/siyuan-syc/issues/1)。
