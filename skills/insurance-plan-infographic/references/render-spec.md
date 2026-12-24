# 长图渲染输入

`scripts/render.py` 接收 UTF-8 JSON，输出一张 PNG。图中只有 JSON 提供的文字和数据。图片所需的金额、期限和权益在上游由当前资料确认，渲染器只负责排版。

## 字段

- `title` 必填。可提供 `eyebrow`（如客户或方案名）、`subtitle`（如险种、交费期、计划）。页眉默认在右上角直出 `assets/logo-pingan.png` 与 `assets/logo-fengming.png`（透明底落在浅暖白页眉上）；如需隐藏可设 `"show_logos": false`，或通过 `logos` 数组自定义。
- `highlights` 可选，最多三项。每项为 `label`、`value`，可另给 `unit` 和 `detail`。金额原样用文本提供，方便明确选择元／万元。放结论所需的少量数字，如总保费、105岁累计领取、生存总利益演示、总佣金或主要保障限额。指标胶囊卡自动跨在浅暖白页眉与深墨绿下段的交界金线上。
- `table` 在有 `sections` 或 `rights_refs` 时可选（纯权益拼装一页纸可省略 `table`）；含 `title`、`columns`、`rows`，可给 `unit` 与可选 `multiple_milestones`。列含唯一的 `key` 和 `label`，可给正数 `weight`、`align`（`left` 或 `right`）及 `accent: true` 强调重点列。列顺序按 `columns`。数值列右对齐，文字说明左对齐。
- `table.multiple_milestones` 可选，格式为 `{"column": "<生存总利益列key>", "base": <累计总保费数值>}`（`base` 与 `table.unit` 同单位，须为正数），可另设 `first_label`（默认 `"首次超总保费（1倍）"`）与 `label`（默认 `"超 {n} 倍总保费"`）。渲染器会按行顺序扫描该列，在每次首次达到或超过新的整数倍（`1×、2×、3×……`）时自动写入小字并触发高亮；同一单元格已有显式 `detail` 时保留手动说明不覆盖。
- 每行 `rows` 用对象列出**所有**列的键。数值使用数字并按千位分隔，文本按原字面保留。真零填 `0`，适用但数据缺失／不适用如需显示空位，填 `null` 显示短横，内部记录缺项原因。局部单元格说明可用 `{"value": 53200, "detail": "（含特别生存金 20,000 元）"}`。也可用这个结构展示月份、年龄或其他必要条件。含局部说明或自动整倍里程碑的行会自动增高，并采用暖金底色、左侧金竖条与古铜金粗体小字高亮（相邻高亮行之间自动加暖金细分隔线）。
- `rights_refs` 可选，按顺序引用用户自选的权益“预制菜”档位，支持标准 ID（如 `"family_office.zhizun"`）、自然简写别名（如 `"康养V3"`、`"家办至尊"`），或只报大类（如 `"康养"`，此时需配 `rights_context` 按保费精准定级），也可传覆写对象 `{"id": "...", "mode": "compact|full", "title": "...", "badge": "...", "note": "...", "cards_per_row": 2}`。渲染器自动查找 `knowledge/pingan/rights_catalog/`（也可用 `--rights-catalog`、`rights_catalog` 或 `PINGAN_RIGHTS_CATALOG` 指定），将确认后的权益分区追加至 `sections`（不自动注入任何合规免责说明）。
- `rights_mode` 可选（默认 `"compact"`，可选 `"full"`）；`rights_context` 可选对象（如 `{"new_premium_wan": 1005, "total_premium_wan": 1888, "region": "shanghai"}`），仅在 `rights_refs` 含模糊大类名（如 `"康养"`）时用于确定该项等级，不会覆盖已明确指定的档位，也不会自动拼入未点名的权益。
- `sections` 可选。每项含 `title`，可用 `badge`、`paragraphs`（文本数组），或 `cards`。每张卡含 `title` 和 `lines`（文本数组）。`cards_per_row` 可设 1、2 或 3，窄卡用于短权益，详细条目用一到两列。可设置多个独立分区，例如“医疗服务”“家办权益”“保单权益”。没有相关权益时省略。
- `notes` 可选，仅填对理解数值确有必要的说明；默认留空不展示底部小字。出处、抽取页码和校对记录应留在任务的内部工作资料。

简化示例，字段和金额仅用于展示 JSON 写法：

```json
{
  "title": "家庭医疗保障方案",
  "subtitle": "计划 A · 年交",
  "highlights": [
    {"label": "首年保费", "value": "1,200", "unit": "元"}
  ],
  "table": {
    "title": "主要保障",
    "columns": [
      {"key": "item", "label": "保障责任", "weight": 2},
      {"key": "limit", "label": "年度限额（元）", "align": "right", "accent": true},
      {"key": "terms", "label": "适用条件", "weight": 2}
    ],
    "rows": [
      {"item": "一般医疗", "limit": 1000000, "terms": "示例责任免赔额 10,000 元"},
      {"item": "住院津贴", "limit": 9000, "terms": "示例按住院天数给付"}
    ]
  },
  "sections": [
    {
      "title": "就医协助",
      "cards": [
        {"title": "门诊协助", "lines": ["可按服务规则申请门诊预约。"]}
      ]
    }
  ]
}
```

## 排版与验证

- 默认宽 1,120 排版像素，2× 输出为 2,240 像素，表格与权益区按内容变高。调整列 `weight` 给较长表头、带小数的金额、双被保人或多行描述留空间。**增额寿 4 列逐年利益表使用默认 `--width 1120`**（双被保人或长标题可用 `--width 1200`）；很宽的表可用 `--width 1440`，**年金险 8 列逐年交领表推荐 `--width 1600`**（2× 输出 3,200 像素），预览可先用 `--scale 1`。
- 自动寻找 Windows 的思源黑体／宋体或微软雅黑，其他系统也可使用已有 CJK 字体。缺字体时用 `--font`、`--bold-font`、`--title-font` 指定本机字体文件。
- 列宽不足会提示所在列或内容，优先调列权重、加宽图或简化表头。查看成图，尤其是标题换行、Logo 对齐、最长数值、列对齐、首末行和卡片断行。

## 纯权益单步直出模式（`--rights`）

所有 43 个预制档位均包含通过 Pillow 单行宽度校验的 `standalone_header`（`eyebrow` / `title` / `subtitle` / 3 张 `highlights`）。纯权益一页纸无需手写外层 JSON，直接一条命令 ~1.5 秒稳定出图：

- 单项（默认 `full` 模式，居家自动输出五大类别合并矩阵）：`python3 scripts/render.py --rights "平安居家 v2优享" --out out.png`
- 组合（默认 `compact` 模式，自动拼标题与各档代表性 KPI）：`python3 scripts/render.py --rights "康养 v3+家办至尊" --out out.png`
- 模糊大类定级：`python3 scripts/render.py --rights "康养+家办" --new-premium 1005 --out out.png`
- 可选参数：`--mode auto|compact|full`、`--eyebrow`、`--title`、`--subtitle`、`--total-premium`、`--designated-jujia`、`--ci-annual`、`--medical-product`、`--vip-std`、`--lifetime-paid`、`--region`、`--single-pay`。
- `sections` 也支持可选 `matrix` 合并单元格表（与 `cards` 可单独或组合使用），`rights_tool.py validate` 会同时校验 `matrix`、`standalone_header` 禁词与 1120px 单行宽度。
