---
name: workbuddy-daily-checkin
description: WorkBuddy 每日 100 积分领取与一键部署。当用户说「签到」「打卡」「领积分」「补签」「今天签到了吗」「连续几天了」「有多少积分」「帮我装签到」时使用。默认先只读查询状态，未领才跑本地 exe 走 GUI，失败再接口兜底，最后才手动点击恢复；新机器可一键下载安装并配置每日自动化。
agent_created: true
---

# WorkBuddy 每日签到

一句话：**先查后签**——查询是只读的，随时安全；签到是幂等的，重复执行不会多领。

> 安装本 skill：把 `SKILL.md` 与 `scripts/` 一起复制到
> `C:\Users\<你>\.workbuddy\skills\workbuddy-daily-checkin\`，重启 WorkBuddy 后对 AI 说「签到」即可。

## 触发条件

- 部署类：「装一下签到」「新电脑怎么配」「帮我配好自动签到」
- 领取类：「签到」「打卡」「领积分」「补签」
- 查询类：「今天签到了吗」「连续几天」「累计多少积分」→ **只查状态，不要签到**
- 复核类：exe 跑完后确认是否真的领到了

## 新机器全套安装（AI 引导流程）

### Step 1 · 确认安装目录

先问一句目标目录，用户没偏好就用默认 `%USERPROFILE%\WorkBuddy-Daily-Checkin`。
要求：普通文件夹，**不要**放 `Program Files`（exe 要往同目录 `data/` 写日志，需管理员权限的目录会失败）。

### Step 2 · 下载并解压官方包

```bash
python "<skill 目录>/scripts/setup.py" --dir "%USERPROFILE%\WorkBuddy-Daily-Checkin"
```

- 自动查 GitHub Releases 最新版 → 下载 `WorkBuddy.zip` → 解压 → 校验两个 exe 齐全 → 删掉临时 zip
- 下载走 **GitHub API 的 asset 端点**（支持断点续传、失败自动重试 5 次）；
  直连 `github.com/.../releases/download/` 在部分网络下会被中断，所以不用它
- 只看不装：加 `--dry-run`；指定版本：`--tag v1.1.0`；重装：`--force`
- 退出码：0 成功 / 2 下载失败 / 3 解压失败 / 4 校验失败 / `ALREADY_INSTALLED` 表示已装过
- 实在下载不动：把打印出的 Release 页面链接给用户，手动下载后解压到同一目录即可

### Step 3 · 引导校准（必须人工，AI 代劳不了）

让用户打开 WorkBuddy 客户端，运行 `WorkBuddy校准.exe`，按提示把鼠标移到
**头像 → 回车**、**Buddy 加油站 → 回车**、**领取按钮 → 回车**；
左下角若弹「新版本就绪」，移到它的 × 回车，没有就输入 `skip`。
跨机器或分辨率/DPI 变化后要重跑校准。

### Step 4 · 验证登录态

跑只读查询（见下方命令），能返回 `ALREADY` / `NOT_CHECKED_IN` 即说明本机登录态可用、接口通。
返回 `NO_AUTH` 说明凭据没取到。先跑自检定位原因：

```bash
python "<skill 目录>/scripts/checkin.py" --doctor
```

`credential_format` 会显示 `plain`（旧版明文）或 `sym-v1`（5.6.2+ AES-GCM 信封，
脚本借 WorkBuddy 自带 Electron 运行时在子进程内就地解密，明文零落盘）。
`reason` 非 `ok` 时按 `src/wb_credential.py` 的错误码排查：`RUNTIME_NOT_FOUND`
（没装/装歪了 WorkBuddy）、`KEY_UNAVAILABLE`（客户端主进程没运行）、`TOKEN_EXPIRED`（需重新登录）。

### Step 5 · 建每日自动化

用自动化工具建一个每日任务（**先问用户想要的时间**，默认 06:00）：

- 名称：`自动签到`
- 提示词：`执行 <安装目录>\WorkBuddy签到.exe`
- 频率：每天 06:00（rrule `FREQ=DAILY;BYHOUR=6;BYMINUTE=0`）

不想用自动化就退而求其次：Windows 任务计划程序（仓库里的 `install_task.bat`，需管理员）。

### Step 6 · 交付说明

告诉用户：电脑开机 + WorkBuddy 常驻即可；想手动领就双击 `WorkBuddy签到.exe`；
查状态直接对 AI 说「今天签到了吗」。

## 日常签到策略（先查后签）

```
① 只读查询 ──今日已领──→ 回报结果，结束（不抢鼠标、不重复点）
      │未领
      ▼
② 跑 exe（GUI 主路径，模拟真人点击，不调接口）
      │
      ▼
③ 复核：tail 日志 + 再查一次状态 ──已领──→ 结束
      │仍未领
      ▼
④ 接口兜底：checkin.py --do（读本机登录态直调官方接口，幂等）
      │仍失败
      ▼
⑤ 手动恢复：OCR 锚定 + DPI-aware SendInput 手动点完（见文末）
```

## 命令

### ① 查状态（只读，安全）

```bash
python "<skill 目录>/scripts/checkin.py"
```

| 输出 | 含义 | 退出码 |
|---|---|---|
| `ALREADY streak=7 total=700 last=2026-09-07` | 今日已领，连续 7 天 / 累计 700 分 | 0 |
| `NOT_CHECKED_IN streak=6 total=600 last=2026-09-06` | 今日未领 | 1 |
| `NO_AUTH ...` | 客户端未登录或 token 过期 | 2 |
| `STATUS_ERROR ...` | 接口/网络异常 | 3 |

### ② 跑 exe（GUI 签到）

```bash
cd "<安装目录>" && ./WorkBuddy签到.exe
```

- 无窗口静默运行，约 30–40 秒，**期间会操控鼠标，提醒用户别碰鼠标键盘**
- 日志：`<安装目录>\data\checkin.log`

### ③ 复核

```bash
tail -40 "<安装目录>/data/checkin.log"
```

命中 `[领取按钮] 命中 '立即领取'` + `领取后卡面发生明显变化…→ 领取成功` 即成功；
看到 `[api兜底] 签到成功` 说明走了接口兜底。**退出码 0 不等于成功，必须复核。**

### ④ 接口兜底

```bash
python "<skill 目录>/scripts/checkin.py" --do
```

输出 `CHECKIN_OK +100 积分 streak=7`。接口幂等，今日已签会返回 `ALREADY` 并自动跳过。

## 路径与环境变量

| 用途 | 位置 |
|---|---|
| 默认安装目录 | `%USERPROFILE%\WorkBuddy-Daily-Checkin`（两个 exe + `src\api_checkin.py`） |
| 日志 | `<exe 所在目录>\data\checkin.log` |
| `WB_CHECKIN_SRC` | 直接指定 `api_checkin.py` 所在目录 |
| `WB_CHECKIN_HOME` | 指定安装根目录，脚本会在其 `src\` 下找接口模块 |

`api_checkin.py` 查找顺序：`WB_CHECKIN_SRC` → `WB_CHECKIN_HOME\src` →
`%USERPROFILE%\WorkBuddy-Daily-Checkin\src` → 开发仓库 `src`。

## 安全约束

- **查询随时可做**；签到会真实领取积分（幂等，不会重复领）
- 绝不在输出、日志、报告里打印 token / uid —— 脚本已保证，你也不要去读登录态文件
- 5.6.2+ 的加密登录态**不要自己去解密**：交给脚本（`wb_credential.py` 借客户端运行时子进程解密，密钥不落盘）。你只需看 `--doctor` 的结论
- 网络请求只发往 `copilot.tencent.com`（备域 `www.codebuddy.cn` → `www.workbuddy.cn`），HTTPS
- 接口是客户端内部非公开接口，可能变更；不想用就只走 exe（exe 内置开关 `api_fallback`）
- `setup.py` 只从官方 release 下载，解压前校验压缩包内路径（拒绝 `..` 越权），不执行包内任何文件

## 常见坑（判断失败原因时先看这里）

- **exe 退出码 0 ≠ 成功**：可能入口就把聊天区的「今日已领」误判成已领而短路。复核看日志 + 探针。
- **升级弹窗遮挡**：左下角「新版本就绪」banner 挡住头像 → 流程中断。
- **菜单项扩容导致坐标漂移**：Buddy 加油站 y 会随菜单项增加而变小（1394 → 1341 → 1335）。exe 已用 OCR 锚定免疫漂移；硬编码失效就重跑 `WorkBuddy校准.exe`。
- **OCR 置信度可能是字符串**：下游对 `score` 做数值运算会崩（`bad operand type for unary -: 'str'`）。新写 OCR 代码一律先 `float(score)`。
- **像素复核阈值**：点击「立即领取」后抽屉区域强变化像素占比 > 0.003 视为成功。
- **点偏会打开浏览器**：坐标落在菜单空隙时，点击会穿透到后台触发帮助与反馈跳转。
- **5.6.2 起 `NO_AUTH` 大概率不是「没登录」**：旧版读文件拿明文 token 的办法已失效，
  客户端改成 AES-256-GCM 信封。本项目已适配（借 Electron 运行时子进程解密）；
  若仍报 `NO_AUTH`，跑 `--doctor` 看 `reason`，别急着让用户重新登录。
- **GUI 认不出「今日已领」不等于失败**：新版弹窗/浮层会污染 ROI 的 OCR，
  此时 GUI 会主动降级到接口兜底，日志出现 `[凭据] 就地解密成功` +
  `[api兜底] 接口确认今日已签 ✅` 即为**成功**，退出码 0。

## 手动恢复（第 ⑤ 步）

exe 与接口都不通时（无网络、token 失效、界面异常），DPI-aware 手动点击流程：

1. `SetProcessDpiAwareness(2)`，绝对坐标以**主显示器物理像素**为分母（不是虚拟桌面）
2. 关「新版本就绪」banner（右上角 ×，约 (523, 2021)）
3. 点头像（约 (87, 2044)）→ 对菜单截图 OCR 锚定「Buddy加油站」（比硬编码稳）
4. 抽屉滑出后 OCR 定位「立即领取」→ 点击
5. 点击前后各截一次抽屉区域，强变化像素占比 > 0.003 判成功；或看按钮变灰「今日已领」

## 参考

- 仓库：<https://github.com/SkyblueeeLabs/WorkBuddy-Daily-Checkin>
- 接口思路源自 [codeLong1024/workbuddy-checkin](https://github.com/codeLong1024/workbuddy-checkin)（MIT），本项目按其思路重写
- 本项目为非官方第三方工具，仅供个人学习自用，详见仓库 README 的免责声明
