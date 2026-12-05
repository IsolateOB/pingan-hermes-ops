---
name: pingan-knowledge
description: 检索平安保险产品、费率、条款、客户权益资料，定位并发送PDF或Markdown附件。
---

# 平安知识库

知识库位于 `/home/ubuntu/knowledge/pingan/知识库`，所有渠道共用产品与客户权益资料。检索只索引 Markdown 正文；PDF 和图片仅按文件名检索及发送。

回答平安保险、产品、客户权益、健康服务、服务手册等问题前，先用 terminal 工具执行：

```bash
/home/ubuntu/.hermes/bin/uv run --no-project --python /usr/bin/python3 python /home/ubuntu/knowledge/pingan/knowledge_search.py "产品核心名称 关键词"
```

没有结果时去掉口语填充词，以产品核心名称、权益名称、责任或数值拆成短查询。命中后读取对应 Markdown 的完整相关章节。不要把聊天历史检索当作产品资料依据，不要调用不存在的 OpenClaw `memory_search` 或 `memory_get`。

文件名检索：

```bash
/home/ubuntu/.hermes/bin/uv run --no-project --python /usr/bin/python3 python /home/ubuntu/knowledge/pingan/knowledge_search.py --files "核心名称"
```

如果索引未命中，使用 `find /home/ubuntu/knowledge/pingan/知识库 -type f` 实时检查文件名。未穷尽本地资料前，不做外网搜索。内容足够时直接回答，注明依据的 Markdown 文档名称；不得补造权益、次数、等待期、费用或适用条件。

当用户仅索取“条款文件”“原文件”“费率表”“费率信息”，没有要求计算、比较、解释、总结、摘录或具体数值时：

- 条款/原文件：找到同一产品的 `-保险条款.pdf` 和 `-保险条款.md`。
- 费率表/费率信息：找到同一产品的 `-费率表.pdf` 和 `-费率表.md`；使用保障成本表命名时找 `-保障成本表.pdf` 与 `.md`。
- 两个格式都存在时必须发送两个文件。某一格式不存在时仅发送真实存在的格式，不得编造路径。
- 在当前渠道的最终回复中仅输出各附件的 `MEDIA:/绝对路径` 指令，每行一个附件，不加正文、标题、确认话术、服务器路径说明。Gateway 会把指令转换为附件并移除指令文字。
- 不调用跨渠道发送工具，不向其他用户、其他账号或其他群发送资料。

用户要求内容计算、比较、解释或总结时，正常阅读 Markdown 回答，不自动发送附件；另行明确索取附件才附加发送。

“客户权益”“服务全景图”“权益地图”优先查找 `客户权益/服务全景图.pdf`；“产品分类”“产品目录”“产品地图”优先查找 `产品/产品全景图.png`。这两类资料可通过同名 Markdown 旁车的关键词与别名匹配，发送时发送原图/PDF。

旧资料中 `/home/ubuntu/.openclaw/workspace/knowledge/pingan/知识库` 对应当前共享知识库路径。不要读取其他 profile 的私人会话、用户信息和记忆作为当前用户的背景，不要建立全员共享的私人记忆。共享知识库与私聊历史分别管理。
