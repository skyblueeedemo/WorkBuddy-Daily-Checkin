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

注意：所调用接口为非公开的客户端内部接口，归腾讯公司所有，可能随时变更或下线。
本项目与腾讯公司无任何隶属、授权或合作关系。详见 README「第三方来源与免责声明」。

安全铁律（务必遵守）：
  - token 仅在本机读取、仅通过 HTTPS 发往官方接口；
  - 绝不打印 / 记录 / 外传 token、uid 或其任意子串到日志、终端或文件。
"""
import base64
import json
import logging
import os
import time
import urllib.error
import urllib.request

logger = logging.getLogger("wb_api")

# 主域名（codeLong1024/workbuddy-checkin 实测路径）；备胎域名（社区反馈主域偶发 404 时用）
DEFAULT_BASE = "https://copilot.tencent.com/v2/billing/meter"
ALT_BASE = "https://www.codebuddy.cn/v2/billing/meter"

AUTH_FILENAMES = ("workbuddy-desktop.info", "Tencent-Cloud.coding-copilot.info")
RETRIES = 2
RETRY_DELAYS = (3, 6)


def _auth_file_paths():
    base = os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~/AppData/Local")),
        "CodeBuddyExtension", "Data", "Public", "auth",
    )
    return [os.path.join(base, n) for n in AUTH_FILENAMES]


def _jwt_payload(token):
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return None


def _jwt_sub(token):
    p = _jwt_payload(token)
    return (p or {}).get("sub") or ""


def _jwt_exp_ok(token, skew=300):
    p = _jwt_payload(token)
    if not p:
        return False
    return (p.get("exp") or 0) > time.time() + skew


def load_checkin_token():
    """从本机登录态文件读取 (accessToken, uid)。失败 / 过期返回 (None, None)。
    注意：本函数绝不返回、打印或记录 token 内容。"""
    for path in _auth_file_paths():
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        auth = data.get("auth") or {}
        token = auth.get("accessToken") or ""
        if not token or not _jwt_exp_ok(token):
            continue
        uid = (data.get("account") or {}).get("uid") or _jwt_sub(token)
        if uid:
            return token, uid
    return None, None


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

    bases = [api_base, ALT_BASE] if api_base.rstrip("/") != ALT_BASE.rstrip("/") else [api_base]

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
