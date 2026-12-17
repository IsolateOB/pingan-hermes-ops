---
name: weixin-add-account
description: Use when adding another Weixin account to Hermes.
---

# 追加微信入口而不替换旧连接

## 第零步（出码前必问）：先确认扫码人姓名

- 收到“新增微信 / 再绑定一个微信 / 出绑定二维码”等请求时，先检查用户当前对话是否已经提供扫码人的姓名。
- **尚未提供姓名时，先简短询问扫码人姓名，等用户回复后再生成二维码**（禁止跳过询问直接出码）。若用户明确表示“不用起名 / 随便”，则可跳过命名参数，由脚本回退为 `wechat-<account_id>`。
- 拿到姓名后，将其转为**全小写拼音加下划线**（`姓_名`，例如 `谭天宇` → `tan_tianyu`、`李捷` → `li_jie`、`欧阳明` → `ouyang_ming`，多音姓氏按常见姓氏读音；英文名转小写并用 `_` 连接），在调用 `weixin-connect-worker.py` 时一并传入 `--profile-name "<小写拼音>" --owner-name "<中文姓名>"`（或环境变量 `WEIXIN_CONNECT_PROFILE_NAME`、`WEIXIN_CONNECT_OWNER_NAME`）。
- 若该拼音档案已存在，脚本会自动追加 `_2`、`_3` 等后缀防覆盖，并在绑定成功后自动用 `hermes profile describe` 记入中文姓名备注。

---

先加载 `hermes-agent`，查阅官方 Weixin 文档，并核对安装版本的微信适配器、profile 创建代码与网关热加载实现，不能猜测接口。

- 区分添加现有机器人的聊天用户与扫码新增 iLink 入口；允许列表不是邀请系统，iLink 身份也不是普通微信好友。
- 用户要求“再绑定”时，不覆盖当前账号，不改其他已有 profile；仅在扫码确认后创建干净的新 profile。
- 不盲用 `profile create --clone`：配置克隆也可能复制 memory/identity 文件。仅明确选取模型配置、通用人格和技能，保持私人记忆、会话、USER.md、配对状态与微信令牌隔离。
- 从真实 iLink 接口生成二维码，渲染 `qrcode_img_content` 返回的扫码 URL，不用裸 `qrcode` token 或自造地址。先用 `hermes --print-runtime-command` 定位实际运行时；独立 worker 应沿用启动器的导入环境。若启动命令先加入 checkout 再导入 `hermes_bootstrap`，worker 也按该顺序初始化，再导入微信适配器和二维码依赖；仅调用同一个 Python 不等于加载了同一套依赖。若本版适配器有 `qr_login` 和 `_print_qr`，在 worker 里临时替换输出回调为原子保存 PNG，不改安装源码。
- 用有完成通知的后台任务等待扫码。先原子写入 PNG，再发布不含扫码数据的等待状态；交付前核验进程存活、状态仍在等待、PNG 可被图片解析器读取。将 PNG 通过当前会话 `MEDIA:` 发送；二维码过期时停止该轮等待，重新申请后必须交付新图，不能静默刷新却让用户继续扫旧图。
- 扫到当前账号或非本任务创建的目标 profile 时，停止且不覆盖。令牌不输出；暂存目录 0700、文件 0600，接入成功或明确取消时清理；安装失败时保留已确认凭据供恢复。
- 新 profile 明确设置新账号、扫码用户允许列表、禁用群聊，以及共享业务工作目录；不要开放所有用户或迁移旧微信令牌。
- 当前多 profile 网关支持周期扫描与 `notify_multiplexer_profiles_changed` 热加载；核对版本后使用，避免重启所有连接。v0.23.6 起微信适配器已迁出为独立插件（位于 `<profile或根>/plugins/weixin/adapter.py`），持久化脚本 `weixin-connect-worker.py` 会自动加载并在新建 profile 时同步安装 `weixin` 插件；通过 `gateway.status.profile_platforms_from_multiplexer` 从根网关运行状态中核对目标，不要假定 profile 目录一定有独立状态文件。
- 用户再要一张码时，先查本任务上一轮的状态文件与进程。若已显示接入成功，从网关回读该入口的 `connected`；若已过期，确认等待已结束。固定使用持久化且已验证的 `/home/ubuntu/.hermes/scripts/weixin-connect-worker.py`（不会被 `cache/scratch` 清理），不要从旧 `cache/scratch/weixin-connect-*` 目录复制 `worker.py`。每轮扫码都在 `$TMPDIR` 下新建 `0700` 独立临时目录（`prefix="weixin-connect-"`），并通过 `WEIXIN_CONNECT_WORK_DIR="$work"` 或 `--work-dir "$work"` 并传入已询问到的 `--profile-name "$profile_name" --owner-name "$owner_name"` 启动持久化脚本（例如 `work=$(python3 -c 'import os,tempfile; print(tempfile.mkdtemp(prefix="weixin-connect-", dir=os.environ["TMPDIR"]))') && WEIXIN_CONNECT_WORK_DIR="$work" exec /home/ubuntu/.hermes/tools/python-3.14.9+20261021-linux-x64/bin/python3 -I /home/ubuntu/.hermes/scripts/weixin-connect-worker.py --profile-name "$profile_name" --owner-name "$owner_name"`），或将其复制到 `"$work/worker.py"`（`0600`）后再运行；禁止不带独立临时工作目录直接运行。启动前核对持久化脚本存在且与当前运行时兼容；交付前继续按前述检查 PID 存活、`waiting` 状态与 PNG 可读，成功或取消后清理临时目录，安装失败则保留已确认凭据，不让旧状态或重复初始化拖延出码。
- 配置模型与平台时逐个设置叶子键，例如 `model.default`、`model.provider`、`platforms.weixin.enabled`；裸容器键可能拒绝映射，不能照搬 JSON 写法。CLI 字符串值原样传递，不额外 json.dumps 包双引号，否则路径和 backend 会包含字面引号。扫前验证可用运行时及现有配置的读取；扫码确认、创建目标后才用实际 CLI 对新目标逐项应用并回读配置，因为仅测试命令字符串无法发现 CLI 的类型和引号问题。
- 扫码确认的凭据在安装步骤失败时必须保留在受保护的暂存目录，以便重试；仅在接入完成或明确取消后清理。不要在 finally 中无条件删除唯一的已确认令牌。二维码确认响应未必能够再次取回。
- 部分创建失败的 profile 只允许在本次任务有明确所有权标记且未写入账号凭据时继续，不得覆盖已有账号。
- 回读新目标的账号记录、.env 和该 profile 的网关微信状态。只有 `connected` 才报告接入成功，生成二维码、已扫码或保存凭据不算成功。
- 对原 config.yaml 与 .env 做前后指纹比对，确认原绑定未改；仅输出目标状态，不输出其他 profile 的私人数据。

交付二维码时请用户用另一个微信扫码并确认，说明当前只是等待授权，新旧入口共享业务知识库但私人聊天分开。
