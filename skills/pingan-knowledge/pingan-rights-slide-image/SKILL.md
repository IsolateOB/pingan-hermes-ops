---
name: pingan-rights-slide-image
description: Use when asked for a 16:9 平安权益图. Render and verify PNG.
---

# 平安权益横版一页图

用于平安服务权益的 16:9 PPT 风格图片，不替代长表方案或可编辑幻灯片制作。

1. 纯权益直出可优先调用 `skills/insurance-plan-infographic/scripts/render.py --rights '<自选权益>' --out '<输出.png>'`（43 档均已预制 `standalone_header` 并通过单行宽度校验，一步出图无需手写 JSON）。需先查看明细时，再用 `knowledge/pingan/rights_catalog/rights_tool.py resolve` 查询经校验的预制菜卡片，再按 `pingan-knowledge` 检索共享知识库并读取对应服务手册的完整章节。明确计划、版本和适用范围；同一服务名出现在不同计划时，不拼接档位或次数。
2. 先放跨档服务，另列档位门槛、权益人数和独享项目，末尾放入口与会改变适用结果的限制。把服务费用、共享/每人和年度/服务期区分清楚；图内标注手册名称及版本。证据检查可在渲染时断言手册含有图中关键数字所在的原文短句。
3. 只要图片时使用固定画布，不用自动增高的长图渲染器。用 `write_file` 在当前 profile 的 scratch 子目录写 Pillow 排版脚本，再用 `terminal` 执行 `/home/ubuntu/.hermes/bin/uv run --no-project --python /usr/bin/python3 --with pillow python <脚本>`。字体优先使用 `/home/ubuntu/.hermes/share/fonts/insurance-plan-infographic/NotoSansSC-VF.ttf`，按 1280×720 的坐标 2 倍绘制；用 `ImageDraw.textlength` 检查窄栏。
4. 用 Pillow 重新打开 PNG，检查 `width * 9 == height * 16`，再用 `vision_analyze` 看成图的数字、中文字形、对齐和边缘。用户只要图片时用 `MEDIA:` 发送经过检查的 PNG；仅在明确要求可编辑时交付 PPTX。
