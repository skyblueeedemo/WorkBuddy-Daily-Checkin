# -*- coding: utf-8 -*-
"""WorkBuddy 每日签到 —— 状态查询 / 接口签到（纯标准库，零依赖）。

用法
----
    python checkin.py            # 只读查询（默认，安全，绝不签到）
    python checkin.py --do       # 执行签到（幂等：今日已签自动跳过）

退出码
------
    0  今日已领（查询模式）或签到成功（--do 模式）
    1  今日未领（查询模式，未执行签到）
    2  无有效登录态
    3  接口/网络异常
    4  签到失败

实现复用安装包/仓库里的 src/api_checkin.py（单一来源，避免两份实现漂移）。
按以下顺序查找该模块，找到第一个含 api_checkin.py 的目录即用：
    1. 环境变量 WB_CHECKIN_SRC
    2. 环境变量 WB_CHECKIN_HOME + \\src
    3. %USERPROFILE%\\WorkBuddy-Daily-Checkin\\src   （setup.py 的默认安装位置）
    4. D:\\Project\\Personal-Code\\WorkBuddy-Daily-Checkin\\src（开发仓库）

安全：本脚本绝不打印 token / uid，只向官方域名发 HTTPS 请求。
"""
import os
import sys

# 候选的签到模块目录（按优先级）：环境变量 → 安装目录 → 开发仓库
DEFAULT_SRC = r"D:\Project\Personal-Code\WorkBuddy-Daily-Checkin\src"


def _candidate_srcs():
    cands = []
    env = os.environ.get("WB_CHECKIN_SRC")
    if env:
        cands.append(env)
    home = os.environ.get("WB_CHECKIN_HOME")
    if home:
        cands.append(os.path.join(home, "src"))
    profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    cands.append(os.path.join(profile, "WorkBuddy-Daily-Checkin", "src"))
    cands.append(DEFAULT_SRC)
    return cands


def _load_module():
    tried = _candidate_srcs()
    for src in tried:
        if os.path.isfile(os.path.join(src, "api_checkin.py")):
            sys.path.insert(0, src)
            import api_checkin

            return api_checkin
    sys.stderr.write(
        "找不到签到模块 api_checkin.py，已尝试：\n  %s\n"
        "请设置环境变量 WB_CHECKIN_SRC（或 WB_CHECKIN_HOME）指向包含 src/api_checkin.py 的目录。\n"
        % "\n  ".join(tried)
    )
    raise SystemExit(2)


def main(argv):
    do = "--do" in argv
    api = _load_module()

    token, uid = api.load_checkin_token()
    if not token:
        print("NO_AUTH 未找到有效登录态（WorkBuddy 客户端未登录或 token 已过期）")
        return 2

    code, body = api.check_status(token, uid)
    if code != 200:
        print("STATUS_ERROR http=%s body=%s" % (code, (body or {}).get("msg", "")))
        return 3

    data = (body or {}).get("data") or {}
    streak = data.get("streak_days")
    total = data.get("total_credits")
    dates = data.get("checkin_dates") or []
    last = dates[0] if dates else "-"

    if data.get("today_checked_in"):
        print("ALREADY streak=%s total=%s last=%s" % (streak, total, last))
        return 0

    if not do:
        print("NOT_CHECKED_IN streak=%s total=%s last=%s" % (streak, total, last))
        return 1

    code, body = api.do_checkin(token, uid)
    if code != 200:
        print("CHECKIN_ERROR http=%s body=%s" % (code, (body or {}).get("msg", "")))
        return 4

    biz = (body or {}).get("code")
    msg = (body or {}).get("msg") or ""
    if biz == 0:
        d = (body or {}).get("data") or {}
        print(
            "CHECKIN_OK +%s 积分 streak=%s total=%s"
            % (d.get("credit", 0), d.get("streak_days", streak), d.get("total_credits", total))
        )
        return 0
    if biz == 10001 or "已签" in msg:
        print("ALREADY streak=%s total=%s last=%s" % (streak, total, last))
        return 0
    print("CHECKIN_FAIL code=%s msg=%s" % (biz, msg))
    return 4


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
