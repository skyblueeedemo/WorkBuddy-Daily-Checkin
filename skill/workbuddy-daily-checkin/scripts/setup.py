# -*- coding: utf-8 -*-
"""WorkBuddy 签到环境一键安装（纯标准库，零依赖）。

从 GitHub Releases 下载官方安装包并解压到指定目录，供 AI 引导用户完成新机器部署。

用法
----
    python setup.py --dir "C:\\Users\\me\\WorkBuddy-Checkin"   # 下载并解压
    python setup.py --dir . --tag v1.1.0                       # 指定版本
    python setup.py --dir . --dry-run                          # 只看会下载什么，不动手

退出码
------
    0 安装完成    1 参数/环境问题    2 下载失败    3 解压失败    4 校验失败

安全：只从 github.com 官方 release 下载；解压前逐个校验压缩包内文件名，
拒绝绝对路径与 `..` 越权条目；不执行包内任何文件。
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import zipfile

REPO = "SkyblueeeLabs/WorkBuddy-Daily-Checkin"
ASSET_NAME = "WorkBuddy.zip"
API_LATEST = "https://api.github.com/repos/%s/releases/latest" % REPO
API_BY_TAG = "https://api.github.com/repos/%s/releases/tags/%s"

REQUIRED = ["WorkBuddy签到.exe", "WorkBuddy校准.exe"]


def _http_json(url):
    req = urllib.request.Request(
        url, headers={"Accept": "application/vnd.github+json", "User-Agent": "wb-checkin-setup"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def resolve_asset(tag):
    """返回 (release_tag, asset_name, api_url, size)。失败抛 RuntimeError。

    下载源用 GitHub API 的 asset 端点（Accept: application/octet-stream），
    而不是 browser_download_url —— 实测后者在国内网络常被中断，
    而 api.github.com 可达且支持 Range 断点续传。
    """
    try:
        rel = _http_json(API_BY_TAG % (REPO, tag) if tag else API_LATEST)
    except urllib.error.HTTPError as e:
        raise RuntimeError("查询 Releases 失败 HTTP %s（仓库不存在或无权限）" % e.code)
    except urllib.error.URLError as e:
        raise RuntimeError("查询 Releases 失败：网络不可用（%s）" % e.reason)

    for a in rel.get("assets", []):
        if a.get("name") == ASSET_NAME:
            return rel.get("tag_name"), a.get("name"), a.get("url"), a.get("size", 0)
    raise RuntimeError("release %s 中没有找到资产 %s" % (rel.get("tag_name"), ASSET_NAME))


def download(api_url, dest, size_hint=0, retries=5):
    """带断点续传与重试的下载。失败抛 RuntimeError。"""
    tmp = dest + ".part"
    last = None
    for attempt in range(1, retries + 1):
        done = os.path.getsize(tmp) if os.path.exists(tmp) else 0
        headers = {"Accept": "application/octet-stream", "User-Agent": "wb-checkin-setup"}
        if done:
            headers["Range"] = "bytes=%d-" % done
        try:
            req = urllib.request.Request(api_url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as resp:
                if resp.status == 200 and done:
                    # 服务端忽略 Range，无法续传，从头再来
                    done = 0
                    open(tmp, "wb").close()
                with open(tmp, "ab" if done else "wb") as f:
                    next_report = done + 20 * 1024 * 1024
                    while True:
                        chunk = resp.read(1024 * 256)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        if done >= next_report:
                            next_report = done + 20 * 1024 * 1024
                            print("  已下载 %.1f MB / %.1f MB" % (done / 1e6, (size_hint or done) / 1e6))
            if size_hint and done < size_hint:
                last = "只下载了 %d/%d 字节" % (done, size_hint)
                print("  第 %d 次尝试未完成（%s），3 秒后续传…" % (attempt, last))
                import time

                time.sleep(3)
                continue
            os.replace(tmp, dest)
            return
        except Exception as e:  # noqa: BLE001 —— 网络错误种类太多，统一重试
            last = e
            print("  第 %d 次尝试失败（%s），3 秒后重试…" % (attempt, e))
            import time

            time.sleep(3)
            continue
    raise RuntimeError("下载失败（已重试 %d 次）：%s" % (retries, last))


def safe_extract(zip_path, dest):
    """解压并防御 zip slip。返回解压出的顶层文件名列表。"""
    names = []
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or name.startswith("../") or "/../" in name or ":" in name.split("/")[0]:
                raise RuntimeError("压缩包含可疑路径，已中止：%s" % info.filename)
        z.extractall(dest)
        names = z.namelist()
    return names


def main(argv=None):
    ap = argparse.ArgumentParser(description="WorkBuddy 签到环境一键安装")
    ap.add_argument("--dir", required=True, help="安装目录（不存在会自动创建）")
    ap.add_argument("--tag", default="", help="指定 release tag，默认用 latest")
    ap.add_argument("--dry-run", action="store_true", help="只显示将要下载的内容，不实际下载")
    ap.add_argument("--force", action="store_true", help="目标已有 exe 时仍重新下载覆盖")
    args = ap.parse_args(argv)

    dest = os.path.abspath(os.path.expanduser(args.dir))
    print("安装目录：%s" % dest)

    if not args.force and all(os.path.isfile(os.path.join(dest, n)) for n in REQUIRED):
        print("ALREADY_INSTALLED 目标目录已存在完整安装包（需重装请加 --force）")
        print("NEXT: 直接运行 %s 完成校准" % os.path.join(dest, "WorkBuddy校准.exe"))
        return 0

    try:
        tag, name, url, size = resolve_asset(args.tag)
    except RuntimeError as e:
        print("ERROR %s" % e)
        return 2
    print("版本：%s | 资产：%s | 大小：%.1f MB" % (tag, name, size / 1e6))

    page = "https://github.com/%s/releases/tag/%s" % (REPO, tag)
    if args.dry_run:
        print("DRY_RUN 将用 GitHub API asset 端点下载（支持断点续传）：%s" % url)
        print("DRY_RUN 人工下载页：%s" % page)
        print("（--dry-run 模式未下载任何文件）")
        return 0

    os.makedirs(dest, exist_ok=True)
    zip_path = os.path.join(dest, ASSET_NAME)
    print("开始下载…")
    try:
        download(url, zip_path, size)
    except RuntimeError as e:
        print("ERROR %s" % e)
        print("HINT: 网络不通可手动下载后解压到 %s：%s" % (dest, page))
        return 2

    try:
        safe_extract(zip_path, dest)
    except (RuntimeError, zipfile.BadZipFile) as e:
        print("ERROR 解压失败：%s" % e)
        return 3
    finally:
        if os.path.exists(zip_path):
            os.remove(zip_path)

    missing = [n for n in REQUIRED if not os.path.isfile(os.path.join(dest, n))]
    if missing:
        print("ERROR 解压后缺少文件：%s" % ", ".join(missing))
        return 4

    print("INSTALL_OK 已安装到 %s" % dest)
    print("--- 下一步 ---")
    print("1) 打开 WorkBuddy 客户端，运行 %s 完成一次校准" % os.path.join(dest, "WorkBuddy校准.exe"))
    print("2) 之后每天运行 %s 自动领取" % os.path.join(dest, "WorkBuddy签到.exe"))
    print("3) 想每天自动跑：让 AI 创建 WorkBuddy 自动化任务，提示词为「执行 %s」"
          % os.path.join(dest, "WorkBuddy签到.exe"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
