---
name: pingan-official-clause-pdf
description: Use when 获取平安产品条款或费率表 PDF。产品 PDF 全部走官网实时拉取，并按需触发后台转 MD 入库。
---

本地知识库 `知识库/产品/` 只保留 Markdown 正文；所有产品条款与费率表 PDF 均通过平安人寿官网公开信息披露接口实时按需获取（已收录产品通过 `product_catalog.json` 代码映射直连下载；未收录新产品在下载后自动触发 `auto_ingest_pdf.py` 后台转制 Markdown 沉淀进 `知识库/产品/自动收录/`）。

1. **优先调用路由器**：`knowledge_search.py --route "用户原话"`
   - 返回 `SEND_MEDIA_ONLY` / `SEND_OFFICIAL_MEDIA` 时直接按 `recommended_media`（`/tmp/pingan-official-pdf/` + 本地 `.md`）发送。
2. **官网在售与停售双库接口**：`POST https://life.pingan.com/ilife-home/product/getProductList`
   - 在售：`isOrNotSale: "Y"`, `planSalesStatus: "Y"`；停售：`isOrNotSale: "N"`, `planSalesStatus: "N"`（含 `endDate`）。
   - 下载原件：`https://life.pingan.com/ilife-home/product/getPlanClausePdf?planCode=<actualPlanCode>&versionNo=<versionNo>&attachmentType=<1条款|2费率表>`（携带常规 `User-Agent` 与 `Referer: https://life.pingan.com/gongkaixinxipilu/baoxianchanpinmulujitiaokuan.jsp`）。
3. **核验与防误发规则**：
   - 下载后检查 `%PDF-` 完整头部并用 `read_file` 核对首页全称和条款编号。
   - **禁止张冠李戴**：同名多版本、年份缺失或系列名过宽时（如只说“平安福”“御享财富”），**不要盲猜下载或发送**，列出候选版本请用户确认。
   - 确认发出的是**停售产品**时，务必简短注明已停售及停售日期。不要用转制的 Markdown 冒充原版 PDF。
