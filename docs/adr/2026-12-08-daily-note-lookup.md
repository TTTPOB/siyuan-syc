# ADR 2026-12-08：按日期定位日记，默认日记本只认显式配置

状态：已接受。

## 背景

agent 定位某天的日记时，要先猜笔记本 ID，再用 SQL 按路径试探，往往要调用多次命令。官方 MCP 的 `dailynote` 工具只能创建或打开服务端当天的日记，并在其中追加内容，既不能查询，也不能指定日期。同一日期还可能有多篇文档，例如原日记与迁移页并存，而思源允许 hpath 重复。

## 决策

- 新增 `syc daily [YYYY-MM-DD] [--notebook BOX_ID] [--create]`，走 REST。日期默认取 CLI 所在机器时区的今天。
- 笔记本先取 `--notebook`，其次取实例配置 `daily_notebook`；两者都没有就报错。思源后端没有“默认日记本”配置；前端的 `local-dailynoteid` 只记录界面上次使用的笔记本，且每个实例各存一份，因此 syc 不读取它，也不猜测。
- [getDocCreateTarget](https://github.com/siyuan-note/siyuan/blob/v3.8.9/kernel/api/document_addressing.go#L137-L151) 的 `data.target.notebook` 决定候选查询的目标笔记本；重定向时，返回的 `notebook` 是目标，`requested_notebook` 是用户指定或配置的笔记本。读写日记的接口仍传请求笔记本，由思源按设置路由。
- 默认只读：先调 `getDailyNoteInfo` 取选中的文档和 hpath，再用 SQL 找目标笔记本中带 `custom-dailynote-YYYYMMDD` 属性的文档，及与这些文档或思源返回路径同 hpath 的文档，按 ID 去重。若思源因同名文档无法解析路径，则仅凭属性及属性文档的路径找候选，`id` 和 `hpath` 为 `null`，`unresolved` 保留上游消息。区分重复页时以文档 ID 为准。
- `--create` 只在没有任何候选且路径无歧义时调用 `createDailyNote`。3.8.9 接受 `YYYY-MM-DD`，所以不限于今天；写后用 `getDailyNoteInfo` 和 `getBlockAttrs` 回读，不依赖 SQL 查新文档。
- 无歧义时没有候选返回空列表，退出码 0；有歧义且没有候选时退出码 1。

## 局限

- 文档已存在时，`getDailyNoteInfo` 返回的是选中文档的实际路径，不是模板路径；同名路径歧义时，它不返回任何路径。若某篇旧页没有日期属性，且路径既不等于思源报告的路径，也不等于任何带日期属性的候选路径，仍无法找到。syc 不自行渲染 `dailyNoteSavePath` 模板。
- REST SQL 不路由到加密笔记本的独立索引，加密笔记本中的候选未验证。
