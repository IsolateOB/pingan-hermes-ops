# 云端运行说明

- 技能目录：`/home/ubuntu/.hermes/skills/insurance-plan-infographic`。不用把客户资料、取数 JSON 或生成的图片放进共享技能目录。
- 云端知识库：`/home/ubuntu/knowledge/pingan/知识库`。在此环境下，此路径替代检索指引中的 Windows 默认路径；当前任务指定的资料仍优先。
- 权益预制菜目录：`/home/ubuntu/knowledge/pingan/rights_catalog`（`render.py` 使用 `rights_refs` 时会自动探测该路径；也可通过 `--rights-catalog` 显式指定）。
- 云端需显式指定这套专用思源字体，避免依赖系统默认字体。Python 经 uv 运行。

```bash
/home/ubuntu/.hermes/bin/uv run --no-project --python /usr/bin/python3 --with pillow python '/home/ubuntu/.hermes/skills/insurance-plan-infographic/scripts/render.py' INPUT.json --out OUTPUT.png \
  --font '/home/ubuntu/.hermes/share/fonts/insurance-plan-infographic/NotoSansSC-VF.ttf' \
  --title-font '/home/ubuntu/.hermes/share/fonts/insurance-plan-infographic/NotoSerifSC-VF.ttf'
```

`INPUT.json` 和 `OUTPUT.png` 换为当前任务独立目录内的实际路径。按技能正文核查成图。
