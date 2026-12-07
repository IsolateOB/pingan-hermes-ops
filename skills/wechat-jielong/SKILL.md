---
name: wechat-jielong
description: 在微信群（或私聊）中按指令立即发起、定时发起、查询、取消原生微信 `#接龙` 卡片，以及根据引用的 `#接龙` 消息精确统计当前参加的客户人数。任何群成员 `@小凤` 均可使用。
---

# 微信原生接龙助手（`wechat-jielong`）

本技能用于在 Docker 版微信群中发送**原生可点击「参与接龙」的 `#接龙` 卡片**（通过 `wechat-bridge` 操控桌面微信接龙表单发出，**禁止**把接龙当作普通文本直接回复到对话里）。

## 权限规则
- 微信群里**所有成员** `@小凤` 都可以发起、定时预约、查看或取消自己所在群的接龙，无需白名单限制。
- 如果在群聊中收到请求，目标群默认就是 `[来源：群聊「xxx」]` 中的当前群名，除非对方明确指定了另一个群名。

## 操作流程

### 1. 解析请求要素
1. **目标群名 (`--chat`)**：默认取当前群名（精确群名，如 `凤鸣九霄活动群`、`高尔夫培训`）。
2. **发送时间 (`--at`)**：
   - 若用户要求**现在/立刻开**，使用 `send` 子命令。
   - 若用户指定了未来时间（如“明天中午12点”“今天18:30”“下周一早上9点”），先用 `date '+%Y-%m-%d %H:%M %A'` 确认当前 `Asia/Shanghai` 时间并换算成精确的 `YYYY-MM-DD HH:MM`，再使用 `schedule` 子命令。
3. **接龙正文 (`--body-file`)**：
   - **必须完整、原样保留用户提供的多行文案**（空格、标点、换行、金额、限制人数等一个字都不要改，也不要擅自删改换行）。
   - 去掉用户指令前缀（如“@小凤 明天中午12点开一个接龙”）以及用户可能自带的 `#接龙` 首行，只保留正文本体。
   - 为避免多行文本被 shell 转义破坏，务必先用 heredoc 写入临时 UTF-8 文件，再通过 `--body-file` 传入，用完删除临时文件。
4. **第一项内容 (`--first-item`)**：默认固定为 `小凤`；仅当用户明确要求更换第一项内容时才修改。

### 2. 执行命令

#### 立即发起
```bash
tmp=$(mktemp /tmp/jielong_XXXX.txt)
cat <<'EOF' > "$tmp"
高尔夫练习 12.7～12.13
下午 13:00

K高尔夫运动中心 KGolf Centre(陆家嘴店)(浦东新区陆家嘴街道浦东大道138号3楼)

例 周一、周四、周五：145
EOF
python3 /home/ubuntu/.hermes/scripts/wechat-jielong.py send --chat "高尔夫培训" --body-file "$tmp" --first-item "小凤"
rm -f "$tmp"
```

#### 定时发起
```bash
tmp=$(mktemp /tmp/jielong_XXXX.txt)
cat <<'EOF' > "$tmp"
12月10日 艺术沙龙活动接龙开启
此次活动地点为BFC外滩金融中心
200元/ 人 限50人  押金200元，客户扫码且反馈情况后退回。
EOF
python3 /home/ubuntu/.hermes/scripts/wechat-jielong.py schedule --chat "凤鸣九霄活动群" --at "2026-12-07 12:00" --body-file "$tmp" --first-item "小凤"
rm -f "$tmp"
```

#### 查询待发任务 / 取消任务
```bash
# 查看当前群待发接龙
python3 /home/ubuntu/.hermes/scripts/wechat-jielong.py list --chat "凤鸣九霄活动群"

# 取消指定任务
python3 /home/ubuntu/.hermes/scripts/wechat-jielong.py cancel --id "jl-xxxxxxxx"
```

#### 每周高尔夫接龙（人工提前补发时可用）
```bash
python3 /home/ubuntu/.hermes/scripts/wechat-jielong.py golf-weekly
```
> 正常情况下每周日中午 `12:00`（`Asia/Shanghai`）由 Hermes Cron 任务 `高尔夫培训每周接龙` 自动触发，日期自动覆盖下周一至下周日（如 `12.7～12.13`），无需人工干预。


### 3. 统计引用接龙的客户人数

当群里有人**引用**一条 `#接龙` 消息并 `@小凤` 要求统计客户数（例如“@小凤 统计一下多少位客户参加”）时：
1. **严禁心算**：必须把完整引用的 `#接龙` 文本原样写入临时 UTF-8 文件，调用 `wechat-jielong.py count` 精确汇总（会自动忽略如 `1. 坤仪 1+` 这类加号后无数字的条目，并兼容 `+`、`＋`、`➕` 与全角数字）。
   ```bash
   tmp=$(mktemp /tmp/jielong_cnt_XXXX.txt)
   cat <<'EOF' > "$tmp"
   <完整引用的接龙文本>
   EOF
   python3 /home/ubuntu/.hermes/scripts/wechat-jielong.py count --text-file "$tmp"
   rm -f "$tmp"
   ```
2. **输出规范（纯文本、禁止 Markdown）**：
   - 明确给出总客户人数（`total_clients`）与有效计入条目数（`counted_entries`）；
   - 明确说明被忽略的条目及原因（例如 `第1条 坤仪 1+（+后无数字，已忽略）`）；
   - 给出简明分段明细，方便群友核对。

## 回复要求
- 执行成功后，像真人小助理一样用简洁、自然的口语化纯文本回复（禁止使用 Markdown），例如：“好嘞，今天中午12点准时发到群里~”或“接龙发好啦~”。
- **不要**在群聊确认消息里打印内部任务编号（如 `预约编号：jl-xxxxxxxx`）或机械回执字段（如 `首项是「小凤」`），除非对方明确查询待发列表或索要任务编号以便取消。
- **不要**在确认回复中复读“押金”“扫码”“返现”“先到先得”等敏感营销词；定时预约模式下也不要把完整接龙正文再当作普通消息重发一遍，避免刷屏或触发风控。
