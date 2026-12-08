---
name: pingan-official-clause-pdf
description: Use when a 平安条款或费率表 PDF is missing locally. 查官网在售与停售公开目录并核对险种编号.
---

先按 `pingan-knowledge` 执行 `--route` 检索共享知识库；当本地未收录该产品时，`--route` 会自动（或可用 `--official "产品名"` 手动）联动平安人寿官网公开信息披露接口进行双库兜底：

1. **官网在售与停售双库查询**：`POST https://life.pingan.com/ilife-home/product/getProductList`
   - 在售产品：`isOrNotSale: "Y"`, `planSalesStatus: "Y"`
   - 停售/下架老产品：`isOrNotSale: "N"`, `planSalesStatus: "N"`（返回包含 `endDate` 停售日期）
   - 若用户搜索带年份（如“御享财富2025”），注意官网条款名多为全角括号（`平安御享财富（2025）年金保险`），可用去括号或系列前缀查询后再做年份一致性核对。
2. **官方原版 PDF 获取**：`https://life.pingan.com/ilife-home/product/getPlanClausePdf?planCode=<actualPlanCode>&versionNo=<versionNo>&attachmentType=<1条款|2费率表>`
   - 请求时携带常规浏览器 `User-Agent` 与 `Referer: https://life.pingan.com/gongkaixinxipilu/baoxianchanpinmulujitiaokuan.jsp`。
3. **下载核验与防误发规则**：
   - 下载到临时目录后检查是否为完整 `%PDF-` 文件，并用 `read_file` 核对首页产品全称和条款编号。
   - **禁止张冠李戴**：同名多版本、年份缺失或系列名过宽时（如只说“平安福”“御享财富”），**不要盲猜下载或发送**，直接列出候选版本名称（注明在售/停售及年份）请用户确认。
   - 确认发出的是**停售产品**时，务必简短注明该产品已停售及停售日期，避免客户误以为当前在售。不要用转制的 Markdown 冒充原版 PDF。
