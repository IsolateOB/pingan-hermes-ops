---
name: wechat-jielong
description: 在微信群（或私聊）中按指令立即发起、定时发起、查询或取消带「参与接龙」按钮的原生微信 `#接龙` 卡片。任何群成员 `@小凤` 均可使用。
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

## 回复要求
- 执行成功后，用简洁纯文本回复对方（不使用 Markdown），确认：目标群名、精确触发时间（或“已立即发出”）、首项内容和任务编号（如 `jl-xxxxxxxx`）。
- 定时预约模式下，**不要**把完整接龙正文再当作普通消息重发一遍，避免刷屏或误导群友。
