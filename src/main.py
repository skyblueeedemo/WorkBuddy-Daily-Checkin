#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy 每日积分自动领取脚本
方案：唤醒 WorkBuddy 客户端 -> 精准点击（校准后）或 OCR+ROI 定位 -> 模拟点击领取

两步使用：
  1) 首次校准（必须，且需"可见控制台"）：双击 teach.bat，按提示把鼠标移到
     【头像】-> 回车 ->【Buddy 加油站】-> 回车 ->【领取】按钮 -> 回车；
     （可选第 4 步）若屏幕左下角正显示「新版本就绪」弹窗，把鼠标移到其 × 关闭按钮
     -> 回车完成校准；没有该弹窗可输入 skip 跳过，运行时改走 OCR 扫描关闭。
     脚本把这些点相对窗口的偏移存入 calib.json。
  2) 日常运行（双击无窗口）：双击 run_checkin.vbs 即可，脚本静默跑并写 checkin.log。
"""
import os
import sys
import json
import time
import subprocess
import logging
from datetime import datetime

import ctypes
try:
    # 关键：让截图/点击坐标在高 DPI 屏上一致（与 pyautogui/pygetwindow 同一坐标空间）
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
except Exception:
    pass

import pyautogui
import pygetwindow as gw
from PIL import Image, ImageGrab
import numpy as np
import asyncio  # 模块级导入：_await_winrt（模块级函数）需要 asyncio，不能只在 _ocr_windows 内 import
import threading  # notify 非阻塞弹窗需要独立线程兜底

# 接口兜底签到（纯标准库，零依赖）。凭据来源见 wb_credential：
# 兼容旧版明文登录态与 5.6.2+ AES-256-GCM 信封（借 Electron 运行时子进程就地解密）。
import api_checkin
import wb_credential

# 关闭 PyAutoGUI 防故障安全机制（fail-safe）。
# 该脚本是无人值守的日常自动化，运行过程中鼠标会经过屏幕角落，
# 若保留 fail-safe 会在鼠标落到四角时误抛 FailSafeException 中止任务。
pyautogui.FAILSAFE = False


def base_dir():
    """运行时数据根目录。
    未打包（脚本）：返回项目根目录（src/ 的上一级）。
    已打包（PyInstaller 单文件 exe）：返回 exe 所在目录。
    所有运行时数据（日志/校准/截图/模板）统一存放在 base_dir()/data/ 下。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ====================== 配置区（按需修改） ======================
CONFIG = {
    # WorkBuddy 可执行文件路径；留空 "" 则只尝试激活已运行的窗口
    "workbuddy_exe": r"",

    # 窗口标题候选（用于匹配并激活已运行窗口）
    "window_titles": ["WorkBuddy", "CodeBuddy", "workbuddy"],

    # 启动新实例后等待其就绪的秒数
    "launch_wait": 8,

    # 头像相对窗口的【回退】偏移（物理像素）：仅在 OCR 锚定失败时使用
    "avatar_offset_x": 36,
    "avatar_offset_y": 46,

    # 左下角用户名锚点关键词（头像就在该文本左侧同一行）
    "avatar_anchor": "Skyblueee",

    # 个人菜单 ROI（点击头像后弹出的面板区域，屏幕百分比 x,y,w,h）——无校准时回退用
    "menu_roi": (0.0, 0.55, 0.20, 0.43),

    # Buddy 加油站签到弹窗 ROI（屏幕百分比 x,y,w,h）——无校准时回退用。
    # 居中、较小范围，避免把两侧对话文字框进去做 OCR（会误判"已领"）
    "sign_roi": (0.32, 0.30, 0.36, 0.44),

    # 「立即领取」按钮所在【屏幕】区域（百分比 x,y,w,h）——聚焦 ROI 让 OCR 能读清按钮文字。
    # 根因修复（2026-08-31 失败）：原逻辑对【整窗】做 OCR 找"领取"按钮，整窗缩到 800px 后
    # 左下角小按钮文字被压到 ~18px 高，Windows 原生 OCR 经常漏读 → 落到 already_suspect 误判已领
    # 或直接 ERROR。改为只截左下角小区域，按钮文字保持原生分辨率（不缩放），识别率大幅提升。
    "sign_btn_roi": (0.0, 0.80, 0.18, 0.20),

    # 识别失败重试次数
    "retries": 3,

    # 操作间隔（秒），避免点击过快。已实测 UI 响应快，压到 0.4 提速
    "action_delay": 0.4,

    # 运行时数据统一存放在 data/ 目录下
    "data_dir": os.path.join(base_dir(), "data"),

    # 日志文件
    "log_file": os.path.join(base_dir(), "data", "checkin.log"),

    # 调试：截图 ROI 区域并打印全部 OCR 结果，便于校准坐标
    "debug": True,
    "debug_dir": os.path.join(base_dir(), "data", "debug"),

    # 校准文件（teach 模式生成）
    "calib_file": os.path.join(base_dir(), "data", "calib.json"),

    # 接口兜底签到（GUI 自动化失败时使用）：读取本机登录态直调官方签到接口。
    # 默认开启——GUI 因界面漂移/OCR 误判/窗口未就绪而放弃时，自动退回接口方式，
    # 接口幂等（今日已签则跳过），不依赖任何坐标或 OCR，免疫 UI 变化。
    "api_fallback": True,
    # 主域名；留空则用 api_checkin.DEFAULT_BASE（copilot.tencent.com），
    # 失败自动切换备胎域名（codebuddy.cn）。
    "api_base": "",
}
# ===============================================================

os.makedirs(CONFIG["data_dir"], exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(CONFIG["log_file"], encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger("wb_checkin")


_OCR = None
_WORKBUDDY_WIN = None  # 已激活的 WorkBuddy 窗口对象


# ---------------------- 校准读写 ----------------------
def load_calib():
    p = CONFIG["calib_file"]
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            log.warning("读取校准文件失败: %s", e)
    return {}


def save_calib(d):
    p = CONFIG["calib_file"]
    with open(p, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    log.info("校准数据已保存到: %s", p)


# ---------------------- OCR 工具 ----------------------
# ---------------------- OCR 双后端 ----------------------
# 后端A（首选）：Windows 原生 OCR（Windows.Media.Ocr），Win10/11 自带，
#               零模型下载、零额外大模型、体积小，无需联网。
# 后端B（兜底）：RapidOCR（onnxruntime + PP-OCRv4 模型），跨平台但包体大、首次联网下载模型。
# 两者都【懒加载】：未用到时不 import，纯校准路径运行时不触碰任何 OCR 包。
def _resize_pil(img, max_side=800):
    """Pillow 缩放（替代 opencv），最长边不超过 max_side，提速 OCR 推理。
    返回 (缩放后图, 缩放比)；缩放比用于把识别坐标缩放回原图空间。"""
    w, h = img.size
    scale = min(1.0, max_side / float(max(w, h)))
    if scale < 1.0:
        nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
        return img.resize((nw, nh), Image.LANCZOS), scale
    return img, 1.0


def _ocr_rapid(img):
    """兜底：RapidOCR。需要 numpy + rapidocr_onnxruntime（包体较大）。
    冻结 exe 中若未包含 RapidOCR（为轻量默认排除），会在此优雅报不可用，
    由上层回退为 notify_fail，而不是抛原始 traceback。"""
    global _OCR
    if _OCR is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
            _OCR = RapidOCR()
        except Exception as e:
            raise RuntimeError("RapidOCR 不可用（打包时未包含或初始化失败）：%s" % e)
    arr = np.array(img)
    bgr = arr[..., ::-1]  # RGB -> BGR（用 numpy 切片，无需 opencv）
    result, _ = _OCR(bgr)
    out = []
    if result:
        for box, text, score in result:
            out.append((box, text, score))
    return out


async def _await_winrt(op):
    """兼容旧版 winrt(1.0.x，异步操作不可 await) 与新版 winrt(3.x，原生可 await)。

    旧版 winrt 的 IAsyncOperation/IAsyncAction 没有 __await__，必须走
    WinRT 原生的 completed 回调 + get_results() 取结果；新版则直接 await 即可。
    这样无论用户装的是哪个版本，冻结 exe 都能正常调用 Windows 原生 OCR。"""
    if hasattr(op, "__await__"):
        return await op
    loop = asyncio.get_event_loop()
    fut = loop.create_future()

    def _cb(async_info, status):
        try:
            res = async_info.get_results()
            loop.call_soon_threadsafe(fut.set_result, res)
        except Exception as e:
            loop.call_soon_threadsafe(fut.set_exception, e)

    op.completed = _cb
    return await fut


def _ocr_windows(img):
    """首选：Windows 原生 OCR（Windows.Media.Ocr）。仅 Win10/11。
    返回 [(box4pts, text, score), ...]，坐标在 img 空间。失败抛异常由调用方回退。"""
    import io
    import winrt.windows.media.ocr as ocr
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import InMemoryRandomAccessStream, DataWriter
    from winrt.windows.globalization import Language

    def line_box(line):
        """取一行的外接框（4 点多边形，与 RapidOCR 返回格式一致）。
        winrt 1.0.x 的 OcrLine 没有 bounding_rect 属性（只有 words 各自有），
        故优先用 line.bounding_rect，缺失时由 words 的 bounding_rect 取并集。
        这样新旧版 winrt 都能拿到正确坐标。"""
        if getattr(line, "bounding_rect", None) is not None:
            r = line.bounding_rect
            return [[r.x, r.y], [r.x + r.width, r.y],
                    [r.x + r.width, r.y + r.height], [r.x, r.y + r.height]]
        xs, ys, xe, ye = [], [], [], []
        for wd in getattr(line, "words", []) or []:
            r = getattr(wd, "bounding_rect", None)
            if r is None:
                continue
            xs.append(r.x); ys.append(r.y); xe.append(r.x + r.width); ye.append(r.y + r.height)
        if not xs:
            return [[0, 0], [0, 0], [0, 0], [0, 0]]
        return [[min(xs), min(ys)], [max(xe), min(ys)],
                [max(xe), max(ye)], [min(xs), max(ye)]]

    async def recognize(png_bytes):
        ras = InMemoryRandomAccessStream()
        writer = DataWriter(ras)
        writer.write_bytes(list(png_bytes))
        # 旧版 winrt 的 store/flush 不是 awaitable，统一走 _await_winrt
        await _await_winrt(writer.store_async())
        await _await_winrt(writer.flush_async())
        # 旧版 winrt(1.0.x) 用 create_async(ras)；新版(3.x) 用 from_stream_async(ras)
        if hasattr(BitmapDecoder, "from_stream_async"):
            decoder = await _await_winrt(BitmapDecoder.from_stream_async(ras))
        else:
            decoder = await _await_winrt(BitmapDecoder.create_async(ras))
        bitmap = await _await_winrt(decoder.get_software_bitmap_async())
        engine = ocr.OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            engine = ocr.OcrEngine.try_create_from_language(Language("zh-CN"))
        if engine is None:
            raise RuntimeError("Windows 无可用 OCR 语言包")
        result = await _await_winrt(engine.recognize_async(bitmap))
        return [(line_box(line), line.text, 1.0)
                for line in result.lines]

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG")
    return asyncio.run(recognize(buf.getvalue()))


def pct_to_px(box):
    W, H = pyautogui.size()
    x, y, w, h = box
    return int(x * W), int(y * H), int(w * W), int(h * H)


def _imagegrab_retry(bbox, retries=4, delay=0.8):
    """带重试的取屏。

    背景：清晨 06:00 调度时屏幕可能尚未完全唤醒 / 处于锁屏临界状态，
    PIL ImageGrab 会抛 `OSError: screen grab failed`，直接中断 GUI 流程、
    退化到接口兜底（2026-09-08、2026-09-15 两次均发生在 click_avatar 阶段）。
    这类失败多为瞬时，短暂等待后重试通常即可取到画面。
    """
    last = None
    for i in range(retries):
        try:
            return ImageGrab.grab(bbox=bbox)
        except OSError as e:
            last = e
            logging.warning("取屏失败(%d/%d): %s，%.1fs 后重试", i + 1, retries, e, delay)
            time.sleep(delay)
    raise last


def grab_roi(box):
    x, y, w, h = pct_to_px(box)
    x, y = max(0, x), max(0, y)
    # 钳制右/下边界到屏幕尺寸，避免 ImageGrab 越界抛 OSError（多屏/窗口未渲染时易触发）
    sw, sh = pyautogui.size()
    w = max(1, min(x + w, sw) - x)
    h = max(1, min(y + h, sh) - y)
    img = _imagegrab_retry((x, y, x + w, y + h))
    return img, (x, y)


def grab_roi_px(box):
    x, y, w, h = [int(v) for v in box]
    x, y = max(0, x), max(0, y)
    # 钳制右/下边界到屏幕尺寸，避免 ImageGrab 越界抛 OSError（多屏/窗口未渲染时易触发）
    sw, sh = pyautogui.size()
    w = max(1, min(x + w, sw) - x)
    h = max(1, min(y + h, sh) - y)
    img = _imagegrab_retry((x, y, x + w, y + h))
    return img, (x, y)


def _as_float(v, default=0.0):
    """把 OCR 置信度安全转为 float。

    背景：RapidOCR 部分版本返回的 score 是字符串（如 '0.79'）或 numpy 标量，
    下游一旦做 `score > x` 比较或 `-score` 取负就会抛
    `TypeError: bad operand type for unary -: 'str'`，
    导致整个领取流程中断（2026-09-03 崩溃点：find_claim_button）。
    统一在此收敛，杜绝这一类错误。"""
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def ocr_text(img):
    """OCR 主入口：首选 Windows 原生，失败回退 RapidOCR。返回【原 img 空间】坐标。
    调用方拿到后直接加 roi_origin 即为全局屏幕坐标，无需关心内部缩放。"""
    small, scale = _resize_pil(img, 800)
    try:
        texts = _ocr_windows(small)
    except Exception as e:
        log.debug("Windows OCR 不可用，回退 RapidOCR: %s", e)
        texts = _ocr_rapid(small)
    # 缩放回原 img 空间，避免点击定位偏移
    if scale < 1.0:
        def rs(b):
            return [[int(px / scale), int(py / scale)] for (px, py) in b]
        texts = [(rs(b), t, s) for (b, t, s) in texts]
    # 统一把置信度收敛为 float：RapidOCR 某些版本会返回字符串置信度，
    # 下游对 score 做取负/数值比较时会抛 TypeError（2026-09-03 实测崩溃）。
    return [(b, t, _as_float(s)) for (b, t, s) in texts]


def save_debug(img, name):
    if not CONFIG.get("debug"):
        return
    d = CONFIG.get("debug_dir")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, name)
    img.save(path)
    log.info("[DEBUG] 截图已保存: %s", path)


def dump_ocr(texts, label=""):
    if not CONFIG.get("debug"):
        return
    log.info("[DEBUG OCR %s] 共识别 %d 条:", label, len(texts))
    for box, text, score in texts:
        log.info("[DEBUG OCR]   %s  %s", score, text)


def find_keyword(texts, keywords, roi_origin):
    best = None
    for box, text, score in texts:
        # OCR（尤其 Windows 原生）常在字/词间插入空格，比对前去空格，避免漏命中
        t_norm = text.replace(" ", "")
        for kw in keywords:
            if kw.replace(" ", "") in t_norm:
                xs = [p[0] for p in box]
                ys = [p[1] for p in box]
                cx = (min(xs) + max(xs)) / 2 + roi_origin[0]
                cy = (min(ys) + max(ys)) / 2 + roi_origin[1]
                sc = _as_float(score)
                if best is None or sc > _as_float(best[3]):
                    best = (cx, cy, text, sc)
    return best


def find_claim_button(texts, roi_origin):
    """在签到卡面 OCR 结果中精准定位【立即领取】按钮，严格排除干扰文案：
      - 累计领取：累计积分统计，不是可点击按钮
      - 已领取 / 今日已领 / 今日已领取：已领状态文字，不是按钮
    只返回真正的领取动作按钮坐标 (cx, cy, text, score)，找不到返回 None。
    这样三种文案被明确区分：领取(按钮) / 累计领取(统计) / 今日已领(状态)。
    ⚠️ 不能直接用子串 "领取" 去全文匹配——「累计领取」同样含 "领取"，
       会误命中统计文案而非按钮（2026-09-01 实测误点失败根因）。"""
    cands = []
    for box, text, score in texts:
        t = text.replace(" ", "")
        if "领取" not in t:
            continue
        # 排除非按钮文本（累计统计 / 已领状态）
        if "累计" in t or "已领" in t or "今日已领" in t:
            log.debug("跳过非按钮文案: %r", text)
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        cx = (min(xs) + max(xs)) / 2 + roi_origin[0]
        cy = (min(ys) + max(ys)) / 2 + roi_origin[1]
        # 含「立即」优先（真正的「立即领取」按钮）；纯「领取」兜底（OCR 拆词时）
        prio = 0 if "立即" in t else 1
        cands.append((prio, -_as_float(score), cx, cy, text))
    if not cands:
        return None
    # 先按优先级（立即领取 > 纯领取），再按置信度
    cands.sort(key=lambda c: (c[0], c[1]))
    _, _, cx, cy, text = cands[0]
    return (cx, cy, text, 1.0)


# 已领状态判断用的兜底关键字集合（见 _is_already_claimed）。
# 「已领」是已领状态的最强单一标志：未领按钮是「立即领取」(不含「已领」)，
# 卡面统计是「累计领取」(不含「已领」)，二者都不含「已领」，故「已领」专指已领标签。
ALREADY_KW = ["已领", "今日已领", "已领取", "今日已领取"]


def _homoglyph_norm(s):
    """OCR 常见形近字归一化，提升状态识别鲁棒性。
    最主要混淆：「已」(已领/今日已领) 常被误读为「己」或「巳」；
    归一化后再做子串匹配，避免把「今日己领」漏判为未领。"""
    rep = {"己": "已", "巳": "已"}
    for a, b in rep.items():
        s = s.replace(a, b)
    return s


def _is_already_claimed(texts):
    """在 OCR 结果中判断是否处于「今日已领」状态。
    用形近字归一化 + 兜底关键字「已领」(已领/今日已领/已领取 均含「已领」)，
    对 OCR 形近字错误（如「今日己领」）也鲁棒。返回 True/False。"""
    norm = _homoglyph_norm(" ".join(t[1] for t in texts).replace(" ", ""))
    return any(k in norm for k in ALREADY_KW)


def click_at(cx, cy):
    pyautogui.moveTo(cx, cy, duration=0.15)
    pyautogui.click()
    time.sleep(CONFIG["action_delay"])


def _is_image_blank(img, threshold=1500):
    """快速判断截图是否接近空白（纯色/极少纹理）。
    用缩略图的像素标准差估算：低方差 = 接近纯色 = 空白。
    用于区分「OCR 真的读不到文字」和「截图本身就是空白的（窗口未渲染）」两种情况。"""
    try:
        import statistics
        thumb = img.resize((64, 64), Image.LANCZOS)
        pixels = list(thumb.convert("L").getdata())
        # 像素值的标准差：纯色图 ≈ 0，有内容的图 >> 0
        return statistics.stdev(pixels) < threshold
    except Exception:
        return False  # 判断失败时保守返回「非空白」，让上层继续处理


def _card_changed(img_before, img_after, frac_threshold=0.003):
    """比较点击「领取」前后两张整窗截图，判断【签到卡面区域】是否发生明显像素变化。
    用于 OCR 对该卡面不可靠时的领取成功验证：点击「领取」后卡片会从「立即领取」按钮
    切换为「今日已领」文字，左下角按钮区域像素必然剧变；若卡面几乎不变，说明点击未生效
    （已领/点偏）。只比对左下角卡面 ROI（x:0~30%W, y:55%~100%H），避开聊天区/侧边栏动画噪声。
    用「强变化像素占比」而非均值——卡面变化集中在按钮小区域，均值会被大块背景稀释。
    返回 (changed: bool, frac: float)，frac 为 |Δgray|>25 的像素占比，便于调参观察。"""
    try:
        import numpy as np
        W, H = img_before.size
        # crop 的 box 是 (left, top, right, bottom)，bottom = top + height
        roi = (0, int(H * 0.55), int(W * 0.30), int(H * 0.55) + int(H * 0.45))
        b = np.asarray(img_before.crop(roi).convert("L").resize((320, 240)))
        a = np.asarray(img_after.crop(roi).convert("L").resize((320, 240)))
        diff = np.abs(b.astype(int) - a.astype(int))
        frac = float((diff > 25).mean())
        return frac > frac_threshold, frac
    except Exception:
        return False, 0.0  # 差异判断失败时保守返回「未变化」，让上层走失败/重试分支


# ---------------------- 升级弹窗 × 模板匹配（比 OCR 更稳） ----------------------
def _capture_template(cx, cy, half=30):
    """截取以 (cx,cy) 为中心 half*2 见方的区域，用作「关闭按钮 ×」的匹配模板。"""
    x0 = max(0, int(cx - half)); y0 = max(0, int(cy - half))
    return _imagegrab_retry((x0, y0, x0 + 2 * half, y0 + 2 * half))


def _match_template_region(img_gray, tpl_gray, x0, y0, x1, y1, threshold=0.5):
    """在 img_gray 的 (x0,y0)-(x1,y1) 子区域内用归一化互相关(NCC)匹配 tpl_gray。
    返回 (命中中心x(图片坐标), 命中中心y, 分数) 或 None。依赖 numpy 的 sliding_window_view。"""
    import numpy as np
    try:
        from numpy.lib.stride_tricks import sliding_window_view
    except Exception:
        return None
    a = np.asarray(img_gray, dtype=np.float32)
    t = np.asarray(tpl_gray, dtype=np.float32)
    th, tw = t.shape
    region = a[y0:y1, x0:x1]
    rh, rw = region.shape
    if rh < th or rw < tw:
        return None
    ta = t - t.mean()
    ta_norm = float(np.sqrt((ta ** 2).sum()))
    if ta_norm == 0:
        return None
    windows = sliding_window_view(region, (th, tw))  # (rh-th+1, rw-tw+1, th, tw)
    wflat = windows.reshape(-1, th * tw).astype(np.float32)
    wmean = wflat.mean(axis=1, keepdims=True)
    wa = wflat - wmean
    wa_norm = np.sqrt((wa ** 2).sum(axis=1))
    scores = (wa * ta.flatten()).sum(axis=1) / (wa_norm * ta_norm + 1e-8)
    best = int(scores.argmax())
    best_score = float(scores[best])
    if best_score < threshold:
        return None
    gw = rw - tw + 1
    gy = best // gw
    gx = best % gw
    return (x0 + gx + tw // 2, y0 + gy + th // 2, best_score)


# ---------------------- Windows 弹窗通知 ----------------------
# 三种结果用【不同标题 + 不同图标 + 不同提示音】区分，远看/远听即可分辨
#   MB_ICONASTERISK(0x40)=信息音 | MB_ICONEXCLAMATION(0x30)=警告音 | MB_ICONHAND(0x10)=错误音
_NOTIFY_SOUND = {64: 0x40, 48: 0x30, 16: 0x10}


def _notify_blocking(title, message, icon_type):
    """在独立线程里跑阻塞式 MessageBoxW，避免无人值守时卡住主流程。"""
    try:
        ctypes.windll.user32.MessageBoxW(0, message, title, icon_type)
    except Exception as e:
        log.warning("弹窗通知失败: %s", e)


def notify(title, message, icon_type=64):
    """弹出 Windows 原生通知（不依赖额外包）
    icon_type: 64=信息(i)/ℹ️  | 48=感叹号(!)/⚠️ | 16=错误(x)/❌
    同时播放与图标匹配的系统提示音，便于无人值守时听声辨状态。

    ⚠️ 关键：无人值守（任务计划/自动化）场景下必须【非阻塞】——原实现直接调阻塞式
    MessageBoxW 等待用户点「确定」，无人值守时没人点，进程会一直挂到外部 timeout 强杀
    （EXIT_CODE=124），既误报失败、又可能在用户不知情时弹窗。
    策略：优先用 MessageBoxTimeoutW（指定毫秒后自动消失）；该 API 个别 Windows 版本未导出
    时，退回 daemon 线程里跑阻塞弹窗（主线程立即返回、进程可正常退出，不 join）。
    """
    try:
        sound = _NOTIFY_SOUND.get(icon_type, 0x40)
        ctypes.windll.user32.MessageBeep(sound)
    except Exception:
        pass
    try:
        # MessageBoxTimeoutW(hwnd, text, title, type, wLanguageId, dwMilliseconds)
        # 参数 5 为语言 ID（0=系统默认），参数 6 为自动消失毫秒数（6000ms）。
        ctypes.windll.user32.MessageBoxTimeoutW(
            0, message, title, icon_type, 0, 6000
        )
    except Exception:
        # 极少数版本未导出 MessageBoxTimeoutW → 退回独立线程的阻塞弹窗（daemon，不 join）
        try:
            t = threading.Thread(
                target=_notify_blocking, args=(title, message, icon_type),
                daemon=True,
            )
            t.start()
        except Exception as e:
            log.warning("弹窗通知失败: %s", e)


def notify_success():
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    notify(
        "✅ 领取成功 · WorkBuddy 签到",
        f"今日积分已领取！\n\n时间：{now}\n获得：+100 通用积分\n\n明天记得再来~",
        icon_type=64,
    )


def notify_already():
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    notify(
        "ℹ️ 今日已领 · WorkBuddy 签到",
        f"今天已经领过啦，无需重复操作。\n\n时间：{now}\n状态：今日已领取 ✅",
        icon_type=48,
    )


def notify_fail(reason="未知原因"):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    notify(
        "❌ 领取失败 · WorkBuddy 签到",
        f"自动领取未能完成。\n\n时间：{now}\n原因：{reason}\n\n请手动领取，或重新运行 teach.bat 校准坐标。",
        icon_type=16,
    )


def api_fallback_dispatch():
    """GUI 全部放弃后，尝试接口兜底签到。成功（已签/已领）返回 True 并已弹窗通知；
    跳过（无登录态/接口异常/网络失败）返回 False，调用方应改走 notify_fail。
    本函数内部已捕获所有异常，绝不抛出，也绝不打印 token。"""
    if not CONFIG.get("api_fallback", True):
        log.info("[api兜底] 已关闭（api_fallback=False），跳过接口签到")
        return False
    base = CONFIG.get("api_base") or getattr(api_checkin, "DEFAULT_BASE", "")
    try:
        res = api_checkin.try_api_fallback(base)
    except Exception as e:
        log.exception("[api兜底] 调用异常: %s", e)
        return False
    if res == "success":
        log.info("[api兜底] 接口签到成功 ✅")
        notify_success()
        return True
    if res == "already":
        log.info("[api兜底] 接口确认今日已签 ✅")
        notify_already()
        return True
    log.warning("[api兜底] 未执行（无有效登录态 / 接口或网络异常），回退 GUI 失败通知")
    return False


# ---------------------- 窗口唤醒/置顶 ----------------------
def find_workbuddy_exe():
    """自动探测 WorkBuddy 可执行文件路径（窗口未运行时用于自动拉起）。
    探测顺序：① 用户显式配置 workbuddy_exe；② 常见安装目录候选；
    ③ 递归扫描 Program Files / LocalAppData Programs；④ 注册表 Uninstall 扫描。
    返回 exe 路径字符串或 None。"""
    import glob as _glob
    # ① 用户显式配置优先
    cfg = CONFIG.get("workbuddy_exe", "")
    if cfg and os.path.exists(cfg):
        return cfg
    # ② 常见安装目录候选（Electron 类应用默认装到 LocalAppData\Programs）
    candidates = [
        r"%LOCALAPPDATA%\Programs\WorkBuddy\WorkBuddy.exe",
        r"%LOCALAPPDATA%\WorkBuddy\WorkBuddy.exe",
        r"%APPDATA%\Local\Programs\WorkBuddy\WorkBuddy.exe",
        r"%APPDATA%\WorkBuddy\WorkBuddy.exe",
        r"%ProgramFiles%\WorkBuddy\WorkBuddy.exe",
        r"%ProgramFiles(x86)%\WorkBuddy\WorkBuddy.exe",
    ]
    for c in candidates:
        try:
            p = os.path.expandvars(c)
        except Exception:
            continue
        if os.path.exists(p):
            return p
    # ③ 递归扫描常见根目录
    scan_roots = []
    for env in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)", "APPDATA"):
        v = os.environ.get(env)
        if v:
            scan_roots.append(os.path.join(v, "Programs"))
            scan_roots.append(v)
    up = os.environ.get("USERPROFILE")
    if up:
        scan_roots.append(up)
    for root in scan_roots:
        if not os.path.isdir(root):
            continue
        for hit in _glob.glob(os.path.join(root, "**", "WorkBuddy.exe"), recursive=True):
            low = hit.lower()
            if "uninstall" in low or "update" in low or "helper" in low:
                continue
            return hit
    # ④ 注册表 Uninstall 扫描
    try:
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for sub in (r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
                        r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"):
                try:
                    key = winreg.OpenKey(hive, sub)
                except Exception:
                    continue
                for i in range(1024):
                    try:
                        name = winreg.EnumKey(key, i)
                    except OSError:
                        break
                    try:
                        subkey = winreg.OpenKey(key, name)
                        disp = winreg.QueryValueEx(subkey, "DisplayName")[0]
                    except Exception:
                        continue
                    if "workbuddy" not in disp.lower():
                        continue
                    try:
                        loc = winreg.QueryValueEx(subkey, "InstallLocation")[0]
                        cand = os.path.join(loc, "WorkBuddy.exe")
                        if os.path.exists(cand):
                            return cand
                    except Exception:
                        pass
                    try:
                        icon = winreg.QueryValueEx(subkey, "DisplayIcon")[0].split(",")[0].strip()
                        if icon.lower().endswith(".exe") and os.path.exists(icon):
                            return icon
                    except Exception:
                        pass
    except Exception as e:
        log.debug("注册表扫描 WorkBuddy 失败: %s", e)
    return None


def wake_workbuddy():
    global _WORKBUDDY_WIN
    for title in CONFIG["window_titles"]:
        try:
            wins = gw.getWindowsWithTitle(title)
        except Exception:
            wins = []
        # 排除文件资源管理器等，只保留真正的应用窗口
        wins = [w for w in wins if not is_explorer(getattr(w, "_hWnd", None))]
        if not wins:
            continue
        # 优先精确标题匹配（应用窗口标题通常是 "WorkBuddy"，文件夹名 "Workbuddy- Clockin" 不会误中）
        selected = None
        for win in wins:
            if win.title.strip().lower() == title.lower():
                selected = win
                break
        if selected is None:
            selected = wins[0]  # 回退：取第一个非资源管理器窗口
        win = selected
        try:
            if getattr(win, "isMinimized", False):
                try:
                    win.restore()
                except Exception:
                    pass
            # 最大化：任务计划程序下 SetForegroundWindow 可能被系统前台锁拦截，
            # 但 ShowWindow(SW_MAXIMIZE) 通常可用；即便失败也不致命——
            # 头像/菜单用「窗口相对坐标」、领取用「整窗 OCR」，均不依赖最大化状态。
            try:
                hwnd = int(win._hWnd)
                u32 = ctypes.windll.user32
                u32.ShowWindow(hwnd, 9)   # SW_RESTORE
                time.sleep(0.3)
                u32.ShowWindow(hwnd, 3)   # SW_MAXIMIZE
                time.sleep(0.6)
                u32.SetForegroundWindow(hwnd)  # 可能被拦截，非致命
            except Exception as e:
                log.warning("最大化/激活窗口失败（将以当前窗口状态继续）: %s", e)
            # 置顶，避免被文件管理器/cmd 遮挡导致点偏
            try:
                set_topmost(win, True)
            except Exception:
                pass
            time.sleep(0.5)
            _WORKBUDDY_WIN = win
            log.info("已处理窗口: %s  rect=(%d,%d %dx%d) 最大化=%s",
                     title, win.left, win.top, win.width, win.height,
                     getattr(win, "isMaximized", "?"))
            return True
        except Exception as e:
            log.warning("激活窗口失败: %s", e)
    # 窗口未找到：尝试自动探测并启动 WorkBuddy（无需手动配置路径）
    exe = CONFIG.get("workbuddy_exe", "")
    if not (exe and os.path.exists(exe)):
        exe = find_workbuddy_exe()
    if exe and os.path.exists(exe):
        log.info("未找到运行中的 WorkBuddy，自动启动: %s", exe)
        try:
            subprocess.Popen([exe])
        except Exception as e:
            log.error("启动 WorkBuddy 失败: %s", e)
            return False
        time.sleep(CONFIG["launch_wait"])
        for title in CONFIG["window_titles"]:
            try:
                wins = gw.getWindowsWithTitle(title)
            except Exception:
                wins = []
            wins = [w for w in wins if not is_explorer(getattr(w, "_hWnd", None))]
            if wins:
                _WORKBUDDY_WIN = wins[0]
                log.info("已自动启动并定位窗口: %s", title)
                return True
        log.error("已启动 WorkBuddy，但 %d 秒后仍未能定位其窗口（可能停留在登录页）", CONFIG["launch_wait"])
        return False
    log.error("未找到运行中的 WorkBuddy，且自动探测未找到安装路径，无法唤醒")
    return False


def _get_class(hwnd):
    """取窗口类名，用于排除文件资源管理器（CabinetWClass）"""
    try:
        buf = ctypes.create_unicode_buffer(256)
        ctypes.windll.user32.GetClassNameW(int(hwnd), buf, 256)
        return buf.value
    except Exception:
        return ""


def is_explorer(hwnd):
    return _get_class(hwnd) in ("CabinetWClass", "ExploreWClass")


def set_topmost(win, topmost=True):
    """临时把 WorkBuddy 置于所有窗口最前，避免被文件管理器/cmd 遮挡导致点偏"""
    try:
        hwnd = int(win._hWnd)
    except Exception as e:
        log.warning("获取窗口句柄失败: %s", e)
        return
    flag = -1 if topmost else -2  # HWND_TOPMOST / HWND_NOTOPMOST
    ctypes.windll.user32.SetWindowPos(
        hwnd, flag, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)


# ---------------------- 关闭遮挡弹窗 / 提前检测已领 ----------------------
# 弹窗检测结果码（供 main() 分支处理）
_POPUP_OK = "ok"              # 无弹窗，正常继续
_POPUP_DISMISSED = "dismissed"  # 新版本弹窗已关闭，继续
_POPUP_ALREADY = "already"      # 检测到「今日已领/已领取」，可短路报已领
_POPUP_FAIL = "fail"           # 有弹窗但关不掉，应中止

def dismiss_update_popup():
    """扫描左下角区域（头像/签到卡片可能出现的位置），处理两类情况：
    ① 「新版本就绪」更新弹窗 → 自动关闭 ×；
    ② Buddy加油站签到卡片残留（含「今日已领/已领取」）→ 返回 already，主流程短路报已领。
    返回 _POPUP_* 状态码。

    关键：头像与升级弹窗都在左下角同一区域，弹窗一旦出现就遮挡头像，
    必须【先可靠关掉弹窗】再点头像。关闭用「× 模板图像匹配」而非 OCR 文字识别——
    该弹窗 OCR 经常读出乱码（实测日志：popup_check.png 整片乱码），纯文字判定会漏检，
    导致后续误点被遮挡的头像、整条流程失败。
    """
    W, H = pyautogui.size()
    # 左下角区域：覆盖头像区 + 签到卡片弹出位置
    roi = (0, int(H * 0.60), int(W * 0.70), int(H * 0.40))
    update_kw = ["新版本就绪", "新版本", "版本就绪", "发现新版本"]
    claimed_kw = ["今日已领", "已领取", "今日已领取"]
    # 签到上下文关键词：加油站抽屉必含其一（每日可领/累计领取/Buddy加油站…）。
    # 仅当「已领」类词 与 签到上下文 同时出现，才判定为已领卡片——
    # 否则会把聊天记录里出现的「今日已领」误判成已领取（2026-09-02 实测误判根因：
    # 扫描 ROI 覆盖整片聊天对话区，裸子串匹配命中聊天里的「今日已领」→ 直接 notify_already 短路）。
    checkin_ctx = ["每日可领", "累计领取", "Buddy加油站", "签到领积分", "通用积分"]

    def _is_claimed(text):
        """是否是真实的『已领』签到卡片，而非聊天里的孤立『今日已领』字样。"""
        return (any(k in text for k in claimed_kw)
                and any(c in text for c in checkin_ctx))

    global _WORKBUDDY_WIN
    win = _WORKBUDDY_WIN
    calib = load_calib()
    tpl_path = os.path.join(base_dir(), "data", "popup_close_template.png")
    have_tpl = os.path.exists(tpl_path)

    def _detect():
        try:
            # 注意：roi 此处是【像素】坐标（已在下方用 pyautogui.size() 算好），
            # 必须用 grab_roi_px；若误用 grab_roi 会再乘一次屏幕尺寸，
            # 触发 PIL 解压炸弹异常（Image size exceeds limit），导致检测整段被吞掉、
            # 误判为「无弹窗」而点向被遮挡的头像。
            img, origin = grab_roi_px(roi)
            if CONFIG.get("debug"):
                save_debug(img, "popup_check.png")
            texts = ocr_text(img)
            if CONFIG.get("debug"):
                dump_ocr(texts, "popup")
            full = " ".join(t[1] for t in texts).replace(" ", "")
            return img, origin, texts, full
        except Exception as e:
            log.warning("检测左下角弹窗异常: %s", e)
            return None, None, None, ""

    def _popup_present(img, origin):
        """用 × 模板 + OCR 双重判断是否仍有升级弹窗。
        返回 (是否还在, 模板命中的屏幕坐标或 None)。"""
        if have_tpl and win is not None and calib.get("popup_close_dx_left") is not None:
            try:
                tpl = Image.open(tpl_path).convert("L")
                ax = (win.left + int(calib["popup_close_dx_left"])) - origin[0]
                ay = (win.bottom - int(calib["popup_close_dy_bottom"])) - origin[1]
                m = _match_template_region(
                    img.convert("L"), tpl,
                    max(0, int(ax) - 60), max(0, int(ay) - 60),
                    min(img.width, int(ax) + 60), min(img.height, int(ay) + 60),
                    threshold=0.6)
                if m:
                    hx, hy = m[0] + origin[0], m[1] + origin[1]
                    # 命中位置必须贴近校准 × 点，否则视为误报
                    # （左下角其它图标/文字也会与 × 模板撞形，搜索半径过大时会被误命中，
                    #  导致「弹窗已关却被误判仍在」→ 流程卡死在点头像之前）
                    cx0 = win.left + int(calib["popup_close_dx_left"])
                    cy0 = win.bottom - int(calib["popup_close_dy_bottom"])
                    if abs(hx - cx0) <= 60 and abs(hy - cy0) <= 60:
                        return True, (hx, hy)
                    log.debug("× 模板命中(%d,%d)偏离校准点(%.0f,%.0f)过远，视为误报",
                              hx, hy, cx0, cy0)
            except Exception as e:
                log.debug("模板匹配异常(回退OCR): %s", e)
        # OCR 兜底
        try:
            full = " ".join(t[1] for t in ocr_text(img)).replace(" ", "")
        except Exception:
            full = ""
        return (any(k in full for k in update_kw), None)

    try:
        img, origin, texts, full = _detect()
        if img is None:
            return _POPUP_OK

        # ---- 优先检查：是否已有「今日已领」签到卡片残留 ----
        # 必须「已领」类词 + 签到上下文共现，防止聊天文字误判（见 _is_claimed 注释）
        if _is_claimed(full):
            hit = [k for k in claimed_kw if k in full][0]
            log.info("左下角检测到签到抽屉『%s』→ 今日已领，无需再走点头像/开菜单流程 ✅", hit)
            return _POPUP_ALREADY

        # ---- 处理「新版本就绪」遮挡弹窗 ----
        # 策略：只要校准过 × 坐标就【无条件尝试关闭】（不依赖 OCR 先判定弹窗存在）。
        # 原因：该弹窗 OCR 经常读成乱码（实测 popup_check.png 整片无意义汉字），
        # 若等 OCR 命中"新版本就绪"才关，会永远漏检 → 弹窗持续遮挡头像 → 整条流程失败。
        # 没有弹窗时点到空白处也无害（不会误触任何按钮）。
        if win is not None and calib.get("popup_close_dx_left") is not None:
            cx = win.left + int(calib["popup_close_dx_left"])
            cy = win.bottom - int(calib["popup_close_dy_bottom"])
            log.info("按校准坐标尝试关闭升级弹窗 ×: (%.0f, %.0f)（无论 OCR 是否检测到弹窗文字）", cx, cy)
            for attempt in range(3):
                click_at(cx, cy)
                time.sleep(0.9)
                img2, origin2, _, full2 = _detect()
                if _is_claimed(full2):
                    log.info("关闭后露出签到卡片 → 今日已领 ✅")
                    return _POPUP_ALREADY
                # 用模板复核弹窗是否还在（若有模板的话）
                still, hit = _popup_present(img2, origin2)
                if not still:
                    log.info("升级弹窗已关闭 ✅")
                    return _POPUP_DISMISSED
                if hit:
                    cx, cy = hit
                    log.info("弹窗仍在，按模板命中位置重试: (%.0f, %.0f)", cx, cy)
                else:
                    log.warning("弹窗可能仍在（OCR+模板均无法确认），重试(第%d次)", attempt + 1)
            log.error("升级弹窗未能关闭，中止流程以避免误操作")
            return _POPUP_FAIL

        # ---- 未校准 × 模板：走 OCR 检测 + 顶边扫描（兼容未校准情形） ----
        if not any(k in full for k in update_kw):
            return _POPUP_OK

        log.info("检测到「新版本就绪」弹窗（无模板，走 OCR 扫描关闭）...")

        # 定位 × 关闭按钮：OCR 只能识别文字，× 是卡片右上角的图形按钮，
        # 标题("新版本就绪")在左、× 在卡片右上角，二者之间多为空白。
        # 因此沿卡片【顶边】从"标题右上"向右逐点扫描，必能命中 ×；
        # 扫到空白不会误触（卡片顶边只有标题与 × 两个可点元素）。
        title_box = None
        for box, text, _ in texts:
            if any(k in text.replace(" ", "") for k in update_kw):
                title_box = box
                break
        all_x = [p[0] + origin[0] for box, _, _ in texts for p in box]
        all_y = [p[1] + origin[1] for box, _, _ in texts for p in box]
        if not all_x or not all_y:
            log.warning("弹窗文字坐标异常，无法定位关闭按钮")
            return _POPUP_FAIL
        top_y = min(all_y) - 4
        if title_box is not None:
            tbx = [p[0] + origin[0] for p in title_box]
            x_start = max(tbx) + 8
        else:
            x_start = min(all_x)
        x_end = max(all_x) + 40
        # 在顶边生成候选 × 位置（标题右缘 → 卡片右缘外），覆盖不同尺寸弹窗
        xs = sorted({int(x_start), int((x_start + x_end) / 2), int(x_end),
                     int(x_start + 20), int(x_end - 10)})
        xs = [x for x in xs if x >= x_start - 1]
        candidates = [(x, top_y) for x in xs]

        for attempt in range(4):
            for cx, cy in candidates:
                log.info("点击弹窗关闭按钮 × (第%d轮 候选): (%.0f, %.0f)", attempt + 1, cx, cy)
                click_at(cx, cy)
                time.sleep(0.7)
                _, _, full2 = _detect()
                # 关闭后复检：是否变成了「今日已领」
                if _is_claimed(full2):
                    log.info("关闭弹窗后露出签到卡片 → 今日已领 ✅")
                    return _POPUP_ALREADY
                if not any(k in full2 for k in update_kw):
                    log.info("更新弹窗已关闭 ✅")
                    return _POPUP_DISMISSED
            log.warning("第%d轮候选点均未关闭弹窗，重试...", attempt + 1)
            time.sleep(0.5)
        log.error("更新弹窗未能关闭，中止流程以避免误操作")
        return _POPUP_FAIL
    except Exception as e:
        log.warning("处理弹窗时异常（为安全起见中止，避免误点被遮挡的头像）: %s", e)
        return _POPUP_FAIL


# ---------------------- 头像定位 ----------------------
def locate_avatar(win, calib):
    """返回头像绝对坐标 (ax, ay)。优先校准点 > 用户名锚定 > 偏移回退"""
    # 1) 校准点（相对窗口矩形，最大化后依然有效）
    if calib and "avatar_dx_left" in calib and win is not None:
        return win.left + calib["avatar_dx_left"], win.bottom - calib["avatar_dy_bottom"]
    # 2) OCR 锚定左下角用户名，头像在其左侧同一行
    W, H = pyautogui.size()
    region = (0, int(H * 0.86), int(W * 0.22), int(H * 0.14))
    try:
        img, origin = grab_roi_px(region)
        texts = ocr_text(img)
        if CONFIG.get("debug"):
            save_debug(img, "avatar_search.png")
            dump_ocr(texts, "avatar_search")
        anchor = CONFIG.get("avatar_anchor", "Skyblueee")
        for box, text, score in texts:
            if anchor in text:
                xs = [p[0] for p in box]
                ys = [p[1] for p in box]
                cx = (min(xs) + max(xs)) / 2 + origin[0]
                cy = (min(ys) + max(ys)) / 2 + origin[1]
                # 头像在用户名左侧：以用户名文本左边缘再往左 22px 作为头像中心
                left_x = min(xs) + origin[0]
                ax = left_x - 22
                ay = cy
                log.info("OCR 锚定到 '%s' (%.0f,%.0f)，头像定位于 (%.0f,%.0f)",
                         text, cx, cy, ax, ay)
                return ax, ay
    except Exception as e:
        log.warning("头像锚定 OCR 失败: %s", e)
    # 3) 偏移回退
    if win is not None:
        ox = CONFIG.get("avatar_offset_x", 36)
        oy = CONFIG.get("avatar_offset_y", 46)
        return win.left + ox, win.bottom - oy
    ox = CONFIG.get("avatar_offset_x", 36)
    oy = CONFIG.get("avatar_offset_y", 46)
    return ox, H - oy


def _grab_avatar_region(win):
    """截取头像所在的左下侧边栏区域（用于菜单弹出检测）。"""
    W, H = pyautogui.size()
    region = (0, int(H * 0.55), int(W * 0.30), int(H * 0.45))
    return grab_roi_px(region)


def _avatar_menu_opened(win, img=None, origin=None):
    """点击头像后，侧边栏应弹出用户菜单。用 OCR 检测已知菜单项作为『菜单已开』正信号。"""
    if img is None:
        try:
            img, origin = _grab_avatar_region(win)
        except Exception:
            return False
    try:
        texts = ocr_text(img)
        full = " ".join(t[1] for t in texts).replace(" ", "")
        menu_kw = ["加油站", "设置", "退出", "个人中心", "账号"]
        if any(k in full for k in menu_kw):
            return True
    except Exception as e:
        log.debug("菜单 OCR 异常: %s", e)
    return False


def _region_changed(img_a, img_b, thr=0.003):
    """两图灰度差异像素占比是否超过阈值（检测头像点击是否产生可见变化）。"""
    import numpy as np
    a = np.asarray(img_a.convert("L"), dtype=np.float32)
    b = np.asarray(img_b.convert("L"), dtype=np.float32)
    h = min(a.shape[0], b.shape[0]); w = min(a.shape[1], b.shape[1])
    a = a[:h, :w]; b = b[:h, :w]
    return (np.abs(a - b) > 30).mean() > thr


def click_avatar(win, calib):
    ax, ay = locate_avatar(win, calib)
    log.info("点击头像位置: (%.0f, %.0f)", ax, ay)
    click_at(ax, ay)
    if CONFIG.get("debug"):
        # 截图左下角区域（最大化后头像稳定在此），确认是否点到头像、菜单是否弹出
        W, H = pyautogui.size()
        roi = (0, int(H * 0.80), int(W * 0.24), int(H * 0.20))
        img, _ = grab_roi_px(roi)
        save_debug(img, "avatar_area.png")
    return ax, ay


def ocr_click_roi(roi, keywords, step_name):
    for i in range(CONFIG["retries"]):
        img, origin = grab_roi(roi)
        texts = ocr_text(img)
        if CONFIG.get("debug"):
            save_debug(img, f"{step_name}_try{i+1}.png")
            dump_ocr(texts, step_name)
        found = find_keyword(texts, keywords, origin)
        if found:
            cx, cy, text, score = found
            log.info("[%s] 命中 '%s' 坐标(%.0f,%.0f) 置信度%.2f",
                     step_name, text, cx, cy, float(score))
            click_at(cx, cy)
            return True
        log.warning("[%s] 第%d次未识别到 %s，重试", step_name, i + 1, keywords)
        time.sleep(0.8)
    return False


def ocr_click_px(roi_px, keywords, step_name):
    """与 ocr_click_roi 类似，但 roi 为绝对像素 (x, y, w, h)，
    用于「窗口相对」或「整窗」区域，使点击不受是否最大化影响。"""
    for i in range(CONFIG["retries"]):
        img, origin = grab_roi_px(roi_px)
        texts = ocr_text(img)
        if CONFIG.get("debug"):
            save_debug(img, f"{step_name}_try{i+1}.png")
            dump_ocr(texts, step_name)
        found = find_keyword(texts, keywords, origin)
        if found:
            cx, cy, text, score = found
            log.info("[%s] 命中 '%s' (%.0f,%.0f) 置信度%.2f",
                     step_name, text, cx, cy, float(score))
            click_at(cx, cy)
            return True
        log.warning("[%s] 第%d次未识别到 %s，重试", step_name, i + 1, keywords)
        time.sleep(0.8)
    return False


# ---------------------- 校准（teach）模式 ----------------------
def teach():
    log.info("===== 校准模式开始 =====")
    if not wake_workbuddy():
        return
    win = _WORKBUDDY_WIN
    if win is None:
        log.error("未找到 WorkBuddy 窗口，无法校准")
        return
    set_topmost(win, True)
    time.sleep(0.5)
    log.info("窗口 rect=(%d,%d %dx%d)", win.left, win.top, win.width, win.height)

    def wait_pos(prompt):
        input(prompt)
        return pyautogui.position()

    def wait_pos_optional(prompt):
        """与 wait_pos 类似，但允许用户输入 skip / s / 跳 / 跳过 来跳过该步（返回 None）。
        用于「升级弹窗 × 关闭按钮」这类并非每次都出现的校准项。"""
        s = input(prompt)
        if s.strip().lower() in ("skip", "s", "跳", "跳过"):
            return None
        return pyautogui.position()

    calib = {}
    # 1) 头像
    mx, my = wait_pos(">>> [1/4] 请把鼠标移动到【头像】上，然后按回车：")
    calib["avatar_dx_left"] = int(mx - win.left)
    calib["avatar_dy_bottom"] = int(win.bottom - my)
    log.info("头像偏移: dx_left=%d dy_bottom=%d", calib["avatar_dx_left"], calib["avatar_dy_bottom"])
    pyautogui.click(mx, my)
    time.sleep(2.0)

    # 2) Buddy 加油站
    mx2, my2 = wait_pos(">>> [2/4] 菜单已弹出，请把鼠标移动到【Buddy 加油站】上，按回车：")
    calib["menu_dx_left"] = int(mx2 - win.left)
    calib["menu_dy_bottom"] = int(win.bottom - my2)
    log.info("加油站偏移: dx_left=%d dy_bottom=%d", calib["menu_dx_left"], calib["menu_dy_bottom"])
    pyautogui.click(mx2, my2)
    time.sleep(2.0)

    # 3) 领取按钮 + 其周围 ROI（用于 OCR 判断是否已领）
    mx3, my3 = wait_pos(">>> [3/4] 签到窗口已打开，请把鼠标移动到【领取】按钮上，按回车：")
    calib["sign_dx_left"] = int(mx3 - win.left)
    calib["sign_dy_top"] = int(my3 - win.top)
    # 领取按钮周围 560x360 区域（窗口相对），用于 OCR 识别"今日已领"
    calib["sign_roi_rel"] = [
        int(mx3 - win.left - 280), int(my3 - win.top - 180), 560, 360
    ]
    log.info("领取偏移: dx_left=%d dy_top=%d", calib["sign_dx_left"], calib["sign_dy_top"])

    # 4) 升级弹窗 × 关闭按钮（可选）：弹窗并非每次都出现，故允许 skip。
    #    若当前没有弹窗，可先手动触发（如：点头像 -> 检查更新），或输入 skip 跳过本步。
    #    校准后运行时直接按窗口相对偏移点 ×，最稳且与窗口位置/尺寸无关。
    mx4 = wait_pos_optional(
        ">>> [4/4] 请把鼠标移动到【新版本就绪弹窗的 × 关闭按钮】上，按回车；"
        "若当前没有该弹窗可输入 skip 跳过："
    )
    if mx4 is not None:
        calib["popup_close_dx_left"] = int(mx4[0] - win.left)
        calib["popup_close_dy_bottom"] = int(win.bottom - mx4[1])
        log.info("升级弹窗关闭按钮偏移: dx_left=%d dy_bottom=%d",
                 calib["popup_close_dx_left"], calib["popup_close_dy_bottom"])
        # 同时保存 × 关闭按钮的模板图（运行时用图像匹配定位 ×，比 OCR 读文字更稳；
        # 该弹窗 OCR 经常乱码，纯文字判定会漏检导致后续误点头像）
        try:
            tpl = _capture_template(mx4[0], mx4[1], half=30)
            os.makedirs(os.path.join(base_dir(), "data"), exist_ok=True)
            tpl.save(os.path.join(base_dir(), "data", "popup_close_template.png"))
            log.info("升级弹窗 × 模板已保存: %s",
                     os.path.join(base_dir(), "data", "popup_close_template.png"))
        except Exception as e:
            log.warning("保存 × 模板失败（不影响坐标校准）: %s", e)
    else:
        log.info("跳过升级弹窗关闭按钮校准（运行时将走 OCR 扫描关闭）")

    save_calib(calib)
    set_topmost(win, False)
    log.info("===== 校准完成 =====")
    input("校准完成，按回车退出。")


# ---------------------- 主流程 ----------------------
def main():
    log.info("===== WorkBuddy 每日签到开始 =====")
    if not wake_workbuddy():
        notify_fail("未能唤醒 WorkBuddy（请确认客户端已安装并正在运行；自动启动失败时可在 config 配置 workbuddy_exe）")
        return
    time.sleep(1.0)
    win = _WORKBUDDY_WIN
    calib = load_calib()
    have_calib = bool(calib and "avatar_dx_left" in calib)
    if not have_calib:
        log.warning("未找到校准文件 calib.json，使用 OCR+ROI 回退模式（可能不准），建议先运行 teach.bat 校准")

    try:
        if win is not None:
            set_topmost(win, True)
            time.sleep(0.5)

        # 扫描左下角区域：关闭遮挡弹窗 / 提前检测已领卡片
        popup_status = dismiss_update_popup()
        if popup_status == _POPUP_FAIL:
            notify_fail("检测到「新版本就绪」弹窗但未能自动关闭，已中止以防误操作。请手动关闭弹窗后重试")
            return
        if popup_status == _POPUP_ALREADY:
            notify_already()
            return

        # Step1: 点击头像（含菜单弹出验证 + 安全重试）
        if win is not None:
            ax, ay = click_avatar(win, calib)
            time.sleep(1.0)
            snap = _grab_avatar_region(win)
            for _ in range(2):
                if _avatar_menu_opened(win, *snap):
                    log.info("头像菜单已弹出 ✅")
                    break
                # 仅当首击后画面无变化（菜单确实未开）才重击；
                # 若画面已变但 OCR 漏读菜单项，多半菜单已开，保守不再重击以免误关
                cur = _grab_avatar_region(win)
                if _region_changed(snap[0], cur[0]):
                    log.info("头像点击后画面已发生变化，判定菜单已弹出（OCR 漏读关键词），不重击 ✅")
                    break
                log.warning("头像点击后菜单未弹出（画面无变化），重试点击头像")
                click_avatar(win, calib)
                time.sleep(1.0)
                snap = cur
            if CONFIG.get("debug"):
                dbg, _ = _grab_avatar_region(win)
                save_debug(dbg, "avatar_menu_check.png")
        else:
            W, H = pyautogui.size()
            ax, ay = CONFIG["avatar_center"][0] * W, CONFIG["avatar_center"][1] * H
            click_at(ax, ay)
            time.sleep(1.0)

        # Step2: 点击 Buddy 加油站 —— 始终优先 OCR 锚定，calib 仅作回退
        # 根因（2026-09-02 失败）：旧逻辑有 calib 时直接用存死偏移 menu_dx_left/menu_dy_bottom，
        #   WorkBuddy 菜单新增一行后偏移失效 → 点中菜单间隙 → 触发系统浏览器打开营销页。
        # 修复：无论有没有 calib，都先对左侧栏 ROI 做 OCR 找 "Buddy 加油站" 文字并点其质心；
        #   OCR 命中即用（天然免疫菜单布局漂移）；OCR 全重试失败才回退 calib 坐标（若有）。
        clicked = False
        if win is not None:
            side_roi = (win.left,
                        win.top + int(win.height * 0.40),
                        max(200, int(win.width * 0.25)),
                        int(win.height * 0.55))
            clicked = ocr_click_px(side_roi,
                                   ["Buddy 加油站", "加油站", "签到领积分"], "Buddy加油站")
        else:
            clicked = ocr_click_roi(CONFIG["menu_roi"],
                                   ["Buddy 加油站", "加油站", "签到领积分"], "Buddy加油站")
        if not clicked:
            # OCR 兜底失败 → 回退校准坐标（若有）；否则判定找不到入口
            if win is not None and calib and "menu_dx_left" in calib:
                mx = win.left + calib["menu_dx_left"]
                my = win.bottom - calib["menu_dy_bottom"]
                log.warning("OCR 未命中加油站，回退校准坐标 (%.0f, %.0f)", mx, my)
                click_at(mx, my)
                clicked = True
            else:
                if CONFIG.get("debug"):
                    if win is not None:
                        img, _ = grab_roi_px((win.left, win.top, win.width, win.height))
                    else:
                        img, _ = grab_roi((0.0, 0.40, 0.38, 0.58))
                    save_debug(img, "menu_search_full.png")
                log.error("未找到 Buddy 加油站入口，终止")
                notify_fail("未找到 Buddy 加油站入口")
                return
        time.sleep(1.2)

        # Step3: 判断状态并领取
        # 三态处理：
        #  A) 今日已领  -> notify_already（无需操作）
        #  B) 有「领取」按钮（未领）-> 点击 -> 复核成功标志 -> notify_success
        #  C) 卡面已打开但既无「今日已领」也无「领取」按钮 -> 多为 OCR 漏读，重试；
        #     若多次佐证卡面存在（有"Buddy加油站/每日可领"等）仍读不到按钮，保守判"已领"
        # 关键修复（针对「已领却弹失败」）：
        #  ① 已领判定与点击互斥——只读 OCR，不再「兜底点校准坐标」，避免已领误点卡面；
        #  ② 点击领取后复核只认成功标志（今日已领/已领取/领取成功），不盲报；
        #  ③ OCR 偶发漏读时靠重试 + 卡面佐证缓解，把「已领却报失败」压到最低。
        already_kw = ALREADY_KW
        # 卡面佐证：命中说明签到窗口确实打开了，此时若既无"今日已领"也无"领取"按钮，
        # 高概率是 OCR 把"今日已领"漏读了（已领状态本就没有"领取"按钮）。
        sign_window_kw = ["每日可领", "Buddy加油站", "通用积分", "签到", "连登", "积分余额"]
        # 抽屉专属上下文：仅签到抽屉含这些词（每日可领/累计领取/Buddy加油站…）。
        # 状态 A 的「已领」判定必须与之共现，防止聊天里的"已领/今日已领"误判
        # （与入口 _is_claimed 同款修复：整窗 OCR 含聊天区，裸子串会命中聊天文字）。
        drawer_ctx = ["每日可领", "累计领取", "Buddy加油站", "通用积分", "连登"]
        done = False
        last_full = ""
        already_suspect = 0
        if win is not None:
            full_roi = (win.left, win.top, win.width, win.height)
        else:
            full_roi = pct_to_px(CONFIG["sign_roi"])

        # 「领取」按钮聚焦 ROI（屏幕坐标，左下角）——OCR 在小区域上读得清按钮文字
        sign_btn_roi = pct_to_px(CONFIG["sign_btn_roi"])

        for attempt in range(3):
            img, origin = grab_roi_px(full_roi)
            if CONFIG.get("debug"):
                save_debug(img, f"sign_area_try{attempt+1}.png")
            texts = ocr_text(img)
            if CONFIG.get("debug"):
                dump_ocr(texts, "sign")
            full = " ".join([t[1] for t in texts])
            last_full = full
            # OCR 常在汉字间插空格，比对前归一化；并用形近字归一化（已/己/巳）兜底，
            # 否则「今日己领」这类 OCR 误读会被漏判为未领。
            full_norm = _homoglyph_norm(full.replace(" ", ""))

            # 【新增】OCR 空返回检测：截图非空白但 OCR 读不到任何文字 → 多为引擎瞬时空闲/超时
            # 此时不应立刻走"未识别到领取"分支，而是等久一点重试
            img_blank = _is_image_blank(img)
            if not texts and not img_blank:
                log.warning("签到区域截图非空白但 OCR 返回 0 条（可能是引擎瞬时空闲），等待重试...")
                time.sleep(0.6)  # OCR 对签到卡面常读不出文字，缩短等待避免拖慢（命中已领靠后续保守兜底）
                continue

            # 状态 A：今日已领（确定）—— 必须「已领」类词 + 抽屉上下文共现，
            # 防止聊天里的"已领/今日已领"误判（同入口 _is_claimed 修复）。
            if (any(k.replace(" ", "") in full_norm for k in already_kw)
                    and any(c in full_norm for c in drawer_ctx)):
                log.info("识别到「今日已领」→ 今日已领，无需重复操作 ✅")
                notify_already()
                done = True
                break

            # 状态 B：在【左下角聚焦 ROI】中识别「立即领取」按钮（未领）→ 点击并复核
            # 关键：用 find_claim_button 严格区分三种文案——
            #   「领取」(按钮) / 「累计领取」(统计) / 「今日已领」(状态)，
            #   绝不能用子串 "领取" 去匹配（会误命中「累计领取」统计文案，点错位置）。
            # 用聚焦 ROI 而非整窗 OCR，是 2026-08-31 失败的根因修复（见 sign_btn_roi 注释）。
            btn = None
            already_in_roi = False
            for _i in range(CONFIG["retries"]):
                bimg, borigin = grab_roi_px(sign_btn_roi)
                btexts = ocr_text(bimg)
                if CONFIG.get("debug"):
                    save_debug(bimg, "领取按钮_try%d.png" % (_i + 1))
                    dump_ocr(btexts, "领取按钮")
                btn = find_claim_button(btexts, borigin)
                if btn:
                    break
                # 聚焦 ROI 内没找到「立即领取」按钮，但若出现「已领/今日已领」(已领状态标签，
                # 位于按钮原位) → 说明今日已领。该 ROI 是小区域、OCR 读得更准，可补全身 OCR 的漏判。
                if _is_already_claimed(btexts):
                    already_in_roi = True
                    break
                log.warning("[领取按钮] 第%d次未在聚焦 ROI 命中「立即领取」按钮（已排除累计/已领文案），重试", _i + 1)
                time.sleep(0.8)
            if already_in_roi:
                log.info("聚焦 ROI 识别到「今日已领」→ 今日已领，无需重复操作 ✅")
                notify_already()
                done = True
                break
            clicked = False
            if btn:
                cx, cy, text, _ = btn
                log.info("[领取按钮] 命中 '%s' 坐标(%.0f,%.0f)", text, cx, cy)
                click_at(cx, cy)
                clicked = True
            if clicked:
                # 复核改用【卡面像素差异】（OCR 对此卡面不可靠，常返回 0 行）：
                # 点「领取」后卡面会从「立即领取」按钮切换为「今日已领」，按钮区域像素剧变。
                before_img, _ = grab_roi_px(full_roi)
                time.sleep(1.3)
                vimg, _ = grab_roi_px(full_roi)
                if CONFIG.get("debug"):
                    save_debug(vimg, "sign_verify.png")
                changed, frac = _card_changed(before_img, vimg)
                log.info("领取后卡面强变化像素占比=%.4f（阈值=0.003）", frac)
                if changed:
                    log.info("领取后卡面发生明显变化（按钮消失/状态切换）→ 领取成功 ✅")
                    notify_success()
                    done = True
                    break
                log.warning("点击「领取」后卡面无变化（OCR 复核亦不可靠），重试")
                already_suspect = 0  # 既然点到了按钮，就不是「已领漏读」情形
            else:
                # 没有「领取」按钮。若卡面明显是签到窗口，则可能是已领但 OCR 漏读
                if any(k.replace(" ", "") in full_norm for k in sign_window_kw):
                    already_suspect += 1
                    log.warning("未识别到「领取」按钮，但卡面似已打开（疑似已领，第%d次）", already_suspect)
                else:
                    log.warning("第%d次未识别到领取状态（OCR: %r），重试", attempt + 1, full[:60])
            time.sleep(0.9)

        if not done:
            # ---- 最终兜底：按确定性分级处理 ----
            # 场景1：OCR 读到了卡面佐证关键词但始终无「领取」按钮
            #        → 高概率已领（卡面打开 + 无领取按钮 = 已领状态）
            if already_suspect >= 2:
                log.info("多次佐证卡面存在但无「领取」按钮，判为「今日已领」✅")
                notify_already()
            # 场景2：OCR 持续返回空结果（引擎故障，无法判断状态）
            #        → 有校准坐标就盲点一次领取位置再复核；无坐标则报失败
            #        （对积分领取脚本来说：漏领 = 真正损失，误点已领按钮 = 无害）
            elif last_full.strip() == "":
                log.warning("签到区域 OCR 持续返回空结果，无法通过文字判断状态")
                calib = load_calib()
                if have_calib and win is not None and calib.get("sign_dx_left") is not None:
                    before_img, _ = grab_roi_px(full_roi)
                    sx = win.left + int(calib["sign_dx_left"])
                    sy = win.top + int(calib["sign_dy_top"])
                    log.info("回退校准坐标点击领取: (%.0f, %.0f)", sx, sy)
                    click_at(sx, sy)
                    time.sleep(1.5)
                    vimg, _ = grab_roi_px(full_roi)
                    if CONFIG.get("debug"):
                        save_debug(vimg, "sign_verify_fallback.png")
                    changed, frac = _card_changed(before_img, vimg)
                    log.info("校准坐标点击后卡面强变化像素占比=%.4f（阈值=0.003）", frac)
                    if changed:
                        log.info("领取坐标点击后卡面剧变（按钮消失）→ 领取成功 ✅")
                        notify_success()
                        done = True
                    else:
                        log.info("校准坐标点击后卡面无变化 → 已是「今日已领」状态 ✅")
                        notify_already()
                        done = True
                else:
                    # 无校准坐标：用窗口相对位置估算领取按钮位置，尝试点击 + 像素复核
                    if win is not None:
                        est_sx = win.left + int(win.width * 0.03)
                        est_sy = win.top + int(win.height * 0.92)
                        log.info("无校准坐标，估算领取按钮位置: (%.0f, %.0f)", est_sx, est_sy)
                        before_img, _ = grab_roi_px(full_roi)
                        click_at(est_sx, est_sy)
                        time.sleep(1.5)
                        vimg, _ = grab_roi_px(full_roi)
                        changed, frac = _card_changed(before_img, vimg)
                        log.info("估算坐标点击后卡面强变化像素占比=%.4f（阈值=0.003）", frac)
                        if changed:
                            log.info("领取坐标点击后卡面剧变 → 领取成功 ✅")
                            notify_success()
                            done = True
                        else:
                            log.info("估算坐标点击后卡面无变化 → 已是「今日已领」状态 ✅")
                            notify_already()
                            done = True
                    else:
                        if not api_fallback_dispatch():
                            notify_fail("OCR 无法识别签到卡面状态，且无窗口/校准坐标可回退。请运行校准")
            else:
                log.error("未识别到领取状态（最后一次 OCR: %r）", last_full)
                if not api_fallback_dispatch():
                    notify_fail("未能确认领取状态（未看到「领取」按钮，也未看到「今日已领」）。请确认客户端处于签到窗口，或重新运行校准")
    except Exception as e:
        # 顶层兜底：任何未预期异常都弹窗告知，而不是抛原始 traceback
        # （无控制台 exe 下 traceback 对用户不可见，等于"静默崩溃"）
        log.exception("运行异常: %s", e)
        if not api_fallback_dispatch():
            notify_fail("运行异常: %s" % e)
    finally:
        if win is not None:
            set_topmost(win, False)
        log.info("===== 结束 =====")


if __name__ == "__main__":
    _argv = sys.argv[1] if len(sys.argv) > 1 else ""
    if _argv == "teach":
        teach()
    elif _argv == "doctor":
        # 凭据链路自检：只输出环境与格式诊断，绝不输出任何 token 内容
        import json as _json
        print(_json.dumps(wb_credential.doctor(), ensure_ascii=False, indent=2))
    else:
        main()
