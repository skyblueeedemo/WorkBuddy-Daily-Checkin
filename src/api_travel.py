# -*- coding: utf-8 -*-
"""WorkBuddy 派 Buddy 旅行（派猫猫旅行）—— 接口模式（纯标准库，零依赖）。

当不想/不能走 GUI 时，直接读取本机登录态、调用官方「派猫猫旅行」接口完成
自动派遣与领奖。与签到 api_checkin.py 同套登录态、同套 Bearer 鉴权，
但**域名与路径不同、且是状态机 + 轮询**（旅行耗时 1~4 小时，不能一次跑完）。

接口族（社区实测 2026-09，本机 Bearer token 直连 urllib 已验证 HTTP 200）：
  域名：https://www.workbuddy.cn  （亦兼容 copilot.tencent.com / www.codebuddy.cn）
  路径前缀：/activity/growth/buddy/travel/  （注意：无 /v2 前缀）
  GET  /status   查状态（只读）
  POST /depart   派出旅行  body {"location_id": N}   仅 idle 且未达每日上限
  POST /claim    领取积分  body {}                   仅 arrived 时可领

状态机（服务端 data.state 为权威，脚本无状态、幂等）：
  idle  + !daily_limit_reached -> depart  （每天最多 1 次，见 status.daily_limit_reached）
  traveling                    -> 等待（跳过，下次巡检再查）
  arrived                      -> claim   （领 5~10 积分）
  idle  + daily_limit_reached  -> 今日已派满，收工

来源与署名 / 安全铁律：同 api_checkin.py。凭据由 wb_credential 提供（明文与
5.6.2+ AES-256-GCM 信封双格式通吃），token 仅本机读取、仅经 HTTPS 发往官方域名，
绝不打印/记录/外传 token、uid 或其子串。接口为非公开内部接口，归腾讯所有，可能变更/下线。
"""
import json
import logging
import time
import urllib.error
import urllib.request

from api_checkin import load_checkin_token

logger = logging.getLogger("wb_travel")

# 域名/路径：www.workbuddy.cn 为主，copilot.tencent.com / www.codebuddy.cn 为回退
DEFAULT_BASE = "https://www.workbuddy.cn/activity/growth/buddy/travel"
ALT_BASE = "https://copilot.tencent.com/activity/growth/buddy/travel"
ALT2_BASE = "https://www.codebuddy.cn/activity/growth/buddy/travel"

RETRIES = 2
RETRY_DELAYS = (3, 6)

# 派发时间窗（本机本地小时，含下界不含上界）：仅在此时段内才派出旅行，
# 避免 24h 轮询在凌晨误派。领奖不受此限，随时可领。
DISPATCH_WINDOW = (7, 23)


def _request(base, path, token, uid, method="GET", body=None):
    """调用一次接口，返回 (http_code, body_dict)。"""
    url = base + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": "Bearer " + token,
            "X-User-Id": uid,
            "User-Agent": "Mozilla/5.0",
        },
        method=method,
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


def _call(base, path, token, uid, method="GET", body=None):
    """带重试的接口调用（5xx / 网络失败重试，401/4xx 不重试，由上层判定）。"""
    last = None
    for i in range(RETRIES + 1):
        try:
            code, body_resp = _request(base, path, token, uid, method, body)
            if code >= 500 and i < RETRIES:
                last = "HTTP %d" % code
                time.sleep(RETRY_DELAYS[i])
                continue
            return code, body_resp
        except RuntimeError as e:
            last = str(e)
            if i < RETRIES:
                time.sleep(RETRY_DELAYS[i])
                continue
    raise RuntimeError(last or "request failed")


def _bases(api_base):
    """返回待尝试的域名列表（自定义优先，其后回退，去重）。"""
    if api_base:
        custom = [api_base]
        for b in (DEFAULT_BASE, ALT_BASE, ALT2_BASE):
            if b.rstrip("/") != api_base.rstrip("/"):
                custom.append(b)
        return custom
    return [DEFAULT_BASE, ALT_BASE, ALT2_BASE]


def get_status(token, uid, base=DEFAULT_BASE):
    return _call(base, "/status", token, uid, method="GET")


def depart(token, uid, base=DEFAULT_BASE, location_id=1):
    return _call(base, "/depart", token, uid, method="POST", body={"location_id": location_id})


def claim(token, uid, base=DEFAULT_BASE):
    return _call(base, "/claim", token, uid, method="POST", body={})


def try_travel_once(api_base=None):
    """执行一次派猫旅行巡检（状态机驱动，幂等）。返回 (result, info)。

      result:
        "dispatched"     已派出（今日第 1 次）
        "claimed"        已领取奖励
        "already"        已领取过 / 今日已无可领（视为成功）
        "waiting"        旅行中，尚未到达，跳过
        "done_today"     今日已派满（daily_limit_reached），收工
        "skipped"        无法执行（无登录态 / 接口报错 / 网络失败 / 401）
        "depart_failed"  派出返回非预期
        "claim_failed"   领取返回非预期
        "unknown"        未知状态
    """
    token, uid = load_checkin_token()
    if not token:
        logger.warning("[travel] 未找到有效登录态，跳过")
        return "skipped", {"reason": "no_auth"}

    bases = _bases(api_base)
    code, body = None, None
    for b in bases:
        try:
            code, body = get_status(token, uid, b)
            break
        except RuntimeError as e:
            logger.warning("[travel] 状态查询失败(%s): %s", b, e)
            continue
    if body is None:
        logger.warning("[travel] 所有域名均无法查询旅行状态，跳过")
        return "skipped", {"reason": "net"}
    if code == 401:
        logger.warning("[travel] 登录态失效(401)，请重新登录 WorkBuddy 客户端")
        return "skipped", {"reason": "auth_expired"}

    data = (body or {}).get("data") or {}
    state = data.get("state")
    limit = data.get("daily_limit_reached")
    loc = (data.get("location") or {}).get("name")
    info = {
        "state": state,
        "daily_limit_reached": limit,
        "location": loc,
        "arrive_at": data.get("arrive_at"),
        "reward_credit": data.get("reward_credit"),
    }

    # arrived -> claim（领奖不受每日派遣上限约束，只要到了就能领）
    if state == "arrived":
        c2, b2 = None, None
        for b in bases:
            try:
                c2, b2 = claim(token, uid, b)
                if b2 is not None:
                    break
            except RuntimeError as e:
                logger.warning("[travel] 领取失败(%s): %s", b, e)
                continue
        if b2 is None:
            return "claim_failed", {**info, "reason": "net"}
        biz = b2.get("code")
        msg = b2.get("msg") or ""
        if biz == 0:
            d = b2.get("data") or {}
            credit = d.get("credit", data.get("reward_credit"))
            logger.info("[travel] 领取成功 本次+%s 积分", credit)
            return "claimed", {**info, "credit": credit}
        if biz == 10001 or "已" in msg or "领" in msg:
            logger.info("[travel] 接口确认今日已领/已领取，跳过")
            return "already", {**info}
        logger.warning("[travel] 领取返回异常 code=%s msg=%s", biz, msg)
        return "claim_failed", {**info, "body": b2}

    # idle -> depart（受每日上限约束，每天最多 1 次；且只在派发时间窗内）
    if state == "idle":
        if limit:
            logger.info("[travel] 今日已派满(daily_limit_reached)，收工")
            return "done_today", info
        hour = time.localtime().tm_hour
        if not (DISPATCH_WINDOW[0] <= hour < DISPATCH_WINDOW[1]):
            logger.info("[travel] 当前 %02d:00 不在派发时间窗(%02d-%02d)，延后派出",
                        hour, DISPATCH_WINDOW[0], DISPATCH_WINDOW[1])
            return "waiting", {**info, "reason": "off_hours"}
        c2, b2 = None, None
        for b in bases:
            try:
                c2, b2 = depart(token, uid, b)
                if b2 is not None:
                    break
            except RuntimeError as e:
                logger.warning("[travel] 派出失败(%s): %s", b, e)
                continue
        if b2 is None:
            return "depart_failed", {**info, "reason": "net"}
        biz = b2.get("code")
        msg = b2.get("msg") or ""
        if biz == 0:
            logger.info("[travel] 派出成功 location=%s", loc)
            return "dispatched", info
        if biz == 10001 or "已" in msg or "上限" in msg:
            logger.info("[travel] 接口确认已派/已达上限，收工")
            return "done_today", info
        logger.warning("[travel] 派出返回异常 code=%s msg=%s", biz, msg)
        return "depart_failed", {**info, "body": b2}

    # traveling -> 等待下次巡检
    if state == "traveling":
        logger.info("[travel] 旅行中(%s)，尚未到达，跳过", loc)
        return "waiting", info

    logger.warning("[travel] 未知状态 state=%s", state)
    return "unknown", info


def probe_travel_status(api_base=None):
    """只读查询旅行状态，返回 (result, summary_str, info)。绝不发起写操作。"""
    token, uid = load_checkin_token()
    if not token:
        return "no_auth", "NO_AUTH 未找到有效登录态", {}
    bases = _bases(api_base)
    code, body = None, None
    for b in bases:
        try:
            code, body = get_status(token, uid, b)
            break
        except RuntimeError as e:
            continue
    if body is None or code != 200:
        return "error", "STATUS_ERROR http=%s" % code, {}
    data = (body or {}).get("data") or {}
    state = data.get("state")
    limit = data.get("daily_limit_reached")
    loc = (data.get("location") or {}).get("name")
    arrive = data.get("arrive_at")
    reward = data.get("reward_credit")
    summary = "TRAVEL state=%s loc=%s daily_limit=%s reward=%s arrive_at=%s" % (
        state, loc, limit, reward, arrive,
    )
    return "ok", summary, data
