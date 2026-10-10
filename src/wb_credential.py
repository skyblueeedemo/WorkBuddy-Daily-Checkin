# -*- coding: utf-8 -*-
"""WorkBuddy 登录态凭据读取（明文 + AES-256-GCM 信封双格式通吃）。

背景
----
WorkBuddy 5.6.2 起，登录态文件中的 `auth.accessToken` / `auth.refreshToken` /
`account.nickname` / `account.phoneNumber` 四项由明文改为 **AES-256-GCM 加密信封**：

    {"$wbEncrypted": 1, "envelope": "<base64>"}

envelope 解一层为 `{suite, keyId, nonce, authTag, ciphertext}`。派生密钥**不落盘**
（不在登录态文件、不在 keyblob 原始密钥、不写系统钥匙串），只在客户端主进程内存中。
因此「读文件拿 token」的老办法（5.6.2 之前）必然失效。

本模块的取钥思路
----------------
不去"偷"密钥，而是**借持有密钥的进程干活**：把 WorkBuddy 自带的 Electron 运行时
当作普通 Node 解释器（`ELECTRON_RUN_AS_NODE=1`）拉起一个子进程，在子进程内调用
客户端自己注册的原生模块读出密钥派生值并就地解密，明文仅通过 stdout 管道交回父进程。

    protectorKey   = SHA256(atRestSecretKey)
    protectorKeyId = SHA256(protectorKey).hex[:16]     # 必须等于 envelope.keyId

AES-256-GCM 的 AAD 由客户端自定义（`app.asar` 内 sym-v1 scheme），本模块按其规则
重建：`WB-AAD\0 | 0x01 | len-prefixed(framingTag) | len-prefixed("sym-v1") |
uint32be(suite) | len-prefixed(keyId) | framingId | sequence(0) | final(0)`。
登录态文件中的字段级加密使用 `framing=field`（framingTag=`WBEV1`，framingId=2）。

安全铁律
--------
  - 密钥、明文 token **不落盘、不打印、不写日志**，仅存在于子进程内存与父进程内存；
  - 子进程用完即退，密钥随进程消失；
  - 解密前强制校验 keyId，对不上直接失败，绝不"拿错钥匙硬解"；
  - 本模块**不做任何网络请求**，只负责产出凭据。

接口
----
    format_of(field)   -> "plain" | "sym-v1" | "unknown"
    load_credentials()  -> (access_token, uid, meta)  ；失败返回 (None, None, meta)
    doctor()            -> dict  自检信息（不含任何凭据内容）

来源与免责
----------
机制说明参考社区文章《WorkBuddy 升级了之后，自动签到断了？》（AI经纬线，2026-09-28）
及其中提到的开源项目 88lin/workbuddy-auto-signin（MIT）；AAD 构造规则与密钥派生
规则由本项目从客户端 `app.asar` 实测还原并交叉验证（keyId 与 keyblob slot 一致）。
所调用接口为非公开的客户端内部接口，归腾讯公司所有，可能随时变更或下线。
本项目与腾讯公司无任何隶属、授权或合作关系。
"""
import json
import logging
import os
import subprocess
import sys
import time

logger = logging.getLogger("wb_cred")

AUTH_FILENAMES = ("workbuddy-desktop.info", "Tencent-Cloud.coding-copilot.info")

# Electron 运行时（Windows）：默认安装目录 → 注册表 → 逐个常见路径
_WB_DIR_CANDIDATES = (
    r"D:\Programs\WorkBuddy",
    r"C:\Program Files\WorkBuddy",
    r"C:\Program Files (x86)\WorkBuddy",
)

# 找不到时按产品名扫（仅限常见安装根目录，不做全盘递归）
_SCAN_ROOTS = (
    r"C:\Program Files",
    r"C:\Program Files (x86)",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs"),
    r"D:\Programs",
)

_SUBPROCESS_TIMEOUT = 60

# ---------------------------------------------------------------------------
# Node 侧解密脚本：整段以字符串常量内联，不落盘（避免明文脚本被复制传播）
# 输出约定：仅一行 `###WB###{json}`，其余 stderr 为 Electron 噪声可忽略
# ---------------------------------------------------------------------------
_DECRYPT_JS = r"""
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const MARK = '###WB###';
function emit(o) { process.stdout.write(MARK + JSON.stringify(o) + '\n'); }
function fail(code, msg) { emit({ ok: false, code: code, error: String(msg) }); process.exit(0); }

// --- AAD 重建（sym-v1） ---
function u32(n) { const t = Buffer.allocUnsafe(4); t.writeUInt32BE(n); return t; }
function sp(s) { const t = Buffer.from(s, 'utf8'); return Buffer.concat([u32(t.length), t]); }
function buildAad(keyId, suite, framing) {
  const TAG = { file: 'WBEF1', field: 'WBEV1', record: 'WBER1', stream: 'WBES1' };
  const ID = { file: 1, field: 2, record: 3, stream: 4 };
  return Buffer.concat([
    Buffer.from('WB-AAD\0', 'ascii'),
    Buffer.from([1]),
    sp(TAG[framing]),
    sp('sym-v1'),
    u32(suite),
    sp(keyId),
    Buffer.from([ID[framing]]),
    Buffer.from([0]),   // sequence: absent
    Buffer.from([0]),   // final: absent
  ]);
}

// --- 定位 WorkBuddy.exe ---
function isExe(p) {
  try { return fs.statSync(p).isFile() && fs.statSync(p).size > 1024 * 1024; } catch (e) { return false; }
}
function findExe() {
  const roots = JSON.parse(process.env.WB_EXE_ROOTS || '[]');
  for (const r of roots) {
    const p = path.join(r, 'WorkBuddy.exe');
    if (isExe(p)) return p;
  }
  return '';
}

const exe = findExe();
if (!exe) fail('RUNTIME_NOT_FOUND', 'WorkBuddy.exe not found in known roots');

// --- 读登录态 ---
const authDir = path.join(
  process.env.LOCALAPPDATA || '', 'CodeBuddyExtension', 'Data', 'Public', 'auth');
const names = JSON.parse(process.env.WB_AUTH_FILES || '[]');
let info = null, usedFile = '';
for (const n of names) {
  const p = path.join(authDir, n);
  if (!fs.existsSync(p)) continue;
  try { info = JSON.parse(fs.readFileSync(p, 'utf8')); usedFile = n; break; } catch (e) { /* next */ }
}
if (!info) fail('NO_AUTH_FILE', 'no readable login state file');

const field = info.auth && info.auth.accessToken;
const meta = {
  runtime: exe,
  electron: process.versions.electron || '',
  node: process.versions.node,
  auth_file: usedFile,
  account: (info.account && info.account.uid) || '',
  expiresAt: (info.auth && info.auth.expiresAt) || 0,
  refreshExpiresAt: (info.auth && info.auth.refreshExpiresAt) || 0,
  domain: (info.auth && info.auth.domain) || '',
};

if (typeof field === 'string' && field.length > 0) {
  // 旧版客户端：明文，直接用（不启动任何解密路径）
  emit({ ok: true, credential_format: 'plain', token: field, uid: meta.account, meta: meta });
} else if (field && field.envelope) {
  // 5.6.2+：AES-256-GCM 信封，借运行时解密
  let env;
  try { env = JSON.parse(Buffer.from(field.envelope, 'base64').toString('utf8')); }
  catch (e) { fail('ENVELOPE_PARSE', e); }
  if (env.suite !== 1) fail('SUITE_UNSUPPORTED', 'suite ' + env.suite);
  if (!/^[0-9a-f]{16}$/.test(env.keyId || '')) fail('KEYID_FORMAT', 'bad keyId');

  let storage, payload;
  try {
    storage = process._linkedBinding('electron_browser_workbuddy_storage');
    payload = JSON.parse(storage.loggerGet());
  } catch (e) { fail('KEY_UNAVAILABLE', e); }
  if (!payload || typeof payload.atRestSecretKey !== 'string' || !payload.atRestSecretKey.length) {
    fail('KEY_UNAVAILABLE', 'atRestSecretKey missing in child process');
  }

  const key = crypto.createHash('sha256').update(payload.atRestSecretKey, 'utf8').digest();
  payload.atRestSecretKey = null;                       // 尽早抹掉原始密钥字符串引用
  const derivedId = crypto.createHash('sha256').update(key).digest('hex').slice(0, 16);

  if (derivedId !== env.keyId) { key.fill(0); fail('KEY_MISMATCH', 'derived keyId != envelope keyId'); }

  let plain;
  try {
    const d = crypto.createDecipheriv('aes-256-gcm', key, Buffer.from(env.nonce, 'base64'), { authTagLength: 16 });
    d.setAAD(buildAad(env.keyId, env.suite, 'field'));
    d.setAuthTag(Buffer.from(env.authTag, 'base64'));
    plain = Buffer.concat([
      d.update(Buffer.from(env.ciphertext, 'base64')),
      d.final(),
    ]).toString('utf8');
  } catch (e) {
    key.fill(0);
    fail('DECRYPT_FAILED', e);
  }
  key.fill(0);                                            // 用完即清零
  if (!plain || plain.split('.').length !== 3) fail('TOKEN_MALFORMED', 'decrypted value is not a JWT');

  meta.derived_key_id = derivedId;
  emit({ ok: true, credential_format: 'sym-v1', token: plain, uid: meta.account, meta: meta });
} else {
  fail('CREDENTIAL_MISSING', 'accessToken neither string nor envelope');
}
"""


def _registry_install_dirs():
    """从注册表 Uninstall 条目里找 WorkBuddy 安装目录（含自定义路径 / 含空格路径）。"""
    dirs = []
    try:
        import winreg
    except ImportError:
        return dirs
    for hive, sub in (
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ):
        try:
            with winreg.OpenKey(hive, sub) as key:
                i = 0
                while True:
                    try:
                        name = winreg.EnumKey(key, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        with winreg.OpenKey(key, name) as k:
                            disp = winreg.QueryValueEx(k, "DisplayName")[0]
                            if "workbuddy" not in str(disp).lower():
                                continue
                            loc = str(winreg.QueryValueEx(k, "InstallLocation")[0]).strip('"')
                    except OSError:
                        continue
                    if loc:
                        dirs.append(loc)
        except OSError:
            continue
    return dirs


def find_workbuddy_exe():
    """定位 WorkBuddy.exe。返回路径或 None。

    顺序：默认安装目录 → 注册表 Uninstall → 常见安装根目录下一层扫描。
    """
    roots = list(_WB_DIR_CANDIDATES)
    for loc in _registry_install_dirs():
        if loc not in roots:
            roots.append(loc)
    for root in _SCAN_ROOTS:
        try:
            if not os.path.isdir(root):
                continue
            for name in sorted(os.listdir(root)):
                cand = os.path.join(root, name)
                if os.path.isdir(cand) and "workbuddy" in name.lower() and cand not in roots:
                    roots.append(cand)
        except OSError:
            continue

    for root in roots:
        exe = os.path.join(root, "WorkBuddy.exe")
        try:
            if os.path.isfile(exe) and os.path.getsize(exe) > 1024 * 1024:
                return exe
        except OSError:
            continue
    return None


def _auth_file_paths():
    base = os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~/AppData/Local")),
        "CodeBuddyExtension", "Data", "Public", "auth",
    )
    return [(n, os.path.join(base, n)) for n in AUTH_FILENAMES]


def _expiry_ok(expires_at_ms, skew_ms=300000):
    """登录态 expiresAt（毫秒时间戳）是否仍在有效期内。0/缺失视为未知→交给接口判定。"""
    try:
        exp = int(expires_at_ms)
    except (TypeError, ValueError):
        return True
    if exp <= 0:
        return True
    return exp - skew_ms > _now_ms()


def _now_ms():
    return int(time.time() * 1000)


def _jwt_exp_ok(token, skew=300):
    """明文 JWT 的 exp 校验（仅旧版格式走这条）。"""
    import base64
    import time as _t
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return False
    return (data.get("exp") or 0) > _t.time() + skew


def _run_child(exe, timeout=_SUBPROCESS_TIMEOUT):
    """以 ELECTRON_RUN_AS_NODE 拉起子进程执行解密脚本，返回解析后的 dict。"""
    env = dict(os.environ)
    env["ELECTRON_RUN_AS_NODE"] = "1"
    # Windows 上 GUI 子系统程序不弹控制台（缺省行为），这里只确保环境变量传给子进程
    env["WB_EXE_ROOTS"] = json.dumps([os.path.dirname(exe)])
    env["WB_AUTH_FILES"] = json.dumps(list(AUTH_FILENAMES))

    # 脚本经 stdin 传入父进程 stdin，避免在磁盘上留任何文件
    try:
        proc = subprocess.run(
            [exe, "-"],  # "-"：Node 从 stdin 读脚本
            input=_DECRYPT_JS.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        logger.error("[凭据] 解密子进程超时(%ss)", timeout)
        return None
    except OSError as e:
        logger.error("[凭据] 无法启动解密子进程: %s", e)
        return None

    out = (proc.stdout or b"").decode("utf-8", errors="replace")
    for line in out.splitlines():
        if line.startswith("###WB###"):
            try:
                return json.loads(line[len("###WB###"):])
            except ValueError:
                logger.error("[凭据] 子进程输出解析失败")
                return None
    logger.error("[凭据] 子进程未返回结果（exit=%s）", proc.returncode)
    return None


_ERR_TEXT = {
    "RUNTIME_NOT_FOUND": "未找到 WorkBuddy.exe（Electron 运行时）",
    "NO_AUTH_FILE": "未找到可读的登录态文件",
    "ENVELOPE_PARSE": "信封解析失败",
    "SUITE_UNSUPPORTED": "不支持的加密套件版本",
    "KEYID_FORMAT": "keyId 格式非法",
    "KEY_UNAVAILABLE": "客户端运行时未持有密钥（主进程未启动或模块接口变更）",
    "KEY_MISMATCH": "派生密钥与信封 keyId 不匹配，拒绝解密",
    "DECRYPT_FAILED": "AES-GCM 认证失败（客户端算法已变更）",
    "TOKEN_MALFORMED": "解密结果不是合法 JWT",
    "CREDENTIAL_MISSING": "登录态中既无明文也无信封",
}


def format_of(field):
    """判断单个字段的凭据格式：'plain' / 'sym-v1' / 'unknown'。"""
    if isinstance(field, str) and field:
        return "plain"
    if isinstance(field, dict) and field.get("envelope"):
        return "sym-v1"
    return "unknown"


def _fmt_ts(ms):
    import datetime
    try:
        return datetime.datetime.fromtimestamp(int(ms) / 1000).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(ms)


# 同进程短缓存：签到 + 旅行巡检常连着跑，避免反复拉起 Electron 子进程。
# TTL 很短（默认 60s），既够一次任务复用，也不会让过期 token 长期驻留。
_CACHE = {"token": None, "uid": None, "meta": None, "ts": 0.0}
_CACHE_TTL = 60.0


def load_credentials(use_cache=True):
    """读取登录态并返回 (access_token, uid, meta)。

    - 明文格式：直接读文件，不启动任何子进程；
    - sym-v1 格式：借 WorkBuddy Electron 运行时在子进程内就地解密，明文只经 stdout 管道回传。

    失败返回 (None, None, meta)；meta 至少包含 ``reason`` 便于排障。
    本函数及其调用链**绝不打印/记录 token**。
    """
    if use_cache and _CACHE["token"] and (time.time() - _CACHE["ts"]) < _CACHE_TTL:
        return _CACHE["token"], _CACHE["uid"], _CACHE["meta"]

    token, uid, meta = _load_credentials_uncached()
    if token and uid:
        _CACHE.update({"token": token, "uid": uid, "meta": meta, "ts": time.time()})
    return token, uid, meta


def _load_credentials_uncached():
    meta = {"reason": "unknown", "credential_format": "unknown"}

    exe = find_workbuddy_exe()
    if not exe:
        meta["reason"] = "RUNTIME_NOT_FOUND"
        logger.warning("[凭据] %s", _ERR_TEXT["RUNTIME_NOT_FOUND"])
        return None, None, meta
    meta["runtime"] = exe

    # 先本地判格式：明文就本地取，不必付子进程启动代价
    local_field, local_uid, local_expires = None, None, None
    for name, path in _auth_file_paths():
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        auth = data.get("auth") or {}
        field = auth.get("accessToken")
        fmt = format_of(field)
        if fmt == "unknown":
            continue
        local_field, local_uid = field, (data.get("account") or {}).get("uid")
        local_expires = auth.get("expiresAt")
        meta["auth_file"] = name
        meta["credential_format"] = fmt
        meta["expiresAt"] = local_expires or 0
        meta["refreshExpiresAt"] = auth.get("refreshExpiresAt") or 0
        meta["domain"] = auth.get("domain") or ""
        break

    if local_field is None:
        meta["reason"] = "NO_AUTH_FILE"
        logger.warning("[凭据] %s", _ERR_TEXT["NO_AUTH_FILE"])
        return None, None, meta

    if meta["credential_format"] == "plain":
        if not _jwt_exp_ok(local_field):
            meta["reason"] = "TOKEN_EXPIRED"
            logger.warning("[凭据] 明文 token 已过期")
            return None, None, meta
        meta["reason"] = "ok"
        return local_field, local_uid or "", meta

    # sym-v1：交给子进程解密
    res = _run_child(exe)
    if not res or not res.get("ok"):
        code = (res or {}).get("code") or "CHILD_FAILED"
        meta["reason"] = code
        logger.warning("[凭据] 解密失败 %s：%s", code, _ERR_TEXT.get(code, code))
        return None, None, meta

    token = res.get("token")
    uid = res.get("uid") or local_uid
    child_meta = res.get("meta") or {}
    meta.update({
        "electron": child_meta.get("electron"),
        "credential_format": res.get("credential_format"),
        "uid_present": bool(uid),
        "expiresAt": child_meta.get("expiresAt") or local_expires or 0,
    })
    if not token or not uid:
        meta["reason"] = "TOKEN_OR_UID_MISSING"
        logger.warning("[凭据] 解密成功但缺少 token/uid")
        return None, None, meta
    if not _expiry_ok(meta["expiresAt"]):
        meta["reason"] = "TOKEN_EXPIRED"
        logger.warning("[凭据] 登录态已于 %s 过期，请重新登录 WorkBuddy 客户端",
                       _fmt_ts(meta["expiresAt"]))
        return None, None, meta

    meta["reason"] = "ok"
    logger.info("[凭据] 就地解密成功 format=%s runtime=%s",
                meta["credential_format"], exe)
    return token, uid, meta


def _fmt_ts(ms):
    import datetime
    try:
        return datetime.datetime.fromtimestamp(int(ms) / 1000).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(ms)


def doctor():
    """自检：返回不含任何凭据内容的诊断字典。"""
    info = {
        "auth_files": [],
        "runtime": find_workbuddy_exe(),
        "credential_format": "unknown",
        "needs_attention": False,
        "reason": "unknown",
    }
    for name, path in _auth_file_paths():
        info["auth_files"].append({
            "name": name,
            "exists": os.path.isfile(path),
            "size": os.path.getsize(path) if os.path.isfile(path) else 0,
        })
    if not info["runtime"]:
        info["reason"] = "RUNTIME_NOT_FOUND"
        info["needs_attention"] = True
        return info

    token, uid, meta = load_credentials()
    info["credential_format"] = meta.get("credential_format")
    info["reason"] = meta.get("reason")
    info["expiresAt"] = meta.get("expiresAt")
    info["expiresAt_text"] = _fmt_ts(meta["expiresAt"]) if meta.get("expiresAt") else ""
    info["uid_present"] = bool(uid)
    info["token_ready"] = bool(token)
    info["needs_attention"] = meta.get("reason") not in ("ok",)
    return info


def _cli():
    import argparse
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser(description="WorkBuddy 凭据自检（不输出任何 token）")
    ap.add_argument("--doctor", action="store_true", help="仅做环境与凭据可用性自检")
    args = ap.parse_args()
    info = doctor()
    safe = {k: v for k, v in info.items() if k != "token"}
    print(json.dumps(safe, ensure_ascii=False, indent=2))
    return 0 if not info["needs_attention"] else 2


if __name__ == "__main__":
    sys.exit(_cli())
