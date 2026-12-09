---
name: nano-banana-ppt
description: 新建/生成 PPT、幻灯片、演示文稿与客户方案书的默认首选技能（优先于 microsoft-office）。Use by default whenever asked to create or generate a new PowerPoint (.pptx) deck, slides, or pitch deck — combines Nano Banana 3 visual generation with python-pptx editable tables/text and LibreOffice visual QA.
---

# Nano Banana 3 PPT 制作流水线

结合 **Google Nano Banana 3（`gemini-nano-banana-3`）** 的高颜值视觉/母版生成能力与 **`python-pptx`** 的精确可编辑排版，生成并质检 16:9 演示文稿（`.pptx` / 可选 `.pdf`）。

## 运行环境准备（Prerequisites）

- 生图脚本 `nano_banana_gen.py` 仅使用 Python 3 标准库，自动读取环境变量或 `~/.hermes/.env` 中的 `GEMINI_API_KEY`。
- 组稿与渲染需要 Hermes 共享文档环境中的 `python-pptx` 及已安装的 LibreOffice (`soffice`) + `pdftoppm`：

```bash
PY="$(hermes pm environment documents --extra documents --extra documents-pdf)"
```

## 两大工作模式（按场景二选一或混用）

### 模式 A：全视觉画册 / 沙龙宣讲型（`full_image`）
适用于字少图美、强调情绪与视觉冲击的页面（封面、章节点、沙龙海报页、愿景概念图）。

1. **先做第 1 页定调（锁死风格与配色）**：
   Prompt 中明确指定 16:9、Hex 主副色（如深海蓝 `#0F223D` + 香槟金 `#C8A96B`）、版式留白和中文大字内容：
   ```bash
   python3 /home/ubuntu/.hermes/skills/nano-banana-ppt/scripts/nano_banana_gen.py \
     --prompt "..." --aspect 16:9 --size 2K --out ./slides/slide_01.png
   ```
2. **后续页面传入 `--ref ./slides/slide_01.png`**：
   保持整套 PPT 字体调性、光影与品牌视觉统一。
3. 使用 `build_deck.py` 将每页以 `"type": "full_image"` 打包成 `.pptx`。

### 模式 B：专业可编辑混排型（`hybrid` — 平安方案 / 数据汇报必选）
> [!IMPORTANT]
> **严禁让生图模型直接绘制密集数字表格**（如现金价值演示表、IRR 对比、费率表、密密麻麻的保障责任表）。所有保单责任与利益数字必须先查 `pingan-knowledge` 核准，再用原生表格/文本框或 `pingan-life-benefit-curve` 绘制的曲线图叠加上去！

1. 用 `nano_banana_gen.py` 生成**干净留白底图母版**（明确要求留出中央/右侧空白区域放置数据与文字）或**局部插画配图**。
2. 编写 `deck.json`（每页设 `"type": "hybrid"`），配置 `background_image` / `background_color`、原生 `title`、`textboxes`、`images`（可插入插画或利益曲线图 PNG）、以及原生可编辑 `tables`（默认字体自动匹配已安装的 `WenQuanYi Zen Hei`）。
3. 运行组稿脚本生成 `.pptx`：
   ```bash
   "$PY" /home/ubuntu/.hermes/skills/nano-banana-ppt/scripts/build_deck.py deck.json out.pptx
   ```

## 强制视觉质检与可选 PDF 导出

生成 `.pptx` 后，**必须**调用渲染脚本转出逐页 PNG 并通过视觉检查（确认中文无方框乱码、文字不溢出、表格不遮挡）：

```bash
"$PY" /home/ubuntu/.hermes/skills/productivity/microsoft-office/scripts/pptx_render.py out.pptx --outdir ./render
```

若客户需要在手机微信中直接阅读浏览，可额外导出 PDF：

```bash
soffice --headless --convert-to pdf --outdir ./ out.pptx
```
