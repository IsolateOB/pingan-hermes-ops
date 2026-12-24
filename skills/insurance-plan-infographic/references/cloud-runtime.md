# 云端运行说明

- 技能目录：`/home/ubuntu/.hermes/skills/insurance-plan-infographic`。不用把客户资料、取数 JSON 或生成的图片放进共享技能目录。
- 云端知识库：`/home/ubuntu/knowledge/pingan/知识库`。在此环境下，此路径替代检索指引中的 Windows 默认路径；当前任务指定的资料仍优先。
- 权益预制菜目录：`/home/ubuntu/knowledge/pingan/rights_catalog`（`render.py` 使用 `rights_refs` 时会自动探测该路径；也可通过 `--rights-catalog` 显式指定）。
- 云端已内置思源字体（`render.py` 会自动探测 `/home/ubuntu/.hermes/share/fonts/insurance-plan-infographic/` 下的 `NotoSansSC-VF.ttf` 与 `NotoSerifSC-VF.ttf`，也支持显式传 `--font` / `--title-font`）。Python 经 uv 运行。

```bash
# 方案表 JSON 渲染
/home/ubuntu/.hermes/bin/uv run --no-project --python /usr/bin/python3 --with pillow python '/home/ubuntu/.hermes/skills/insurance-plan-infographic/scripts/render.py' INPUT.json --out OUTPUT.png

# 纯权益一页纸单步直出（无需手写 JSON）
/home/ubuntu/.hermes/bin/uv run --no-project --python /usr/bin/python3 --with pillow python '/home/ubuntu/.hermes/skills/insurance-plan-infographic/scripts/render.py' --rights '平安居家 v1' --out OUTPUT.png
```

`INPUT.json` 和 `OUTPUT.png` 换为当前任务独立目录内的实际路径。按技能正文核查成图。
