# -*- coding: utf-8 -*-
"""WorkBuddy 每日签到 —— 接口兜底方案（纯标准库，零依赖）。

当 GUI 自动化（OCR + 模拟点击）因界面漂移 / OCR 误判 / 窗口未就绪而失败时，
退回「读取本机登录态直调官方签到接口」：
  - 读取 WorkBuddy 客户端本地登录态文件中的 accessToken
  - POST 官方签到接口完成每日签到（接口幂等，今日已签则跳过）

来源与署名
----------
本模块的**接口调用思路**（登录态文件路径、checkin-activity-status / daily-checkin
两个接口路径、请求头构造方式）参考自社区开源项目：
    https://github.com/codeLong1024/workbuddy-checkin  （MIT License）
本项目在其思路上按自身需要重写实现（幂等判定、双域名回退、重试策略、
与 GUI 流程的衔接），未直接复制其源码；特此致谢并注明出处。

凭据来源（5.6.2 起变更）
-----------------------
WorkBuddy 5.6.2 起 accessToken 改为 AES-256-GCM 加密信封，「读文件拿明文 token」
的老办法已失效。取钥/解密统一委托给同目录的 wb_credential.py：
借 WorkBuddy 自带的 Electron 运行时在子进程内就地解密，明文只经管道回传、零落盘。

注意：所调用接口为非公开的客户端内部接口，归腾讯公司所有，可能随时变更或下线。
本项目与腾讯公司无任何隶属、授权或合作关系。详见 README「第三方来源与免责声明」。

安全铁律（务必遵守）：
  - token 仅在本机读取、仅通过 HTTPS 发往官方接口；
  - 绝不打印 / 记录 / 外传 token、uid 或其任意子串到日志、终端或文件。
"""
import json
import logging
import time
import urllib.error
import urllib.request

import wb_credential

logger = logging.getLogger("wb_api")

# 域名（2026-10-10 本机实测三者均 HTTP 200，按顺序回退）
DEFAULT_BASE = "https://copilot.tencent.com/v2/billing/meter"
ALT_BASE = "https://www.codebuddy.cn/v2/billing/meter"
ALT2_BASE = "https://www.workbuddy.cn/v2/billing/meter"

AUTH_FILENAMES = ("workbuddy-desktop.info", "Tencent-Cloud.coding-copilot.info")
RETRIES = 2
RETRY_DELAYS = (3, 6)


def load_checkin_token():
    """读取 (accessToken, uid)。失败返回 (None, None)。

    兼容两种凭据格式：
      - plain：旧版客户端明文 JWT，直接读登录态文件；
      - sym-v1：5.6.2+ AES-256-GCM 信封，借 Electron 运行时在子进程内就地解密。

    注意：本函数绝不返回、打印或记录 token 内容。"""
    token, uid, _meta = wb_credential.load_credentials()
    if not token or not uid:
        return None, None
    return token, uid


def api_post(base, path, token, uid):
    """调用一次接口，返回 (http_code, body_dict)。"""
    req = urllib.request.Request(
        base + path,
        data=b"{}",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": "Bearer " + token,
            "X-User-Id": uid,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read().decode() or "{}"
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"msg": raw}
    except urllib.error.URLError as e:
        # 网络层失败（DNS / 连接 / 超时）——交由上层决定是否换域名重试
        raise RuntimeError("network: %s" % e.reason)


def _call(base, path, token, uid):
    last = None
    for i in range(RETRIES + 1):
        try:
            code, body = api_post(base, path, token, uid)
            if code >= 500 and i < RETRIES:
                last = "HTTP %d" % code
                time.sleep(RETRY_DELAYS[i])
                continue
            return code, body
        except RuntimeError as e:
            last = str(e)
            if i < RETRIES:
                time.sleep(RETRY_DELAYS[i])
                continue
    raise RuntimeError(last or "request failed")


def check_status(token, uid, base=DEFAULT_BASE):
    return _call(base, "/checkin-activity-status", token, uid)


def do_checkin(token, uid, base=DEFAULT_BASE):
    return _call(base, "/daily-checkin", token, uid)


def try_api_fallback(api_base=DEFAULT_BASE):
    """执行接口兜底签到。返回：
      "success"  签到成功
      "already"  今日已签（接口确认）
      "skipped"  无法执行（无登录态 / 接口报错 / 网络失败）
    本函数绝不打印或记录 token。
    """
    token, uid = load_checkin_token()
    if not token:
        logger.warning("[api兜底] 未找到有效登录态，跳过接口签到")
        return "skipped"

    bases = [api_base] if api_base else [DEFAULT_BASE, ALT_BASE, ALT2_BASE]
    if api_base:
        for b in (DEFAULT_BASE, ALT_BASE, ALT2_BASE):
            if b.rstrip("/") != api_base.rstrip("/"):
                bases.append(b)

    status_code, status_body = None, None
    for b in bases:
        try:
            status_code, status_body = check_status(token, uid, b)
            break
        except RuntimeError as e:
            logger.warning("[api兜底] 状态查询失败(%s): %s", b, e)
            continue
    if status_body is None:
        logger.warning("[api兜底] 所有域名均无法查询签到状态，跳过")
        return "skipped"
    if status_code == 401:
        logger.warning("[api兜底] 登录态失效(401)，请重新登录 WorkBuddy 客户端")
        return "skipped"

    data = status_body.get("data") or {}
    if data.get("today_checked_in"):
        logger.info("[api兜底] 状态接口确认今日已签，无需重复")
        return "already"

    sign_code, sign_body = None, None
    for b in bases:
        try:
            sign_code, sign_body = do_checkin(token, uid, b)
            break
        except RuntimeError as e:
            logger.warning("[api兜底] 签到请求失败(%s): %s", b, e)
            continue
    if sign_body is None:
        logger.warning("[api兜底] 签到请求全部失败，跳过")
        return "skipped"
    if sign_code == 401:
        logger.warning("[api兜底] 登录态失效(401)，请重新登录 WorkBuddy 客户端")
        return "skipped"

    biz = sign_body.get("code")
    msg = sign_body.get("msg") or ""
    if biz == 0:
        d = sign_body.get("data") or {}
        logger.info("[api兜底] 签到成功 本次+%s 积分 | 连续%s天", d.get("credit", 0), d.get("streak_days", 0))
        return "success"
    if biz == 10001 or "已签" in msg:
        logger.info("[api兜底] 接口确认今日已签，无需重复")
        return "already"
    logger.warning("[api兜底] 签到返回异常 code=%s msg=%s", biz, msg)
    return "skipped"
