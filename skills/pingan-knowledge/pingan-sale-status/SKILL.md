---
name: pingan-sale-status
description: Use when 核验平安人寿在售/停售状态或查目前在售产品清单。优先直连官网实时接口。
---

# 核验平安人寿实时在售状态

- 知识库本身不再区分在售与停售目录；一切在售/停售判断必须以平安人寿官网公开信息披露的实时数据为准。
- 优先使用前置意图路由器或 `--sale-status` 直接请求官方接口（`POST https://life.pingan.com/ilife-home/product/getProductList`，自动联查在售 `isOrNotSale="Y"` 与停售 `isOrNotSale="N"` 含精确停售日期 `endDate`）：
  ```bash
  /home/ubuntu/.hermes/bin/uv run --no-project --python /usr/bin/python3 python /home/ubuntu/knowledge/pingan/knowledge_search.py --route "用户原话"
  ```
  或手动查询：`knowledge_search.py --sale-status "产品名或险种类别"`。
- 官网接口不可达时，再兜底使用浏览器打开 [在售保险产品目录](https://life.pingan.com/gongkaixinxipilu/baoxianchanpinmulujitiaokuan.jsp) 逐页核对。
- 答复时须注明核验时点（`checked_at`），并明确区分**全国官网公开披露状态**与**当地分公司/特定渠道实际投保权限**。用户要财富类保险时排除纯医疗、护理、重疾产品，不因同属分红型就将保障型产品并入财富类。
