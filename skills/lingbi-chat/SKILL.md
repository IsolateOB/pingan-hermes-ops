---
name: lingbi-chat
description: >-
  通过纯 HTTP（REST + SSE）而非浏览器自动化，指导 agent 完成 lingbi.chat（灵笔 AI）
  从登录（企业管理员群聊统一模式 & iLink 个人私聊隔离模式）、微信群 wxid / 个人账号多人设绑定、
  读取成员/人设/选题/企业灵感、素材文件转企业灵感（PDF/DOCX/MD/TXT/HTML）、
  群内图片上传/管理企业图片库（单图/多图上传、查询、删除与成稿配图）、
  群内单人/全员出稿与内容分发（分配至员工账号 + 导出“人设名_标题.txt”发微信），
  到个人工作台修改公司下发文章的全链路操作。
  Use when the user asks to log into lingbi.chat, bind personas to a WeChat account or lingbi account,
  upload/convert material files into enterprise favorites, save/upload/manage images in the enterprise image library,
  browse topics, draft/revise or batch-generate articles,
  manage company profile/templates/personas, or distribute content in the WeChat group "凤鸣自媒体" or iLink DM.
---

# lingbi.chat 纯收发包全链路自动化

本技能封装了 `lingbi.chat`（灵笔 AI）企业版与个人工作台的完整 **纯 HTTP（REST + SSE）** 接口与命令行工具 [lingbi_cli.py](./scripts/lingbi_cli.py)，全程**无需打开浏览器、无验证码、无扩展依赖**。详细接口字段与返回结构见 [api-reference.md](./references/api-reference.md)。

> [!IMPORTANT]
> **范围说明**：`lingbi.chat` 后端的“内容分发”是**企业向内部成员账号下发草稿/灵感**（无直连小红书/抖音/公众号的自动发布 API）。配合 `export-articles` / `group-single-article --out-dir` / `followup-draft --out-dir`，可将文案导出为 `{人设名}_{标题}.txt` 文件发到微信群或私聊直接复制发布。

---

## 1. 运行环境与双模式隔离机制

- **Linux 云端 Hermes 环境**：
  ```bash
  python3 /home/ubuntu/.hermes/skills/lingbi-chat/scripts/lingbi_cli.py <子命令>
  ```
- **Windows 本机环境**（切勿运行裸 `python`，必须走 `uv run`）：
  ```powershell
  $CLI = "d:\cloud\平安\.agents\skills\lingbi-chat\scripts\lingbi_cli.py"
  uv run --no-project --with httpx python $CLI <子命令>
  ```

### 自动按模式隔离会话与凭据（防串号铁律）

| 模式 | 触发环境 | 使用的灵笔账号 | 会话与绑定文件存储路径 |
|---|---|---|---|
| **模式 A：微信群「凤鸣自媒体」/ 主控** | 无 `profiles/<name>` 的 `HERMES_HOME` | 统一使用管理员企业账号 | `~/.config/lingbi-cli/{session,bindings}.json`（Windows: `%LOCALAPPDATA%\lingbi-cli\`），管理员 `.env` 仅放在该目录下 |
| **模式 B：iLink 个人微信私聊** | `HERMES_HOME=.../profiles/<name>` | **强制使用用户本人灵笔账号（绝不读取管理员会话或 `.env`！）** | `$HERMES_HOME/lingbi/{session,bindings}.json`（目录 `0700`、文件 `0600`） |

- 会话内含约 **14 天有效**的 `quill_refresh` Cookie 与当前 `access_token`（15 分钟自动静默续签），**绝不落盘密码**。
- **共享目录卫生**：`/home/ubuntu/.hermes/skills/lingbi-chat/` 下禁止放置任何 `.env` 或真实凭据。
- **网络预检**：在代理路由器环境下可先跑 `check-network` 确认 `lingbi.chat` 未被解析到 `198.18.x.x` Fake-IP。

---

## 2. 模式 A：微信群「凤鸣自媒体」协作规范（管理员统一账号）

> [!CAUTION]
> **作用域与回复规范**：仅在微信群 **`凤鸣自媒体`**（或主控/管理员会话）中执行企业级写操作。群聊回复一律使用**自然口语化纯文本（禁止 Markdown、表格、代码块）**，且**严禁把内部 `wxid` 输出到群回复中**。

### 场景 1：成员在群里要一篇个人文案（`wxid` ↔ 多人设绑定 + 未绑定主动提示）
群消息上下文格式为 `[昵称 | wxid:xxx]: ...`（`wxid` 仅用于传给 CLI）。当成员说“随便选个选题，发我一篇文章”或按自己人设写一篇时：

```bash
CLI="python3 /home/ubuntu/.hermes/skills/lingbi-chat/scripts/lingbi_cli.py"
TS=$(date +%s)
$CLI group-single-article --wxid "<wxid>" --random-topic --out-dir /tmp/lingbi_grp_${TS}
```
- 若成员指定了选题，去掉 `--random-topic` 改为 `--topic-title "<选题标题>"`；若指定了某个人设或别名，加上 `--persona "<人设名或别名>"`。
- **退出码 `4`（`unbound_wechat`，未绑定）**：**严禁硬猜别人的人设！**直接用自然纯文本礼貌提示对方这个微信号还没绑定灵笔人设，把返回 JSON 里的 `available_personas[]`（人设名）列出来让他挑，并告诉他可以绑多个人设、顺便定一个默认人设。等对方回复后执行绑定再出稿：
  ```bash
  $CLI bind-wechat "<wxid>" "<persona_id或人设名>" --name "<微信昵称>" --default   # 追加其它人设时去掉 --default，可用 --alias "别名1,别名2"
  ```
- **退出码 `2`（`ambiguous_multiple_personas`，多人设未定默认）**：把对方已绑定的 `personas[]` 列出来，问本次用哪一个、要不要顺便设为默认。
- **退出码 `3`（`no_topics_available`）**：根据人设信息现场自拟一个 `--topic-title` 再调用 `group-single-article`。
- **退出码 `0`（成功）**：先用简短口语说明选题和消保合规提醒（如有“转让变现/额外财务回报”等风险词），末尾单独一行输出 `media_line`（`MEDIA:/tmp/lingbi_grp_<ts>/<人设名>_<标题>.txt`）。

管理群绑定常用命令：`resolve-wechat <wxid>`、`list-wechat-bindings [--wxid <wxid>]`、`unbind-wechat <wxid> [--persona <id>] [--alias <别名>]`。

### 场景 2：群里上传素材文件 → 转为企业灵感
当成员上传文件并 `@小凤` 要求加入/转为企业灵感时，桥接会自动把文件保存在 `/home/ubuntu/services/wechat-selkies/config/inbox/...`：
```bash
python3 /home/ubuntu/.hermes/skills/lingbi-chat/scripts/lingbi_cli.py ingest-file "<inbox绝对路径>"
```
- 自动支持 `.pdf`（`pdftotext -layout` / `pymupdf`）、`.docx`（标准库解析正文与表格）、`.md` / `.txt` / `.csv` / `.json`、`.html` / `.htm`。
- 自动去掉桥接添加的时间戳哈希前缀（及 `doc_<hex>_` 前缀）并做标题查重（已存在返回 `skipped_duplicate`；确需强制加 `--allow-duplicate`）。
- 回复示例（纯文本）：`好啦，已经把《xxx》加进企业灵感库了，共 3623 字~`

### 场景 2B：群里发图片 → 存入 / 查看 / 删除企业图片库
注意区分：**文档/链接**进「企业灵感库」（`ingest-file` / `add-favorite-url`），**图片/照片**进「企业图片库」（`upload-images`）。

> [!IMPORTANT]
> **批量存图与原图铁律（必读）**：
> 1. **切勿只看默认最近 10 条上下文！** 群里发图经常一次连发 10–30+ 张，默认上下文窗口可能截断早期图片。
> 2. **切勿直接上传默认的预览中图（`1280×1920`）！** 微信 PC 默认只缓存在线压缩中图（`.dat`），即使发送方勾选了原图，未压缩真原图（`*_h.dat`，通常 4–10 MB）也需通过桥接接口主动触发微信客户端拉取。

- **群聊批量/原图存图（首选，一键拉全 + 拉真原图 + 自动分片上传）**：
  ```bash
  CLI="python3 /home/ubuntu/.hermes/skills/lingbi-chat/scripts/lingbi_cli.py"
  # 1) 默认拉取群里最新一整批连续发图（突破 10 条上下文限制），自动触发下载全部 *_h.dat 真原图并分片入库：
  $CLI upload-images --from-chat "凤鸣自媒体"

  # 可选：若只要某位成员发的图，加 --sender；若想先确认张数和分辨率再传，先加 --dry-run 核对：
  $CLI upload-images --from-chat "凤鸣自媒体" --sender "随雯雯" --dry-run
  $CLI upload-images --from-chat "凤鸣自媒体" --sender "随雯雯"
  ```
  - 底层调用 `POST http://127.0.0.1:18790/images/fetch-originals`（支持 `chat` / `limit` / `sender` / `hours` / `burst_only`），解密所有真原图后由 `upload-images` 自动按每批 ≤3 张 / ≤18 MB 分片上传，不会触发大包超时或 413。
  - 若返回结果里存在 `compressed_only_count > 0`（例如发图时本身未勾选“原图”或拉取超时），如实告知总张数及其中多少张为真原图即可。
- **直接上传指定本地图片文件**（单张引用图、或自己本地生成的配图）：
  - 注意：若上下文中该图片标注了 `存在约 X MB 未下载真原图`，仍应先用 `--from-chat` 或 `POST http://127.0.0.1:18790/images/fetch-originals` 拉取真原图后再上传。
  ```bash
  CLI="python3 /home/ubuntu/.hermes/skills/lingbi-chat/scripts/lingbi_cli.py"
  $CLI upload-images "<图片1绝对路径>" ["<图片2绝对路径>" ...]   # 自动识别 MIME 并按大文件安全分片上传
  $CLI images --page-size 24                                    # 查看企业图片库（获取 image id）
  $CLI delete-image <image_id>                                  # 删除误传或不需要的企业图片
  ```
- 成稿使用企业图片库配图时，在 `generate-articles` 或 `update-article` 传入 `--image-source company --company-image-id <image_id>`。
- 回复示例（纯文本）：`好啦，已经把这 21 张原图全部存进企业图片库啦，后续排版配图可以直接选用~`

### 场景 3：查选题 / 查企业灵感 / 查人设 / 查写作风格
```bash
CLI="python3 /home/ubuntu/.hermes/skills/lingbi-chat/scripts/lingbi_cli.py"
$CLI topics --page-size 20          # 查企业选题（可加 --keyword）
$CLI list-favorites                 # 查企业灵感（可加 --title）
$CLI personas                       # 查已分配员工人设
$CLI prompts                        # 查写作风格 prompt_id
```

### 场景 4：生成样稿与修改（全员分发前置）
1. 按基准员工从 `personas`（或发信人 `resolve-wechat`）找到 `(member_user_id, persona_id)`。
2. 调用 SSE 生成样稿（`--favorite-ids` 最多 2 条）：
   - **支持直接自拟新选题**：只需**省略 `--source-topic-id`**，传 `--source-topic-title "<自拟选题标题>"` 与可选 `--source-topic-content "<背景说明/切入角度>"`（长文本改用 `--source-topic-content-file`）；`followup-sample` 同样适用。
   - **复用企业选题库已有选题**：加上 `--source-topic-id <tid>` 即可。
   ```bash
   # 示例 A：自拟新选题（省略 --source-topic-id）
   $CLI generate-sample \
     --first-employee-user-id <uid> --first-persona-id <pid> \
     --source-topic-title "<自拟选题标题>" \
     --source-topic-content "<背景说明/切入角度（可选）>" \
     --prompt-id <prompt_id> --favorite-ids "<fid1,fid2>" \
     --out /tmp/lingbi_sample_<ts>.json

   # 示例 B：复用选题库已有选题（传入 --source-topic-id）
   $CLI generate-sample \
     --first-employee-user-id <uid> --first-persona-id <pid> \
     --source-topic-id <tid> --source-topic-title "<选题标题>" \
     --prompt-id <prompt_id> --favorite-ids "<fid1,fid2>" \
     --out /tmp/lingbi_sample_<ts>.json
   ```
3. **消保合规自检**：若样稿出现“转让变现”“额外财务回报”“高保费捆绑”“上市辅导”等风险表述，先提示或用 `followup-sample` 洗稿后再确认。

### 场景 5：一键全员内容分发（灵笔账号下发 + `.txt` 发群）
```bash
CLI="python3 /home/ubuntu/.hermes/skills/lingbi-chat/scripts/lingbi_cli.py"

# 1) 确认样稿，创建生产批次，记下返回的 id (<production_id>)
#    - 自拟新选题：省略 --source-topic-id；复用已有选题：额外加 --source-topic-id <tid>
$CLI create-production \
  --first-employee-user-id <uid> --first-persona-id <pid> \
  --source-topic-title "<选题标题>" \
  --source-topic-content "<背景说明/切入角度（可选）>" \
  --prompt-id <prompt_id> --favorite-ids "<fid1,fid2>" \
  --sample-file /tmp/lingbi_sample_<ts>.json

# 2) 按全员最新有效人设批量创建并自动并发 SSE 生成正文（已自动按成员去重，约 11 秒出全员文案）
$CLI generate-articles <production_id> --all-personas --image-source none

# 3) 分配至全部未分配员工账号，并导出「人设名_标题.txt」纯文本文件
$CLI assign-articles <production_id> --all-unassigned --export-dir /tmp/lingbi_exports/prod_<production_id>
```
- **仅补发已生成批次的 txt 到群里**：`$CLI export-articles <production_id> --out-dir /tmp/lingbi_exports/prod_<production_id>`
- **群聊回复格式**：先简述分给了哪几位伙伴（如有尚未配置人设的成员温和提醒），末尾**单独逐行输出**全部 `MEDIA:/tmp/lingbi_exports/prod_<production_id>/<人设名>_<标题>.txt`。

---

## 3. 模式 B：iLink 个人微信私聊规范（本人账号 + 工作台改稿）

> [!CAUTION]
> **隔离铁律**：在 iLink 私聊中，**严禁**借用管理员账号或读取共享 `.env`。聚焦本人灵笔号登录、多人设绑定、**查看/修改公司下发的文章**（及按需单出一篇稿件），不涉及朋友圈文案或个人灵感库。

### B1. 首次登录（未登录时向用户要自己的账号）
当命令报错 `Not logged in (profile_mode=isolated_profile, ...)` 时，礼貌请用户提供**他自己的灵笔（lingbi.chat）手机号和密码**（提醒密码不会明文落盘，仅换取约 14 天有效凭证），然后执行：
```bash
CLI="python3 /home/ubuntu/.hermes/skills/lingbi-chat/scripts/lingbi_cli.py"
$CLI login --phone "<用户手机号>" --password "<用户密码>" --account "凤鸣九霄家族办公室"
```
- 登录后会自动同步该账号下全部非系统人设到 `$HERMES_HOME/lingbi/bindings.json`（1 个人设自动设默认；多个人设返回 `needs_default_selection: true`，主动列出请用户定默认或起别名）。

### B2. 本人账号与多人设绑定
```bash
$CLI my-personas                                                    # 查看本人全部人设与绑定状态
$CLI sync-personas                                                  # 网页端变动后重新同步
$CLI bind-persona "<persona_id或人设名>" --default --alias "别名"   # 设默认/加别名（可加 --sync-server-default）
$CLI unbind-persona "<persona_id或别名>" [--alias "别名"]            # 移除别名或解绑
$CLI list-bindings                                                  # 查看绑定关系
$CLI resolve-persona [--persona "<id|人设名|别名>"]                 # 检查命中人设
```

### B3. 查看并修改公司下发的文章（工作台主流程）
```bash
TS=$(date +%s)
# 1) 列出公司下发给自己的文章（记下 creation_id 与标题）
$CLI assigned-creations

# 2) 把选中的下发文章打开为可编辑工作台草稿（返回 draft_id）
$CLI open-assigned-draft <creation_id> --out /tmp/lingbi_dm_${TS}.json

# 3) 按用户的修改意见追问改稿，并导出「人设名_标题.txt」发回私聊
$CLI followup-draft <draft_id> --draft-file /tmp/lingbi_dm_${TS}.json --message "<修改意见>" --out /tmp/lingbi_dm_${TS}.json --out-dir /tmp/lingbi_dm_${TS}
```
- 回复末尾单独一行输出 `media_line`（`MEDIA:/tmp/lingbi_dm_<ts>/<人设名>_<标题>.txt`）。

### B4. 按需单出新文章（如“随便选个选题，发我一篇文章”）
```bash
TS=$(date +%s)
$CLI draft-article --random-topic --out /tmp/lingbi_dm_${TS}.json --out-dir /tmp/lingbi_dm_${TS}
```
- 指定人设加 `--persona "<人设名或别名>"`；指定新选题改用 `--topic-title "<选题标题>"`。
- 退出码 `2`（多人设未定默认）：列出 `personas[]` 让用户选；退出码 `3`（暂无选题）：按 `persona.intro` / `persona.tags` 自拟 `--topic-title` 重试。

---

## 4. 通用 CLI 速查

| 分类 | 命令 |
|---|---|
| 会话与网络 | `check-network`、`whoami`、`refresh`、`login --account "凤鸣九霄家族办公室"`、`switch-account --account-id <id>`、`logout`（**日常勿调！**） |
| 群 `wxid` 人设绑定 | `bind-wechat`、`unbind-wechat`、`list-wechat-bindings`、`resolve-wechat`、`group-single-article` |
| 个人账号多人设绑定 | `my-personas`、`sync-personas`、`bind-persona`、`unbind-persona`、`list-bindings`、`resolve-persona` |
| 工作台与个人创作 | `assigned-creations`、`open-assigned-draft`、`followup-draft`、`my-topics`、`draft-article` |
| 企业上下文 | `workspace`、`personas`、`topics`、`prompts`、`images`、`upload-images`、`delete-image` |
| 画像与模板 | `get-profile`、`update-profile --file <json>`、`list-templates`、`create-template`、`update-template`、`delete-template`、`update-persona <id> --file <json>` |
| 企业内容生产与分发 | `list-productions`、`get-production`、`generate-sample`、`followup-sample`、`create-production`、`generate-articles`（自动并发 SSE）、`update-article`、`regenerate-article`、`delete-article`、`assign-articles`（支持 `--export-dir` / `--dry-run`）、`export-articles` |
| 企业灵感库 | `ingest-file`、`list-favorites`、`add-favorite-url`、`add-favorite-manual`、`update-favorite`、`delete-favorite`、`distribute-favorites`（支持 `--dry-run`） |

> [!WARNING]
> - 重复调用 `distribute-favorites` 会向每位接收成员再次新增重复条目，正式下发前先确认目标人员与 ID。
> - `generate-articles` 的后端占位接口不会自动触发 LLM，但新版 `lingbi_cli.py` 已内置自动并发调用 SSE `regenerate`（如需仅创建占位可加 `--no-stream`）。
> - 日常任务结束后**不要调用 `logout`**，否则会销毁持久化 Cookie。
