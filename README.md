# WorkBuddy Daily Checkin

> 每天 100 积分，白嫖使我快乐。但打开客户端 → 点头像 → 找加油站 → 点领取，四步操作对懒人来说太累了。
>
> 于是写了这个脚本，让电脑替我卷。

**一句话**：每天自动帮你领 WorkBuddy 积分，你只需要保证电脑开着就行。

## 为什么需要这个

| 场景 | 没有脚本 | 有脚本 |
|------|---------|--------|
| 早上到公司 | 打开客户端 → 找入口 → 点领取 → 万一忘了 | 电脑自动领了，你甚至还在路上 |
| 周末在家 | "算了不领了" | 照领，白嫖不分休息日 |
| 换电脑 | 手动操作 | 双击 exe，30 秒搞定 |

## 特性

- **轻量** — 去掉 OpenCV，仅用 Pillow + 本地离线 OCR（Win10/11 优先系统 winrt，否则 RapidOCR 兜底，均不上传数据）
- **零联网** — OCR 全本地推理，不上传任何数据
- **校准一次** — 跑一次校准后全走坐标点击，不依赖 OCR，最快最稳
- **自包含** — 打包成单文件 exe，其他电脑免装 Python、免联网
- **自动拉起** — WorkBuddy 没开？它帮你开

## 快速开始

> 只想用、不想折腾环境？直接走 **方式一（下载安装包）**，解压即用；开发者或要改代码才需要方式二。

### 方式一：下载安装包（推荐，免装 Python）

1. 打开仓库 [Releases](https://github.com/SkyblueeeLabs/WorkBuddy-Daily-Checkin/releases) 页面，下载最新版本的 `WorkBuddy.zip`
2. 解压到任意普通文件夹（**不要**放 `Program Files` 等需要管理员权限的目录 —— exe 要向同目录的 `data/` 写日志）
3. 打开 WorkBuddy 客户端，双击 `WorkBuddy校准.exe`，按提示把鼠标依次移到 **头像 → 回车**、**Buddy 加油站 → 回车**、**领取按钮 → 回车**（左下角若弹"新版本就绪"，移到它的 × 处回车，没有就输入 `skip`）
4. 校准完成，之后每天双击 `WorkBuddy签到.exe` 即可自动领取

> 跨电脑：复制解压后的整个文件夹即可；若分辨率/缩放/DPI 不同，重跑一次 `WorkBuddy校准.exe` 重新校准。

### 方式二：从源码自行构建 exe（开发者）

需要 Git 和 Python 3.11（winrt 仅支持 ≤3.11；用 3.13 会自动切换 RapidOCR 兜底后端，打包体积更大）：

```bash
git clone https://github.com/SkyblueeeLabs/WorkBuddy-Daily-Checkin.git
cd WorkBuddy-Daily-Checkin
setup.bat                  # 创建 .venv 虚拟环境 + 安装依赖（只需一次）
scripts\build_exe.bat      # 打包，产物在 dist/
```

`dist/` 下得到 `WorkBuddy签到.exe` 与 `WorkBuddy校准.exe`，**使用方式与方式一完全一致**（在解压/构建出的目录里双击运行即可）。

### 设置每日自动签到（可选）

#### 方案 A：WorkBuddy 自动化（推荐）

WorkBuddy 自己养自己 —— 用 WorkBuddy 的自动化功能定时执行签到 exe：

1. 已有 `dist\WorkBuddy签到.exe`（方式一下载 / 方式二构建均可）
2. 在 WorkBuddy 中创建自动化任务：
   - **名称**：自动签到
   - **提示词**：`执行 C:\你的路径\WorkBuddy-Daily-Checkin\dist\WorkBuddy签到.exe`
   - **模型**：选择任意可用模型即可（截图示例为 `Hy4 preview`，免费模型也够用）
   - **触发**：每天 09:00（或自定义时间）
3. 保存并启用。WorkBuddy 常驻即可，每天自动领积分

配置示例：

![WorkBuddy 自动化任务配置示例](doc/imgs/1788243988285.png)

> 优势：不需要管理员权限、不需要 Windows 任务计划程序、配置在 WorkBuddy 内完成

#### 方案 B：Windows 任务计划程序

```bash
# 右键以管理员身份运行
install_task.bat
```

注册每天 09:00 自动签到（需保持电脑解锁状态）。

## 执行失败怎么办

如果某天 `WorkBuddy签到.exe` 因弹窗遮挡、OCR 偶发异常等原因失败，而你又是通过 **方案 A（WorkBuddy 自动化）** 调用的，AI 助手会读取退出码和日志，直接手动把剩余步骤点完，直到出现「签到已完成 ✅」：

![失败恢复示例：AI 兜底完成签到](doc/imgs/1788243840236.png)

这正是推荐把 exe 挂在 WorkBuddy 自动化里的原因：脚本自身有兜底，AI 还能再兜底一次。

> 注：若长期失败，建议运行 `WorkBuddy校准.exe` 重新生成 `data/calib.json`，或从源码重新构建 exe 确保 OCR 依赖已正确打包。

## 项目结构

```
WorkBuddy-Daily-Checkin/
├── src/                        # 源码
│   ├── main.py                 #   核心逻辑
│   └── teach_launcher.py       #   校准入口
├── scripts/
│   └── build_exe.bat           # 打包 exe
├── doc/
│   ├── usage-guide.md          # 详细使用指南
│   └── imgs/                   # README 配图
├── setup.bat                   # 环境搭建（首次运行）
├── install_task.bat            # 注册定时任务
├── teach.bat                   # 校准启动器
├── run_checkin.bat             # 手动签到
├── requirements.txt            # 依赖清单
├── .gitignore                  # Git 忽略规则
├── .venv/                      # 虚拟环境（自动生成，不入库）
├── data/                       # 运行时数据（自动生成，不入库）
└── dist/                       # 打包产物（不入库）
```

## 工作流程

```
唤醒 WorkBuddy
  → 最大化 + 置顶
  → 关闭「新版本就绪」弹窗（模板匹配）
  → 点击头像
  → 点击「Buddy 加油站」
  → 判断「领取 / 今日已领」并操作
  → 弹窗通知结果（成功 / 已领 / 失败）
```

## 依赖

| 包 | 说明 |
|----|------|
| pyautogui | 鼠标/键盘模拟 |
| pygetwindow | 窗口管理 |
| Pillow | 截图与图像处理 |
| numpy | 数组计算 |
| winrt | Windows 原生 OCR（首选） |
| rapidocr-onnxruntime | OCR 兜底（可选） |

## 更多

- **详细使用指南**：[doc/usage-guide.md](doc/usage-guide.md)
- 包含：校准详解、配置参考、跨电脑部署、任务计划程序配置、常见问题
