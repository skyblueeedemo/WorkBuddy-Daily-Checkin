# WorkBuddy 签到工具 — 详细使用指南

> "能用脚本解决的事，为什么要亲自动手？"

## 工作原理

```
唤醒 WorkBuddy（激活窗口 / 启动 exe）
  → 最大化 + 置顶（避免被文件管理器等遮挡导致点偏）
  → 检测并关闭左下角「新版本就绪」遮挡弹窗（× 模板图像匹配点 ×，不依赖 OCR 读文字；
    若已露「今日已领」则直接短路报已领；未校准 × 才回退 OCR 扫描顶边关闭）
  → 点击左下角头像（校准模式用记录坐标；回退模式用 OCR 锚定用户名）
  → 点击「Buddy 加油站」（校准模式用记录坐标；回退模式 OCR 找关键词）
  → OCR 小区域判断「今日已领 / 领取」并对应操作
  → Windows 原生弹窗反馈（成功 / 已领 / 失败 三态，含不同提示音）
```

## 依赖说明

| 包 | 角色 | 是否必需 |
|----|------|----------|
| pyautogui | 鼠标/键盘模拟 | 必需 |
| pygetwindow | 窗口查找 / 最大化 / 置顶 | 必需 |
| Pillow | 截图抓取、图像缩放（替代 opencv） | 必需 |
| numpy | OCR 数组载体 | 必需 |
| **winrt** | Windows 原生 OCR（首选后端） | **首选**（Win10/11） |
| rapidocr-onnxruntime | OCR 兜底后端（跨平台，包体大、首跑联网下模型） | 可选 |

> 若只在 Win10/11 上用且不想装大模型，**只装 winrt 即可**：`pip install winrt`。
> rapidocr 仅在 winrt 不可用（老系统 / 没装 winrt）时才需要。

## 环境搭建

首次使用需要创建虚拟环境（只需运行一次）：

```bash
setup.bat
```

自动完成：创建 `.venv` 虚拟环境 → 安装 `requirements.txt` 中的所有依赖。

## 首次使用（校准）

校准后点击全走坐标、不依赖 OCR，最快最稳：

```bash
teach.bat        # 带控制台，按提示操作
```

按提示把鼠标依次移到 **头像 → Buddy 加油站 → 领取按钮**，每步按一次回车。
脚本记录它们相对 WorkBuddy 窗口的偏移，写入 `calib.json`。

### 第 4 步：校准升级弹窗 × 关闭按钮（强烈建议）

头像与升级弹窗都在左下角同一位置，弹窗一出现就遮挡头像，必须可靠关掉。
该弹窗 OCR **经常读成乱码**（实测日志里整片乱码、漏检），所以**不要依赖 OCR 关它**。

第 4 步把鼠标移到弹窗的 **× 关闭按钮** 按回车，脚本会：
1. 记下 × 相对窗口的偏移
2. 同时截取 × 的模板图 `popup_close_template.png` 存到 exe 目录

之后运行时用**图像匹配**定位 ×（比 OCR 稳得多），点完再用模板复核是否真的关掉。

若校准时左下角**没有**该弹窗，请先手动触发（点头像 → 检查更新）让它出现，再回来校准第 4 步；实在没有就输入 `skip`，运行时回退 OCR 扫描顶边关闭（不可靠）。

> 未校准也能跑：走「OCR + ROI 回退模式」，但速度慢、偶尔因 UI 变化点偏。

## 日常领取

| 文件 | 用途 |
|------|------|
| `run_checkin.bat` | 可见控制台版（调试 / 想实时看输出） |
| `install_task.bat` | 右键以管理员运行 → 注册每天 09:00 自动跑 |

## 配置参考（main.py 的 CONFIG）

| 字段 | 说明 | 默认 |
|------|------|------|
| `workbuddy_exe` | exe 路径；留空则只激活已运行窗口 | `""` |
| `window_titles` | 窗口标题候选（已排除文件资源管理器窗口） | `["WorkBuddy","CodeBuddy","workbuddy"]` |
| `avatar_center` | 回退模式头像中心（屏幕百分比） | `(0.018, 0.965)` |
| `menu_roi` | 回退模式个人菜单 ROI（x,y,w,h 百分比） | `(0, 0.55, 0.20, 0.43)` |
| `sign_roi` | 回退模式签到 ROI（x,y,w,h 百分比） | `(0.32, 0.30, 0.36, 0.44)` |
| `action_delay` | 点击后间隔（秒） | `0.4` |
| `retries` | 识别失败重试次数 | `3` |
| `api_fallback` | 是否启用接口兜底签到（GUI 放弃时直调官方接口）；设 `False` 则完全走 GUI | `True` |
| `api_base` | 接口兜底主域名；留空用 `copilot.tencent.com`，失败自动切 `www.codebuddy.cn` | `""` |
| `debug` | 截图 ROI + 打印 OCR 结果到 `debug/` | `True` |

> 接口兜底详见 [README「接口兜底签到」](../README.md#接口兜底签到gui-放弃时的最后防线)。它默认开启，GUI 正常走完时不会发任何网络请求；token 只在本机读取、只经 HTTPS 发往官方域名，不写入日志。

找 WorkBuddy 路径：开始菜单右键 → 更多 → 打开文件位置 → 右键快捷方式 → 属性 → 目标。

## 跨电脑分发（打包成 exe）

其他电脑免装 Python / pip / 模型：

```bash
scripts\build_exe.bat    # 需先运行 setup.bat 创建虚拟环境
```

产物在 `dist/`：
- `WorkBuddy签到.exe` — 日常领取（无控制台，双击/计划任务）
- `WorkBuddy校准.exe` — 首次在新电脑校准坐标（带控制台）

新电脑使用流程：
1. 复制 `dist/` 两个 exe 到任意文件夹
2. 双击 `WorkBuddy校准.exe` 完成一次校准（生成 `calib.json`）
3. 之后双击 `WorkBuddy签到.exe` 自动领取

`calib.json` / `checkin.log` / `debug/` 都保存在 **exe 所在目录的 `data/` 子目录**下（打包态用 exe 目录，不会丢）。

### WorkBuddy 未运行时可自动拉起

`wake_workbuddy()` 在找不到已运行窗口时，会按以下顺序自动探测并启动客户端：
1. 用户配置 `workbuddy_exe`
2. 常见安装目录
3. 递归扫描 Program Files / LocalAppData
4. 注册表 Uninstall

若自动探测仍未找到（如装在极特殊路径），可在 `main.py` 的 `CONFIG["workbuddy_exe"]` 显式填写绝对路径后重建。

### 分辨率 / 缩放比例（DPI）

`calib.json` 记录的是相对 WorkBuddy 窗口的**像素偏移**，分辨率/缩放一变偏移就偏，请重跑一次 `WorkBuddy校准.exe`。

窗口是否最大化已不再影响领取——头像/加油站用「窗口相对坐标」（侧边栏贴边，任意尺寸都准），领取按钮改用「整窗 OCR 定位」，与窗口大小/最大化状态无关。

账号昵称不同**不影响**——校准后走纯坐标点击，不读取昵称。

## 自动签到方案

### 方案 A：WorkBuddy 自动化（推荐）

WorkBuddy 自己养自己 —— 利用 WorkBuddy 内置的自动化功能，定时执行签到 exe：

1. 先构建 exe：运行 `scripts\build_exe.bat`
2. 在 WorkBuddy 中创建自动化任务：
   - 触发条件：每天 09:00
   - 执行动作：运行 `dist\WorkBuddy签到.exe`
3. WorkBuddy 常驻即可，每天自动领积分

优势：
- 不需要管理员权限
- 不需要 Windows 任务计划程序
- 配置在 WorkBuddy 内完成，更统一
- WorkBuddy 本来就要常驻，不额外占资源

### 方案 B：Windows 任务计划程序

`install_task.bat`（右键**管理员**运行）一键注册每天 09:00 自动跑。

### 关键配置

1. 触发器任务务必勾选 **「只在用户登录时运行」**（不要选「不管用户是否登录都要运行」，否则进程跑在 Session 0 无桌面，无法操控窗口）
2. 脚本**不再依赖 WorkBuddy 被最大化**
3. 仍建议签到时 WorkBuddy 处于可见、未最小化状态
4. `install_task.bat` 优先用自包含的 `dist/WorkBuddy签到.exe`，找不到 exe 时才回退本机 anaconda 跑源码

### 换到其他电脑

1. 把整个 `workbuddy_daily_checkin` 目录（含 `dist/`、`calib.json`）原样拷过去
2. 管理员跑 `install_task.bat` 即可
3. exe 自包含、不依赖那台电脑装 Python
4. 分辨率/缩放（DPI）不同必须重跑 `WorkBuddy校准.exe` 重新校准
5. `calib.json`（与可选 `popup_close_template.png`）必须和 exe 放在同一目录

## 注意事项

- 脚本会**真实操控鼠标点击**，运行时不要碰鼠标键盘。
- 本脚本为无人值守自动化，已关闭 pyautogui 防故障安全（fail-safe）——正常不影响，如遇异常可看 `checkin.log`。
- UI 布局随版本更新可能变化；若某天点偏，重跑 `teach.bat` 校准即可。
- OCR 全本地推理，不上传任何数据；**唯一的网络请求**来自接口兜底（默认开启，仅在 GUI 放弃时触发，只发往 `copilot.tencent.com` / `www.codebuddy.cn`，可设 `api_fallback=False` 关闭）。
- 积分需手动领取、不自动到账——本脚本解决"忘记领"。
