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

- **轻量** — 去掉 OpenCV（40MB+），仅用 Pillow + Windows 原生 OCR
- **零联网** — OCR 全本地推理，不上传任何数据
- **校准一次** — 跑一次校准后全走坐标点击，不依赖 OCR，最快最稳
- **自包含** — 打包成单文件 exe，其他电脑免装 Python、免联网
- **自动拉起** — WorkBuddy 没开？它帮你开

## 快速开始

### 1. 搭建环境

```bash
git clone https://github.com/skyblueeedemo/WorkBuddy-Daily-Checkin.git
cd WorkBuddy-Daily-Checkin
setup.bat          # 创建虚拟环境 + 安装依赖（只需一次）
```

### 2. 校准坐标

打开 WorkBuddy，然后运行：

```bash
teach.bat          # 按提示把鼠标移到头像/加油站/领取按钮，各按一次回车
```

### 3. 签到

```bash
run_checkin.bat    # 手动签到（测试是否正常）
```

### 4. 设置每日自动签到（可选）

#### 方案 A：WorkBuddy 自动化（推荐）

WorkBuddy 自己养自己 —— 用 WorkBuddy 的自动化功能定时执行签到 exe：

1. 先构建 exe：`scripts\build_exe.bat`
2. 在 WorkBuddy 中设置自动化任务：
   - 触发：每天 09:00
   - 动作：执行 `dist\WorkBuddy签到.exe`
3. 完成。WorkBuddy 常驻即可，每天自动领积分

> 优势：不需要管理员权限、不需要 Windows 任务计划程序、配置在 WorkBuddy 内完成

#### 方案 B：Windows 任务计划程序

```bash
# 右键以管理员身份运行
install_task.bat
```

注册每天 09:00 自动签到（需保持电脑解锁状态）。

### 构建 exe（可选，用于分发到其他电脑）

```bash
scripts\build_exe.bat
```

产物在 `dist/`，其他电脑双击 exe 即用，无需 Python 环境。

## 项目结构

```
WorkBuddy-Daily-Checkin/
├── src/                        # 源码
│   ├── main.py                 #   核心逻辑
│   └── teach_launcher.py       #   校准入口
├── scripts/
│   └── build_exe.bat           # 打包 exe
├── doc/
│   └── usage-guide.md          # 详细使用指南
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
