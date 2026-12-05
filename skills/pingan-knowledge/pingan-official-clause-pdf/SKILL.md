---
name: pingan-official-clause-pdf
description: Use when a 平安条款 PDF is missing. 查官网原版并核对险种编号.
---

先按 `pingan-knowledge` 检索共享知识库及实际文件名。本地缺原版时，从[平安人寿在售保险产品目录](https://life.pingan.com/gongkaixinxipilu/baoxianchanpinmulujitiaokuan.jsp)或站内域名搜索查找产品及其条款。官网公开条款常见链接为 `https://life.pingan.com/ilife-home/product/getPlanClausePdf?attachmentType=1&planCode=<产品代码>&versionNo=<版本号>`。

下载到当前 profile 的 `$TMPDIR`，给下载留足时间，检查文件是完整的 PDF，再用 `read_file` 核对首页产品全称和条款编号。搜索可能返回同系列不同险种，不能只凭关键词或相似产品名发送。核对后按完整险种名给原件命名，并遵循项目的附件格式和发送规则。不要用转制的 Markdown 冒充原版 PDF。
