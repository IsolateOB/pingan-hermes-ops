# pingan-hermes-ops

平安保险 AI 助手项目**原创资产仓库**（已脱敏、可直接用于团队维护与异地分公司模块化复用）。  
本仓库仅收录团队原创开发的知识库、微信桥接服务、业务 Skills、自动化脚本与架构说明文档；上游框架（如 `hermes-agent`、`sing-box`、`wechat-selkies` 镜像）及运行时密钥/个人数据均不纳入版本控制。

> 全套架构、跨平台网络链路与分公司按需裁剪指南，请先阅读：[云主机架构与项目全景说明](docs/architecture/云主机架构与项目全景说明.md)

---

## 目录结构

```text
pingan-hermes-ops/
├── docs/architecture/          # 全景架构说明文档与 4 张高清架构图
├── knowledge/pingan/           # 轻量化纯 MD 产品知识库 + FTS5/Gemini Decisions 路由检索
│   ├── 知识库/                 # 产品纯 MD + 非产品类 22 份 PDF（代理人/客户权益/品牌宣传）
│   ├── knowledge_search.py     # 意图路由 (--route) / 官网在售查验 (--sale-status) / FTS5 检索
│   ├── product_catalog.json    # 50 款常用产品与官网险种编码映射表
│   ├── auto_ingest_pdf.py      # 未收录产品官网 PDF 下载后后台自动转制 Markdown 入库
│   └── AGENTS.md               # 知识库检索、官网直拉与文件发送铁律
├── plugins/                    # 团队原创 Hermes Gateway 插件
│   └── pingan-file-router/     # post_gateway_admission 零推理直发插件（纯要文件请求免调用主 LLM 秒发）
├── skills/                     # 团队原创业务 & 运维 Skills（7 套）
│   ├── pingan-knowledge/       # 知识库总控检索及 7 个业务子技能
│   ├── pingan-life-benefit-curve/   # 寿险/养老生存总利益曲线图生成器 (Node + sharp)
│   ├── insurance-plan-infographic/  # 保险方案/权益一页纸长图生成器 (Python + Pillow)
│   ├── nano-banana-ppt/        # Nano Banana 3 视觉生成 + python-pptx 可编辑 PPT 制作
│   ├── pingan-product-pdf-to-md/    # 新产品条款/费率 PDF -> 结构化 MD 入库规范
│   ├── weixin-add-account/     # 先问姓名 → 拼音建档的微信自助扫码隔离入驻技能
│   └── wechat-jielong/         # 微信群原生 `#接龙` 即时/定时发起与引用计数技能
├── scripts/                    # 定时打卡、周四周五扫码提醒、原生接龙与微信实名扩容脚本
└── services/
    ├── wechat-bridge/          # Docker 微信群监听、WCDB 解密、拟人化发信与一键换号重绑 (rebind_account.py)
    └── wechat-selkies/         # Docker 桌面版微信编排模板 (compose.yaml / .env.example / 路由策略)
```

---

## 本仓库不包含哪些部分

本仓库聚焦于**团队原创的业务知识、Skill、桥接代码与运维脚本**，不能单独直接构成一台可运行的完整主机，以下 4 类上游软件、宿主机配置与敏感运行态数据**有意未纳入本仓库**：

1. **上游 AI 框架与运行环境**：`hermes-agent` 本体及其官方 `weixin`（iLink）/ `feishu` 插件、Python / `uv`、Node.js、`sharp` / `Pillow` / `PyMuPDF` / `python-pptx` 依赖包、LibreOffice（`soffice`）、`pdftoppm`、`ffmpeg`、`gdb` 以及渲染用思源/文泉驿中文字体文件（`NotoSansSC-VF.ttf` / `NotoSerifSC-VF.ttf` / `WenQuanYi Zen Hei`）。
2. **大模型接入与代理网络**：大模型 API Key（新接入个人微信默认国产直连 `deepseek-flash`，同时支持按需配置海外模型及 `GEMINI_API_KEY` 用于 `gemini-decision-2` 意图路由与 `gemini-nano-banana-3` PPT 生图）、`sing-box` 透明代理与订阅节点配置（若全部走国产直连模型或直接使用海外云主机，整套跨境代理均无需安装）。
3. **第三方容器镜像与宿主机运维配置**：`wechat-selkies` 容器镜像本体、Docker 引擎，以及 `systemd` / `journald`、策略路由、内网穿透（如 Tailscale）等宿主机层配置（若不需要在普通微信群内响应 `@助手`，Docker 桌面微信与 `wechat-bridge` 可整套省略）。
4. **租户运行态、人设与敏感凭据**：`~/.hermes/profiles/` 多租户隔离目录、助手人设 `SOUL.md`、`wcdb_keys.json` / `.env` / `auth.json` / `*.pem` 等密钥凭据、真实聊天记录与状态库（`wechat_history.sqlite` / `state.db` / `wechat-selkies/config/`），以及可通过 `--rebuild` 本地生成的 `knowledge.sqlite`。

### 上游框架指引

从零搭建底座时，可按需前往以下上游仓库获取对应独立组件（附当前已验证基线版本）：

| 组件 | 定位 | 上游仓库 | 已验证基线 / 备注 |
| :--- | :--- | :--- | :--- |
| **Hermes Agent** | 必选（核心底座） | https://github.com/NousResearch/hermes-agent | `v0.23.6`（commit `a6d60eda2a`），自带官方 `weixin` / `feishu` 插件 |
| **wechat-selkies** | 可选（仅微信群机器人） | https://github.com/nickrunning/wechat-selkies | `1.0.0-minimal`，锁定 `sha256:276a6d1a...`（内置 Linux 微信 `4.1.13.29`） |
| **wcdb-key-tool** | 可选（仅微信群机器人） | https://github.com/TANGandXUE/wcdb-key-tool | Linux 微信 WCDB/SQLCipher 4 密钥提取；本仓库 `services/wechat-bridge/` 已附带脚本 |
| **sing-box** | 可选（国内主机调海外模型） | https://github.com/SagerNet/sing-box | `v1.13.12`，选国产直连模型或海外云主机可省略 |

> **下一步推荐阅读**：如果你第一次接触这套系统，或准备在**外地分公司**独立部署，请先阅读 [云主机架构与项目全景说明](docs/architecture/云主机架构与项目全景说明.md)（内含 4 张架构图）。文档会带你一次看清**五层整体架构**、各缺失组件如何拼装协同，以及哪些可选模块（云厂商、`sing-box`、Docker 桌面微信与 `wechat-bridge`）可以按实际需求精简或替换。

---

## 各模块启用说明

### 1. 平安业务知识库（`knowledge/pingan/`）
- **轻量化纯 Markdown 产品库**：`知识库/产品/` 目录统一按险种归类、不再冗余保存大体积产品 PDF（已移除历史产品 PDF 与人工 `已停售归档/` 分类，仅在 `代理人相关/`、`客户权益/`、`品牌宣传/` 保留 22 份非产品原件 PDF 及 `产品全景图.png`）。
- **前置意图决策 + 官网按需直拉 + 后台自生长**：
  - [knowledge_search.py](knowledge/pingan/knowledge_search.py) 优先调用 **Gemini Decisions API（`gemini-decision-2`）** 对用户消息做前置意图分类（`--route` / `--intent`）与候选语义重排，不可用或限流时自动切换 **DeepSeek（`deepseek-chat`，`DEEPSEEK_API_KEY`）** 兜底，全部不可用时再降级为本地规则，并执行严格产品精确匹配防误发校验。
  - 索要产品条款/费率 PDF 时，依据 [product_catalog.json](knowledge/pingan/product_catalog.json)（50 款常用产品映射）或实时查询平安人寿官网在售（349 款，6 小时缓存）/停售双公开接口直接拉取原版 PDF 缓存至 `/tmp/pingan-official-pdf/`（保留 7 天）；遇到本地未收录产品时，自动拉起 [auto_ingest_pdf.py](knowledge/pingan/auto_ingest_pdf.py) 在后台抽取正文并沉淀 Markdown 至 `知识库/产品/自动收录/` 同时更新 `knowledge.sqlite`。
  - 询问产品是否在售/停售时，支持 `--sale-status` 直接联动官网实时接口返回准确在售状态与停售日期，不再依赖本地静态归档目录。
- 为减小仓库体积并保证索引环境一致，生成的 SQLite 数据库 `knowledge.sqlite` 已通过 `.gitignore` 排除。首次部署或更新文档后可执行以下命令重建索引并测试：

```bash
# 注意：knowledge_search.py 默认读取 /home/ubuntu/knowledge/pingan 路径；
# 若部署到其他目录，请按需调整脚本内的 ROOT 与 DB 常量。
python3 knowledge/pingan/knowledge_search.py --rebuild

# 前置意图路由 & 检索测试
python3 knowledge/pingan/knowledge_search.py --route "发一下御享禧越分红的条款和费率表"
python3 knowledge/pingan/knowledge_search.py --sale-status "御享金越2026现在还能买吗"
python3 knowledge/pingan/knowledge_search.py "盛世金越" --limit 5
python3 knowledge/pingan/knowledge_search.py "居家养老" --files
```

### 2. 原创业务 Skills（`skills/`，共 7 套）
| Skill 目录 | 用途 | 运行依赖 |
| --- | --- | --- |
| `pingan-knowledge` | 前置意图路由、官网在售状态查询、产品条款/费率直拉及核保/红利/分红演示等 7 个子技能 | Python 3 + `knowledge.sqlite` + 可选 `GEMINI_API_KEY` |
| `pingan-life-benefit-curve` | 寿险/年金逐年利益曲线 PNG 生成与自测脚本 | Node.js + `sharp` |
| `insurance-plan-infographic` | 产品权益一页纸中文长图渲染 | Python 3 + `Pillow` + 思源黑/宋体 ([Noto CJK](https://github.com/notofonts/noto-cjk)：`NotoSansSC-VF.ttf` / `NotoSerifSC-VF.ttf`，或 `apt install fonts-noto-cjk`) |
| `nano-banana-ppt` | 结合 Google Nano Banana 3（`gemini-nano-banana-3`）视觉生成与 `python-pptx` 可编辑排版制作 16:9 PPTX/PDF | Python 3 + `python-pptx` + `GEMINI_API_KEY` + LibreOffice (`soffice`) + `pdftoppm` |
| `pingan-product-pdf-to-md` | 保险条款与费率 PDF 逐页核对入库流程 | 知识库写入环境 + PDF 阅读工具 |
| `weixin-add-account` | 先问扫码人姓名再出码，按小写 `xing_ming` 拼音自动建档并软链 5 套技能 | 配合 `scripts/weixin-connect-worker.py` |
| `wechat-jielong` | 群内按指令立即/定时发起、查询、取消原生 `#接龙` 卡片，并支持统计引用接龙中的客户人数 | 配合 `scripts/wechat-jielong.py` 与 `wechat-bridge` |

安装 `pingan-life-benefit-curve` 的 Node 依赖（仓库未提交 `node_modules/`）：

```bash
cd skills/pingan-life-benefit-curve
npm install --no-save sharp
node scripts/self-test.cjs
```

### 2.5 网关零推理直发插件（`plugins/pingan-file-router/`）
- 通过 Hermes 原生 `post_gateway_admission` 钩子在消息进入主大模型推理之前介入拦截：
  - 普通闲聊、问答计算、包含指代词（如“刚才那份”）或仅问在售状态的请求会在 `< 1ms` 内直接放行（严格 Fail-open，不阻塞、不误拦）；
  - 疑似纯索要文件请求调用 `knowledge_search.py --route`（`gemini-decision-2`）；仅当明确判定为 `SEND_MEDIA_ONLY` / `SEND_OFFICIAL_MEDIA` 且目标附件路径真实存在时，直接在网关层返回 `MEDIA:` 附件，实现 **0 次主模型推理、0 推理 Token 秒发**。
- 部署至 `~/.hermes/plugins/pingan-file-router/`，并通过 `weixin-connect-worker.py` 在新同事扫码入驻时自动软链并启用。

### 3. 微信群桥接与桌面微信（`services/wechat-bridge/` & `services/wechat-selkies/`）
> 若分公司**无需在微信群里响应 `@助手` 或群打卡**，仅使用官方 `weixin` 单聊渠道或飞书机器人，可整体跳过这两个目录。

1. **配置桌面版微信（`services/wechat-selkies/`）**：
   ```bash
   cp services/wechat-selkies/.env.example services/wechat-selkies/.env
   # 编辑 .env 设置高强度 WECHAT_WEB_PASSWORD 与镜像标签
   docker compose -f services/wechat-selkies/compose.yaml up -d
   ```
   若宿主机同时启用了出站代理 TUN，按需部署 `wechat-selkies-egress.service`，确保容器网段 `172.30.249.0/24` 直连。
2. **配置群桥接服务（`services/wechat-bridge/`）**：
   ```bash
   cp services/wechat-bridge/config.example.json services/wechat-bridge/config.json
   # 填写 pelorus_url、mention_triggers、exclude_chats 等本地配置
   # 登录桌面微信后，推荐使用一键换号与密钥提取工具（自动提取全部 19 个 WCDB SQLCipher 密钥及零 ptrace 读取 V2 图片密钥，切勿提交至 Git）：
   sudo python3 services/wechat-bridge/rebind_account.py status
   # 如需彻底换绑桌面微信账号，可执行：
   sudo python3 services/wechat-bridge/rebind_account.py rebind
   # 也可单独提取 WCDB 密钥：
   sudo python3 services/wechat-bridge/wcdb_key_tool.py extract --output services/wechat-bridge/wcdb_keys.json
   ```
   准备好 `wcdb_keys.json` 后，`wcdb_reader.py` 会在运行时按文件修改时间按需自动解密 SQLCipher 4 + WAL 数据库到内存目录 `/dev/shm/wechat-bridge-ro`；`bridge.py` 内置拟人化收发节流与禁自动重试登录保护，并暴露 `127.0.0.1:18790` HTTP 接口（`/status`、`/send`、`/jielong`、`/jielong/cancel`）；确认路径匹配后部署 `wechat-bridge.service`（`systemd` 服务以 `ubuntu` 用户运行在 `/home/ubuntu/services/wechat-bridge`）。

#### 版本强依赖与解密兼容说明（重要）
- **已验证基线**：`ghcr.io/nickrunning/wechat-selkies@sha256:276a6d1afc2291471462a369560c6ff847c64c831d57cd321259f1ad479bb091`（内置 Linux 微信 `4.1.13.29` amd64）。
- **为什么高度依赖微信版本**：
  1. **密钥提取（`wcdb_key_tool.py`）**：依赖对微信主进程执行 ELF 静态分析并定位 `com.Tencent.WCDB.Config.Cipher` 及 Linux 微信 4.1+ 的 SQLCipher 4 内存结构（需手动运行一次 `extract`；换号、重登建新库或产生新分库时需重新提取）。
  2. **数据库与图片自动解密（`wcdb_reader.py`）**：强绑定 Linux 微信 4.1+ 的 SQLCipher 4 页格式（`4096 B` 页长、`80 B` reserve、AES-256-CBC + WAL 帧合并）、`zstd` 正文压缩、存储路径与表结构（`xwechat_files/.../db_storage/{contact,session,message/message_0.db,hardlink}`、`Msg_<md5>`、`Name2Id`、`image_hardlink_info_v4`），以及 V2 `.dat` 加密图片格式（`\x07\x08V2\x08\x07` + AES-ECB + tail XOR + `wxgf`/HEVC）。
- **运维约定**：生产环境已在 [.env.example](services/wechat-selkies/.env.example) 中锁定上述 `sha256` 镜像摘要，**切勿直接拉取 `:latest` 盲升**；若日后确需升级桌面微信版本，务必先在测试环境完整验证密钥提取、WCDB 读库与图片解码后再替换上线。

### 4. 运维脚本与定时任务（`scripts/`）
- **工作日打卡（`hermes-workday-checkin.py` / `.sh`）**：结合 [holiday-cn](https://github.com/NateScarlet/holiday-cn) 法定节假日日历自动判定工作日/补班/放假前一晚，向已绑定私聊微信（兼容带下划线的小写拼音档案名如 `zhang_san`）及 `BRIDGE_GROUPS` 指定群发送打卡提醒；部署前请修改脚本顶部的 `BRIDGE_GROUPS` 与路径配置。
- **周四周五扫码提醒（`hermes-saoma-reminder.py` / `.sh`）**：通过 `wechat-bridge`（`POST /send`）向目标团队群定时发送扫码提醒——每周四 `09:25` / `11:05` 提醒「高才」，每周五相同时间提醒「英才、优才」，并支持 `--mode preview/audit/send` 预演与巡检。
- **每日使用指南轮播（`hermes-daily-guide.py` / `.sh` & `daily-guide-assets/`）**：通过 `wechat-bridge`（`POST /send` + `preserve_newlines: true`）每周一至周五 `13:00` 按 5 大主题轮播发送小凤触发指南（周二合并增额寿/年金与重疾综合曲线，暂不含 PPT），生图类主题附带脱敏高清案例 PNG（6 张静态资产随仓库版本控制，零模型调用成本），支持 `--mode preview --all`、`--mode audit`、`--weekday`、`--chat`。
- **自助微信实名入驻（`weixin-connect-worker.py`）**：与 `skills/weixin-add-account` 配合，出码前先询问扫码人姓名并转为小写 `xing_ming` 拼音（重名自动 `_2` 避让，跳过则回退 `wechat-<id>`），默认配置 `deepseek-flash` 模型、自动继承主配置 `fallback_providers` 及 `GEMINI_API_KEY` / `DEEPSEEK_API_KEY`、写入中文 `profile describe` 备注、软链 5 套核心技能（`pingan-knowledge`、`pingan-life-benefit-curve`、`insurance-plan-infographic`、`weixin-add-account`、`nano-banana-ppt`）并热加载上线。
- **原生微信接龙（`wechat-jielong.py` / `hermes-golf-jielong.sh`）**：通过 `wechat-bridge`（`POST /jielong`、`GET /jielong`、`POST /jielong/cancel`）操作桌面版微信原生接龙表单发出可点击「参与接龙」的卡片，并持久化调度定时接龙队列；`golf-weekly` 子命令每周日自动生成下周一至下周日（`M.D～M.D`）的高尔夫练习接龙；`count` 子命令支持根据引用接龙精确汇总参与客户数（兼容 `+` / `＋` / `➕` 并自动忽略加号后无数字条目）。

建议通过 Hermes 定时任务或系统 Cron 按以下节奏触发（时区 `Asia/Shanghai`，共 7 项）：

| Cron 表达式 | 执行脚本 | 用途 |
| :--- | :--- | :--- |
| `0 0 * * *` | `scripts/hermes-workday-refresh.sh` | 零点判定当日是否为工作日/补班日 |
| `30 11,12 * * *` | `scripts/hermes-workday-checkin.sh` | 工作日 11:30 / 12:30 发送私聊及大群打卡提醒 |
| `0 19 * * *` | `scripts/hermes-workday-makeup-eve.sh` | 放假或调休补班前一晚提醒 |
| `0 12 * * 0` | `scripts/hermes-golf-jielong.sh` | 每周日 12:00 向高尔夫培训群发起下周整周接龙 |
| `25 9 * * 4,5` | `scripts/hermes-saoma-reminder.sh` | 每周四提醒高才、每周五提醒英才与优才早间 `09:25` 扫码 |
| `5 11 * * 4,5` | `scripts/hermes-saoma-reminder.sh` | 每周四提醒高才、每周五提醒英才与优才午间 `11:05` 扫码 |
| `0 13 * * 1-5` | `scripts/hermes-daily-guide.sh` | 周一至周五 `13:00` 向部门大群轮播小凤使用指南及案例图（不含 PPT） |

---

## 安全与敏感数据边界

以下运行时文件、个人会话与密钥**严格禁止提交到 Git**，并已在 `.gitignore` 中屏蔽：

| 类别 | 对应文件 / 目录 | 处理方式 |
| --- | --- | --- |
| 密钥与凭据 | `wcdb_keys.json`、`.env`、`~/.hermes/.env`、`auth.json`、`*.pem` | 本地生成/保管，仓库仅留 `.example` |
| 真实聊天记录与状态库 | `wechat_history.sqlite`、`state.db`、`wechat-selkies/config/` | 宿主机本地持久化，不入库 |
| 生成式检索索引 | `knowledge/pingan/knowledge.sqlite` | 通过 `--rebuild` 本地重建 |
| 多租户个人环境与偏好 | `~/.hermes/profiles/`、`wechat-bridge/config.json`、`cron/jobs.json` | 仅保留模板，真实群名/用户 ID 不入库 |
| 代理节点与订阅配置 | `/etc/sing-box/config.json` | 仅在架构文档中描述分流原理，不含节点链接 |
