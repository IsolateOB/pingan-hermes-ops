# 腾讯云运行说明

本说明只补充 Linux 云端的执行路径与环境差异，不改变 SKILL.md 的取数、测算、固定版式及交付规则。

- 共享技能目录：`/home/ubuntu/.hermes/skills/pingan-life-benefit-curve`。各微信 profile 中的同名目录链接到此处。
- Node：`/usr/bin/node`。`sharp` 已安装在技能自身的 `node_modules`，脚本可直接加载，不依赖 Codex 本机运行时。
- uv：`/home/ubuntu/.hermes/bin/uv`。云端 shell 未必能用简写 `uv`，优先使用绝对路径。
- PDF 读取和渲染依赖为 `pypdf`、`pypdfium2`、`pillow`，通过 uv 的独立环境使用，不修改 Hermes 自身依赖。
- 每次任务用独立输出目录，不要把客户文件、plan.json 或成品放进共享技能目录，也不要复用其他用户的工作目录。

```bash
/home/ubuntu/.hermes/bin/uv run --no-project --python /usr/bin/python3 --with pypdf --with pypdfium2 --with pillow python /home/ubuntu/.hermes/skills/pingan-life-benefit-curve/scripts/extract_plan.py INPUT.pdf --out OUTPUT/pdf
/home/ubuntu/.hermes/bin/uv run --no-project --python /usr/bin/python3 --with pypdf --with pypdfium2 --with pillow python /home/ubuntu/.hermes/skills/pingan-life-benefit-curve/scripts/extract_plan.py INPUT.pdf --out OUTPUT/pdf --render-pages 3,11-15
/usr/bin/node /home/ubuntu/.hermes/skills/pingan-life-benefit-curve/scripts/render.cjs OUTPUT/plan.json --out OUTPUT
```

`INPUT.pdf`、`OUTPUT` 和页码范围必须替换为当前用户当前文件对应的实际值。

云端没有本机的 Microsoft YaHei 字体，当前由 Linux 已安装中文字体回退渲染，中文可正常显示，但字形、字宽可能与 Windows 参考图略有差异。仍需打开实际 PNG 检查；不要声称云端与本机参考图逐像素相同。源 self-test.cjs 中的逐像素断言以原字体环境为前提，不因跨平台差异修改参考图或数据校验规则。
