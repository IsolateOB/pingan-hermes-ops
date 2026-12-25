# lingbi.chat 纯 HTTP 接口参考文档（脱敏版）

> 基础地址：`https://lingbi.chat`  
> API 前缀：`/api/v1`  
> 后端框架：FastAPI（REST JSON + SSE 流式响应）  
> 静态资源 OSS：`https://lingbi-static.oss-cn-hangzhou.aliyuncs.com/...`

所有非 SSE JSON 响应均遵循统一信封结构：

```json
{
  "success": true,
  "data": { ... },
  "error": null,
  "meta": null
}
```

失败时 `success: false`，`error` 结构为 `{ "code": "...", "message": "...", "details": ... }`。

常见 HTTP 状态码：
- `401`：`access_token` 缺失/过期（`auth.unauthorized`）→ 使用 `quill_refresh` Cookie 调用 `POST /api/v1/auth/refresh` 续签。
- `403`：无权限或生成额度/VIP 受限。
- `422`：请求体校验失败（`common.validation_error`，`error.details.errors[]` 给出精确缺失字段 `loc` 与 `msg`）。

---

## 1. 认证与空间选择

| Method | Path | Content-Type / 鉴权 | 说明 |
|---|---|---|---|
| `POST` | `/api/v1/auth/login` | `application/x-www-form-urlencoded` | 字段：`username`（手机号/邮箱）、`password`。多账号用户返回 `status: "account_selection_required"`、`selection_token` 及 `accounts[]`。 |
| `POST` | `/api/v1/auth/select-account` | `application/json` | Body：`{ "selection_token": "...", "account_id": 898 }`。返回 `access_token`（JWT，`expires_in: 900`）并写入 `HttpOnly; Secure; SameSite=lax` Cookie `quill_refresh`（`Max-Age=1209599`，约 14 天）。 |
| `POST` | `/api/v1/auth/refresh` | Cookie: `quill_refresh` | 返回新的 `{ access_token, token_type, expires_in: 900 }`。 |
| `GET` | `/api/v1/auth/me` | `Bearer <access_token>` | 返回当前用户信息、`company_id`、`company_role`、VIP 状态。 |
| `GET` | `/api/v1/auth/accounts` | `Bearer <access_token>` | 列出当前手机号关联的所有账号（个人版与企业版）。 |
| `POST` | `/api/v1/auth/switch-account` | `Bearer` + JSON | 在已登录状态下切换账号。 |
| `POST` | `/api/v1/auth/logout` | `Bearer` / Cookie | 退出登录并使服务端会话失效。 |

> 其余认证接口：`POST /api/v1/auth/register`、`POST /api/v1/auth/send_sms_code`、`POST /api/v1/auth/login/sms`、`POST /api/v1/auth/change-password/verify`、`POST /api/v1/auth/change-password`、`POST /api/v1/auth/forgot-password/verify`、`POST /api/v1/auth/forgot-password/reset`。

### 典型 `accounts[]` 返回项结构
```json
{
  "id": 898,
  "phone": "17768013126",
  "company_id": 16,
  "company_name": "凤鸣九霄家族办公室",
  "company_role": "admin",
  "account_label": "凤鸣九霄家族办公室"
}
```

---

## 2. 企业上下文与素材库

| Method | Path | Query / Body | 说明 |
|---|---|---|---|
| `GET` | `/api/v1/company/current` | — | 企业资料、席位数、`members[]`（`user_id`/`phone`/`display_name`/`company_role`）、`pending_invitations[]`。 |
| `PATCH` | `/api/v1/company/current` | JSON `{ name?, description? }` | 更新企业基础资料。 |
| `GET` | `/api/v1/company/current/employee-personas` | — | 全部员工人设列表，关键字段：`persona_id`（int，传递时转为字符串）、`member_user_id`、`template_name`、`nickname`、`name`、`description`、`introduction[]`、`tags[]`、`expression[]`。 |
| `POST` | `/api/v1/company/current/employee-personas/preview` | JSON | 预览生成的员工人设。 |
| `POST` | `/api/v1/company/current/employee-personas/confirm` | JSON | 确认保存员工人设。 |
| `PATCH`/`DELETE` | `/api/v1/company/current/employee-personas/{persona_id}` | JSON / — | 更新或删除员工人设。 |
| `GET` | `/api/v1/company/current/persona-templates` | — | 企业人设模板列表。 |
| `POST`/`PATCH`/`DELETE` | `/api/v1/company/current/persona-templates[/{template_id}]` | JSON `{ name, business_focus_index, target_user_index, kos_persona_index }` | 创建/更新/删除人设模板；各 `*_index` 为指向 `overall-profile` 对应数组的 **0-based 下标**。 |
| `GET`/`PUT`/`DELETE` | `/api/v1/company/current/overall-profile` | JSON `{ business_focuses[], target_users[], marketing_messages[], kos_personas[] }` | 查询/保存/清空企业整体画像；`target_users[].audience_type` 枚举为 `"decision_maker" \| "end_user"`，`marketing_messages[].level` 枚举为 `"primary" \| "secondary"`。 |
| `GET`/`POST`/`DELETE` | `/api/v1/company/current/overall-profile/materials[/{material_id}]` | multipart / — | 管理企业画像知识库素材（OSS Markdown 等）。 |
| `POST` | `/api/v1/company/current/overall-profile/parse` | JSON | 解析素材并更新企业整体画像。 |
| `POST` | `/api/v1/company/current/invitations` | JSON `{ invitee_phone, display_name }` | 邀请企业成员。 |
| `POST` | `/api/v1/company/current/invitations/{invitation_id}/revoke` | — | 撤销邀请。 |
| `PATCH` | `/api/v1/company/current/members/{user_id}` | JSON | 更新成员角色/信息。 |
| `POST` | `/api/v1/company/current/members/{user_id}/remove` | — | 移除成员。 |
| `GET` | `/api/v1/company/topics` | `page`, `page_size`, `keyword` | 企业选题库。 |
| `GET` | `/api/v1/company/images` | `page`, `page_size` | 企业图库列表。 |
| `POST` | `/api/v1/company/images` | `multipart/form-data`（字段 `files`） | 上传图片至企业图库。 |
| `DELETE` | `/api/v1/company/images/{image_id}` | — | 删除企业图库图片。 |
| `GET` | `/api/v1/user/topic-prompts` | — | 写作风格列表（`prompts[]`: `{ id, name }`，如 `1` 常规、`2` 讲故事、`7` 经验权威等）。 |
| `GET` | `/api/v1/hot-covers/random` | — | 随机获取一张平台热门封面。 |

---

## 3. SSE 流式协议（样稿生成 / 样稿追问修改 / 单篇重生成）

- 请求头：`Accept: text/event-stream`、`Authorization: Bearer <access_token>`、`Content-Type: application/json`。
- 已知事件名（`event:` 行）：`start`、`delta`、`success`、`error`、`done`。
- 终止事件：`done` 或 `error`。
- `data:` 行 JSON 载荷：
  - `delta` / `success`：`{ "title": "<最新标题>", "content": "<最新正文>" }`
  - `error`：`{ "message": "<错误说明>" }`
- 只有收到 `success` 事件才算生成完整成功；调用前应先检查 HTTP 状态码（例如 `403` 代表无可用生成次数/VIP）。

---

## 4. 流程 A：企业内容生产与文章分发

### 通用样稿参数对象
```json
{
  "source_topic_id": 1112,
  "source_topic_title": "选题标题",
  "source_topic_content": "补充背景内容",
  "prompt_id": 1,
  "first_employee_user_id": 931,
  "first_persona_id": "1317",
  "favorite_ids": []
}
```
> 注意：`favorite_ids` 前端最多传 2 条（`.slice(0, 2)`）；`first_persona_id` 为字符串。

### 端点列表

| 步骤 | Method | Path | Body / 说明 |
|---|---|---|---|
| 1. 生成样稿 | `POST` | `/api/v1/company/content-productions/sample/generate` | **SSE**。Body 为上方通用样稿参数对象。 |
| 2. 修改样稿 | `POST` | `/api/v1/company/content-productions/sample/follow-up` | **SSE**。在通用参数基础上增加 `message`、`previous_ai_title`、`previous_ai_content`。 |
| 3. 确认并创建批次 | `POST` | `/api/v1/company/content-productions` | JSON。在通用参数基础上增加 `sample_title`、`sample_content`。返回含 `id` 的批次对象。 |
| 4. 批量创建员工文章占位 | `POST` | `/api/v1/company/content-productions/{production_id}/articles/generate` | JSON：`{ "image_source": "none"\|"platform"\|"company", "company_image_id"?: int, "targets": [{ "employee_user_id": int, "persona_id": str }] }`。`company_image_id` 仅在 `image_source=="company"` 时携带。**注意：该接口只创建 `status: "generating"` 占位记录，不自动触发 LLM；须立即并发调用步骤 6 的 SSE 接口才真正生成正文！**（`lingbi_cli.py generate-articles` 已内置自动去重与并发 SSE。） |
| 5. 编辑单篇 | `PATCH` | `/api/v1/company/content-productions/{production_id}/articles/{article_id}` | JSON：`{ "title", "content", "image_source", "company_image_id"? }`。 |
| 6. 生成 / 重生成单篇正文 | `POST` | `/api/v1/company/content-productions/{production_id}/articles/{article_id}/regenerate` | **SSE**。首次生成（占位行）与后续重生成均调用此接口流式写入正文并推进状态。 |
| 7. 删除单篇 | `DELETE` | `/api/v1/company/content-productions/{production_id}/articles/{article_id}` | 返回更新后的批次对象。 |
| 8. 分发文章给员工 | `POST` | `/api/v1/company/content-productions/{production_id}/articles/assign` | JSON：`{ "article_ids": [677, ...] }`。返回 `data.items[]`：`{ article_id, success, creation_id, error_message }`。 |
| 查询批次列表 | `GET` | `/api/v1/company/content-productions` | Query：`page`, `page_size`, `keyword`。 |
| 查询批次详情 | `GET` | `/api/v1/company/content-productions/{production_id}` | 返回样稿及全部 `articles[]`（含 `status`, `assigned_creation_id`, `assigned_at`）。 |
| 员工端收稿验收 | `GET` | `/api/v1/creations/assigned-by-company` | 接收到的文章以 `source: "company_assignment"`、`status: "draft"` 出现在此列表。 |

### `image_source` 枚举
- `"none"`：不配图
- `"platform"`：平台配图（按人设自动匹配封面）
- `"company"`：企业图库（必须同时传入 `company_image_id`）

---

## 5. 流程 B：企业灵感/素材直接下发

| Method | Path | Query / Body | 说明 |
|---|---|---|---|
| `GET` | `/api/v1/company/favorites` | `title?` | 企业灵感列表。 |
| `GET` | `/api/v1/company/favorites/{favorite_id}` | — | 企业灵感详情。 |
| `POST` | `/api/v1/company/favorites` | `{ "url": "..." }` | 按链接抓取添加企业灵感。 |
| `POST` | `/api/v1/company/favorites/manual` | `{ "title": "...", "description": "..." }` | 手动添加企业灵感。 |
| `PUT` | `/api/v1/company/favorites/{favorite_id}` | `{ "title": "...", "description": "..." }` | 更新企业灵感。 |
| `DELETE` | `/api/v1/company/favorites/{favorite_id}` | — | 删除企业灵感。 |
| `POST` | `/api/v1/company/favorites/distribute` | `{ "favorite_ids": [...], "target_mode": "selected"|"all", "member_user_ids": [...] | null }` | 下发给成员。`target_mode=="all"` 时 `member_user_ids` 传 `null`。返回 `{ "created_count": <int> }`。**注意：重复下发会再次新增重复条目！** |
| `GET` | `/api/v1/favorites` | — | 员工端收件验收，企业下发条目显示 `author_name: "公司下发"`。 |

---

## 6. 个人工作台改稿与多人设绑定端点（iLink 私聊模式）

### 个人人设与绑定
- `GET /api/v1/persona/all`：返回 `{ personas: [...], total }`；**`user_id !== null`** 的条目为当前账号自有/企业分配人设（`user_id === null` 为系统示例人设）。
- `PATCH /api/v1/persona/{persona_id}/set-default`：在服务端将指定人设设为默认。
- 个人工作台推荐选题：`GET /?personaId=<pid>`（携带登录态），Next.js RSC 载荷中含有 `"personaTopics":[...]`。

### 个人工作台草稿与流式改稿
| 步骤 | Method | Path | Body / 说明 |
|---|---|---|---|
| 1. 打开下发文章为草稿 | `POST` | `/api/v1/project-drafts/from-creation` | `{ "creation_id": int }`，返回 `{ id, ... }` |
| 2. 查询草稿详情 | `GET` | `/api/v1/project-drafts/{draft_id}` | 返回 `persona_id`、`topic_id`、`prompt_text`、`prompt_id`、`favorite_ids`、`title`、`content` |
| 3. 新建草稿 | `POST` | `/api/v1/project-drafts` | `{ "persona_id": str, "topic_id": int \| null, "prompt_text": str, "prompt_id": int \| null, "favorite_ids": int[] }` |
| 4. 生成/追问正文 | `POST` | `/api/v1/content/project-drafts/{draft_id}/generation-session` | **SSE**（事件：`start` / `delta` / `message` / `success` / `error` / `done`）。首次生成：`{ "type": "initial_generate", "persona_id", "topic_title", "prompt_id", "favorite_ids", "topic_id"? }`；追问修改：`{ "type": "follow_up", ..., "message", "previous_ai_title", "previous_ai_content" }` |

### 其余可用端点概览
- **个人人设管理**：`GET /api/v1/persona/current`、`POST /api/v1/persona/generate_details`、`POST /api/v1/persona/save`、`PATCH/DELETE /api/v1/persona/{persona_id}`
- **我的作品 / 灵感**：`GET /api/v1/creations/mine`、`POST /api/v1/creations`、`GET/PUT/DELETE /api/v1/creations/{creation_id}`、`POST /api/v1/favorites`、`POST /api/v1/favorites/manual`、`GET/PUT/DELETE /api/v1/favorites/{favorite_id}`
- **通知 / 助手 / 用户 / 支付 / 企业申请**：`GET /api/v1/notifications`、`GET /api/v1/notifications/unread-count`、`POST /api/v1/notifications/read-all`、`GET /api/v1/notifications/{notification_id}`、`POST /api/v1/assistant/qa`（SSE）、`GET/PATCH /api/v1/user/info`、`POST /api/v1/user/info/avatar`（multipart）、`GET/PUT /api/v1/user/topic-prompts`、`GET /api/v1/orders`、`POST /api/v1/pay/native`、`GET /api/v1/pay/native/status`、`POST /api/v1/pay/notify/native`、`POST /api/v1/company/applications`

---

## 7. `lingbi_cli.py` 扩展工具与状态隔离

- **状态隔离目录**：
  - 主控 / 微信群 `凤鸣自媒体`：`~/.config/lingbi-cli/{session,bindings}.json`（Windows: `%LOCALAPPDATA%\lingbi-cli\`），管理员 `.env` 仅可放在该目录，禁止放在共享技能目录。
  - Hermes iLink 独立 Profile（`HERMES_HOME=.../profiles/<name>`）：`$HERMES_HOME/lingbi/{session,bindings}.json`（目录 `0700`、文件 `0600`），完全不读取共享技能 `.env`。
- **微信群 `wxid` ↔ 多人设绑定命令**：`bind-wechat`、`unbind-wechat`、`list-wechat-bindings`、`resolve-wechat`（未绑定退出码 `4`，多人设未定默认退出码 `2`）、`group-single-article`。
- **个人账号多人设绑定命令**：`my-personas`、`sync-personas`、`bind-persona`、`unbind-persona`、`list-bindings`、`resolve-persona`。
- **工作台与单人创作命令**：`open-assigned-draft`、`followup-draft`、`my-topics`、`draft-article`（支持 `--random-topic`、`--persona`、`--out`、`--out-dir`）。
- **`ingest-file <path>`**：自动剥离 `wechat-bridge` 前缀与 `doc_<hex>_` 前缀，查重后写入企业灵感库 `/api/v1/company/favorites/manual`。
- **`images` / `upload-images <img1> [img2 ...]` / `delete-image <image_id>`**：查询、批量上传（自动按魔数/后缀识别 `image/*` MIME）与删除企业图库图片（`/api/v1/company/images`）。
- **`export-articles` / `assign-articles --export-dir`**：导出 `{人设名}_{标题}.txt`（UTF-8 纯文本）并输出 `MEDIA:/绝对路径` 供微信通道直发。
- **`update-persona` / `delete-template`**：企业人设与模板维护。
