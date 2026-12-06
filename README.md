# pingan-hermes-ops

平安保险 AI 助手项目**原创资产仓库**（已脱敏、可直接用于团队维护与异地分公司模块化复用）。  
本仓库仅收录团队原创开发的知识库、微信桥接服务、业务 Skills、自动化脚本与架构说明文档；上游框架（如 `hermes-agent`、`sing-box`、`wechat-selkies` 镜像）及运行时密钥/个人数据均不纳入版本控制。

> 全套架构、跨平台网络链路与分公司按需裁剪指南，请先阅读：[云主机架构与项目全景说明](docs/architecture/云主机架构与项目全景说明.md)

---

## 目录结构

```text
pingan-hermes-ops/
├── docs/architecture/          # 全景架构说明文档与 4 张高清架构图
├── knowledge/pingan/           # 平安业务知识库原文 + FTS5 检索引擎 (knowledge_search.py / AGENTS.md)
├── skills/                     # 团队原创业务 & 运维 Skills（6 套）
│   ├── pingan-knowledge/       # 知识库总控检索及 7 个业务子技能
│   ├── pingan-life-benefit-curve/   # 寿险/养老生存总利益曲线图生成器 (Node + sharp)
│   ├── insurance-plan-infographic/  # 保险方案/权益一页纸长图生成器 (Python + Pillow)
│   ├── pingan-product-pdf-to-md/    # 新产品条款/费率 PDF -> 结构化 MD 入库规范
│   ├── weixin-add-account/     # 自助扫码绑定微信独立 Hermes Profile 的运维技能
│   └── wechat-jielong/         # 微信群原生 `#接龙` 即时/定时发起技能
├── scripts/                    # 定时打卡、原生接龙与微信多租户自助接入脚本
└── services/
    ├── wechat-bridge/          # Docker 微信群消息监听、WCDB 解密读取与自动化回复桥接
    └── wechat-selkies/         # Docker 桌面版微信编排模板 (compose.yaml / .env.example / 路由策略)
```

---

## 本仓库不包含哪些部分

本仓库聚焦于**团队原创的业务知识、Skill、桥接代码与运维脚本**，不能单独直接构成一台可运行的完整主机，以下 4 类上游软件、宿主机配置与敏感运行态数据**有意未纳入本仓库**：

1. **上游 AI 框架与运行环境**：`hermes-agent` 本体及其官方 `weixin`（iLink）/ `feishu` 插件、Python / `uv`、Node.js、`sharp` / `Pillow` 依赖包、`ffmpeg`、`gdb` 以及渲染用思源中文字体文件（`NotoSansSC-VF.ttf` / `NotoSerifSC-VF.ttf`）。
2. **大模型接入与代理网络**：大模型 API Key（支持国产直连模型或海外模型）、`sing-box` 透明代理与订阅节点配置（若选国产模型或直接使用海外云主机，整套跨境代理均无需安装）。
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
- 包含条款、费率、代理人制度、客户权益、品牌宣传等 Markdown 与官方 PDF 原件，以及检索脚本 [knowledge_search.py](knowledge/pingan/knowledge_search.py)。
- 为减小仓库体积并保证索引环境一致，生成的 SQLite 数据库 `knowledge.sqlite` 已通过 `.gitignore` 排除。首次部署或更新文档后执行以下命令重建 FTS5 全文索引：

```bash
# 注意：knowledge_search.py 默认读取 /home/ubuntu/knowledge/pingan 路径；
# 若部署到其他目录，请按需调整脚本内的 ROOT 与 DB 常量。
python3 knowledge/pingan/knowledge_search.py --rebuild

# 检索测试
python3 knowledge/pingan/knowledge_search.py "盛世金越" --limit 5
python3 knowledge/pingan/knowledge_search.py "居家养老" --files
```

### 2. 原创业务 Skills（`skills/`）
| Skill 目录 | 用途 | 运行依赖 |
| --- | --- | --- |
| `pingan-knowledge` | 知识库路由、产品在售状态、核保/保单/红利/分红演示等 7 个子技能 | Python 3 + `knowledge.sqlite` |
| `pingan-life-benefit-curve` | 寿险/年金逐年利益曲线 PNG 生成与自测脚本 | Node.js + `sharp` |
| `insurance-plan-infographic` | 产品权益一页纸中文长图渲染 | Python 3 + `Pillow` + 思源黑/宋体 ([Noto CJK](https://github.com/notofonts/noto-cjk)：`NotoSansSC-VF.ttf` / `NotoSerifSC-VF.ttf`，或 `apt install fonts-noto-cjk`) |
| `pingan-product-pdf-to-md` | 保险条款与费率 PDF 逐页核对入库流程 | 知识库写入环境 + PDF 阅读工具 |
| `weixin-add-account` | 引导团队成员自助拉取微信绑定二维码并生成隔离 Profile | 配合 `scripts/weixin-connect-worker.py` |
| `wechat-jielong` | 群内按指令立即/定时发起、查询、取消原生 `#接龙` 卡片，并支持统计引用接龙中的客户人数 | 配合 `scripts/wechat-jielong.py` 与 `wechat-bridge` |

安装 `pingan-life-benefit-curve` 的 Node 依赖（仓库未提交 `node_modules/`）：

```bash
cd skills/pingan-life-benefit-curve
npm install --no-save sharp
node scripts/self-test.cjs
```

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
   # 登录桌面微信后，在宿主机提取本地 WCDB 解密密钥（需 GDB 与 root/ptrace 权限，切勿提交至 Git）：
   sudo python3 services/wechat-bridge/wcdb_key_tool.py extract --output services/wechat-bridge/wcdb_keys.json
   ```
   准备好 `wcdb_keys.json` 后，`wcdb_reader.py` 会在运行时按文件修改时间按需自动解密 SQLCipher 4 + WAL 数据库到内存目录 `/dev/shm/wechat-bridge-ro`；确认路径匹配后部署 `wechat-bridge.service`（`systemd` 服务以 `ubuntu` 用户运行在 `/home/ubuntu/services/wechat-bridge`）。

#### 版本强依赖与解密兼容说明（重要）
- **已验证基线**：`ghcr.io/nickrunning/wechat-selkies@sha256:276a6d1afc2291471462a369560c6ff847c64c831d57cd321259f1ad479bb091`（内置 Linux 微信 `4.1.13.29` amd64）。
- **为什么高度依赖微信版本**：
  1. **密钥提取（`wcdb_key_tool.py`）**：依赖对微信主进程执行 ELF 静态分析并定位 `com.Tencent.WCDB.Config.Cipher` 及 Linux 微信 4.1+ 的 SQLCipher 4 内存结构（需手动运行一次 `extract`；换号、重登建新库或产生新分库时需重新提取）。
  2. **数据库与图片自动解密（`wcdb_reader.py`）**：强绑定 Linux 微信 4.1+ 的 SQLCipher 4 页格式（`4096 B` 页长、`80 B` reserve、AES-256-CBC + WAL 帧合并）、`zstd` 正文压缩、存储路径与表结构（`xwechat_files/.../db_storage/{contact,session,message/message_0.db,hardlink}`、`Msg_<md5>`、`Name2Id`、`image_hardlink_info_v4`），以及 V2 `.dat` 加密图片格式（`\x07\x08V2\x08\x07` + AES-ECB + tail XOR + `wxgf`/HEVC）。
- **运维约定**：生产环境已在 [.env.example](services/wechat-selkies/.env.example) 中锁定上述 `sha256` 镜像摘要，**切勿直接拉取 `:latest` 盲升**；若日后确需升级桌面微信版本，务必先在测试环境完整验证密钥提取、WCDB 读库与图片解码后再替换上线。

### 4. 运维脚本与定时任务（`scripts/`）
- **工作日打卡（`hermes-workday-checkin.py` / `.sh`）**：结合 [holiday-cn](https://github.com/NateScarlet/holiday-cn) 法定节假日日历自动判定工作日/补班/放假前一晚，向已绑定私聊微信及 `BRIDGE_GROUPS` 指定群发送打卡提醒；部署前请修改脚本顶部的 `BRIDGE_GROUPS` 与路径配置。
- **自助微信入驻（`weixin-connect-worker.py`）**：与 `skills/weixin-add-account` 配合，为新同事创建独立 `~/.hermes/profiles/wechat-<hash>` 环境、配置 `SOUL.md` 与 `AGENTS.md` 软链并生成绑定二维码。
- **原生微信接龙（`wechat-jielong.py` / `hermes-golf-jielong.sh`）**：通过 `wechat-bridge`（`POST /jielong`、`GET /jielong`、`POST /jielong/cancel`）操作桌面版微信原生接龙表单发出可点击「参与接龙」的卡片，并持久化调度定时接龙队列；`golf-weekly` 子命令每周日自动生成下周一至下周日（`M.D～M.D`）的高尔夫练习接龙；`count` 子命令支持根据引用接龙精确汇总参与客户数（兼容 `+` / `＋` / `➕` 并自动忽略加号后无数字条目）。

建议通过 Hermes 定时任务或系统 Cron 按以下节奏触发（时区 `Asia/Shanghai`）：

| Cron 表达式 | 执行脚本 | 用途 |
| :--- | :--- | :--- |
| `0 0 * * *` | `scripts/hermes-workday-refresh.sh` | 零点判定当日是否为工作日/补班日 |
| `30 11,12 * * *` | `scripts/hermes-workday-checkin.sh` | 工作日 11:30 / 12:30 发送打卡提醒 |
| `0 19 * * *` | `scripts/hermes-workday-makeup-eve.sh` | 放假或调休补班前一晚提醒 |
| `0 12 * * 0` | `scripts/hermes-golf-jielong.sh` | 每周日 12:00 向高尔夫培训群发起下周整周接龙 |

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
