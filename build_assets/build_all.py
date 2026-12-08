# -*- coding: utf-8 -*-
r"""
银豹行业切换工具正式发布入口：测试 -> 临时候选构建 -> UPX -> 签名校验 -> 隐藏离线自检。
全部通过后才更新 release_version.json、PE资源、版本化EXE和兼容文件名。
用法：python build_assets\build_all.py
"""
import argparse
import hashlib
from datetime import datetime
from pathlib import Path
import tempfile
import json
import os
import re
import shutil
import subprocess
import sys
import time

import psutil

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
SIGN_DIR = os.path.join(HERE, "sign")
APP_NAME = "银豹后台软件版"
ICON = os.path.join(HERE, "app.ico")
VERSION_FILE = os.path.join(HERE, "version_info.txt")
UPX_DIR = r"D:\TOOLS"
SIGNTOOL = r"C:\Program Files (x86)\Windows Kits\10\bin\10.0.26100.0\x64\signtool.exe"
TS_SERVERS = [
    "http://timestamp.acs.microsoft.com",
    "http://timestamp.digicert.com",
    "http://timestamp.sectigo.com",
]
CERT_SUBJECT = "CN=Codebuddysoft Self-Signed Code Signing, O=Codebuddysoft, L=Shanghai, C=CN"


def run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess:
    """隐藏子进程并降低优先级、限制构建进程亲和性，不操作当前桌面。"""
    print("+ " + " ".join(cmd))
    timeout = kw.pop("timeout", 300)
    flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", errors="replace",
                          creationflags=flags, **kw) as process:
        try:
            worker = psutil.Process(process.pid)
            allowed = worker.cpu_affinity()
            worker.cpu_affinity(allowed[-min(2, len(allowed)):])
        except psutil.Error:
            # 优先级已生效；亲和性由系统权限决定，失败时不宣称 CPU 硬限额。
            print("[resource] CPU affinity unavailable; using below-normal priority")
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                children = psutil.Process(process.pid).children(recursive=True)
            except psutil.Error:
                children = []
            for child in reversed(children):
                try:
                    child.kill()
                except psutil.Error:
                    pass
            process.kill()
            process.communicate()
            raise
        return subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)


def find_signtool():
    if os.path.isfile(SIGNTOOL):
        return SIGNTOOL
    for root in (r"C:\Program Files (x86)\Windows Kits\10\bin", r"C:\Program Files\Windows Kits\10\bin"):
        if os.path.isdir(root):
            for dirpath, _dirs, files in os.walk(root):
                if "signtool.exe" in files and dirpath.endswith("x64"):
                    return os.path.join(dirpath, "signtool.exe")
    return None


def ensure_icon():
    if os.path.isfile(ICON):
        print("[icon] 复用 " + ICON)
        return
    script = os.path.join(HERE, "make_icon.py")
    r = run([sys.executable, script])
    print(r.stdout.strip() or r.stderr.strip())


def build(version_file: str, name: str, staging: str) -> str:
    """在全新的临时目录构建，失败时绝不把旧 EXE 当成新产物。"""
    out = os.path.join(staging, "dist")
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
            "--onefile", "--noconsole", "--name", name,
            "--icon", ICON, "--version-file", version_file,
            "--distpath", out,
            "--workpath", os.path.join(staging, "work"),
            "--specpath", staging]
    if os.path.isfile(os.path.join(UPX_DIR, "upx.exe")):
        args += ["--upx-dir", UPX_DIR]
    else:
        raise RuntimeError("配置的 UPX 不存在，停止发布")
    args.append(os.path.join(PROJECT, "main.py"))
    result = run(args, cwd=PROJECT)
    exe = os.path.join(out, name + ".exe")
    if result.returncode != 0 or not os.path.isfile(exe):
        raise RuntimeError("构建失败，保留上一个成功版本：\n" + (result.stderr or "")[-5000:])
    print("[build] OK %.2f MB" % (os.path.getsize(exe) / 1048576))
    return exe


def ensure_cert():
    """返回 (thumbprint, cer_path)。复用 sign 目录下已有 PFX 对应的证书。"""
    os.makedirs(SIGN_DIR, exist_ok=True)
    cer = os.path.join(SIGN_DIR, "codebuddycodesign.cer")
    pfx = os.path.join(SIGN_DIR, "codebuddycodesign.pfx")
    if os.path.isfile(cer) and os.path.isfile(pfx):
        h = run(["powershell", "-NoProfile", "-Command",
                            "(New-Object System.Security.Cryptography.X509Certificates.X509Certificate2('%s')).Thumbprint" % cer],
                           ).stdout.strip()
        if re.fullmatch(r"[0-9A-Fa-f]{40}", h):
            print("[cert] 复用已有证书 " + h)
            return h, cer
    ps = """
$c = New-SelfSignedCertificate -Type CodeSigningCert -Subject '%s' `
  -FriendlyName 'Codebuddysoft Free Code Signing (Self-Signed)' `
  -KeyUsage DigitalSignature -KeyAlgorithm RSA -KeyLength 3072 -HashAlgorithm SHA256 `
  -CertStoreLocation 'Cert:\\CurrentUser\\My' -NotBefore (Get-Date).AddDays(-1) -NotAfter (Get-Date).AddYears(5) `
  -TextExtension @('2.5.29.37={text}1.3.6.1.5.5.7.3.3','2.5.29.19={text}')
$plain = -join ((48..57)+(65..90)+(97..122) | Get-Random -Count 24 | ForEach-Object {[char]$_})
Export-Certificate -Cert $c -FilePath '%s' -Type CERT | Out-Null
Export-PfxCertificate -Cert $c -FilePath '%s' -Password (ConvertTo-SecureString $plain -AsPlainText -Force) | Out-Null
Set-Content -LiteralPath '%s' -Value $plain -Encoding ascii
$c.Thumbprint
""" % (CERT_SUBJECT, cer, pfx, os.path.join(SIGN_DIR, "pfx_password.txt"))
    r = run(["powershell", "-NoProfile", "-Command", ps])
    thumb = (r.stdout or "").strip().splitlines()[-1] if r.stdout else ""
    if not re.fullmatch(r"[0-9A-Fa-f]{40}", thumb):
        raise SystemExit("[cert] 创建自签名证书失败：" + (r.stderr or "")[-800:])
    print("[cert] 新建证书 " + thumb)
    return thumb, cer


def trust(cer):
    for store in ("Root", "TrustedPublisher"):
        r = run(["certutil", "-addstore", "-user", "-f", store, cer])
        print("[trust] %-16s exit=%d" % (store, r.returncode))


def sign(exe, thumb):
    st = find_signtool()
    if not st:
        print("[sign] 未找到 signtool.exe，跳过签名")
        return False
    for ts in TS_SERVERS:
        r = run([st, "sign", "/sha1", thumb, "/fd", "SHA256", "/tr", ts, "/td", "SHA256",
                 "/a", "/d", "银豹后台软件版", exe])
        if r.returncode == 0:
            print("[sign] OK（时间戳 %s）" % ts)
            return True
    r = run([st, "sign", "/sha1", thumb, "/fd", "SHA256", "/a",
             "/d", "银豹后台软件版", exe])
    print("[sign] 时间戳失败，改为无时间戳签名 exit=%d" % r.returncode)
    return r.returncode == 0


def verify(exe):
    st = find_signtool()
    if not st:
        return False
    r = run([st, "verify", "/pa", "/v", exe])
    ok = r.returncode == 0
    print("[verify] %s" % ("签名验证通过" if ok else "签名验证失败"))
    return ok


def smoke(exe):
    report = os.path.join(HERE, "smoke_report.json")
    r = run([sys.executable, "-B", os.path.join(HERE, "smoke_test.py"), exe, "--silent"], timeout=100)
    raw = (r.stdout or "").strip()
    try:
        data = json.loads(raw)
    except ValueError:
        data = {"RESULT": "UNKNOWN", "raw": raw[-3000:], "stderr": (r.stderr or "")[-2000:]}
    with open(report, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print("[smoke] %s -> %s" % (data.get("RESULT"), report))
    return r.returncode == 0 and data.get("RESULT") == "PASS"


def current_tenths() -> int:
    """从成功版本状态读取整数十分位；旧项目从已有 PE 资源模板迁移。"""
    state = Path(PROJECT) / "release_version.json"
    if state.exists():
        data = json.loads(state.read_text(encoding="utf-8-sig"))
        value = data.get("version_tenths")
        if type(value) is not int or value < 10:
            raise ValueError("成功版本状态无效，拒绝重置版本历史")
        return value
    text = Path(VERSION_FILE).read_text(encoding="utf-8-sig")
    match = re.search(r"filevers=\((\d+),\s*(\d+),", text)
    if not match or int(match[2]) > 9:
        raise ValueError("现有版本资源无法确认，不猜测版本")
    return int(match[1]) * 10 + int(match[2])


def version_text(tenths: int) -> str:
    """整数算术保证 V1.9 的下一个版本为 V2.0。"""
    if type(tenths) is not int or tenths < 10:
        raise ValueError("版本必须是至少 V1.0 的整数十分位")
    return f"{tenths // 10}.{tenths % 10}"


def candidate_resource(tenths: int, filename: str) -> str:
    """生成候选资源文本，不提前改写权威版本状态。"""
    text = Path(VERSION_FILE).read_text(encoding="utf-8-sig")
    major, minor = divmod(tenths, 10)
    text = re.sub(r"(filevers|prodvers)=\([^)]*\)",
                  lambda m: f"{m[1]}=({major}, {minor}, 0, 0)", text)
    text = re.sub(r"StringStruct\('(FileVersion|ProductVersion)', '[^']*'\)",
                  lambda m: f"StringStruct('{m[1]}', '{major}.{minor}.0.0')", text)
    text = re.sub(r"StringStruct\('(ProductName|FileDescription)', '[^']*'\)",
                  lambda m: f"StringStruct('{m[1]}', '{APP_NAME}')", text)
    return re.sub(r"StringStruct\('OriginalFilename', '[^']*'\)",
                  lambda _: f"StringStruct('OriginalFilename', '{filename}')", text)


def atomic_json(path: Path, payload: dict) -> None:
    """先写同目录临时文件，再原子替换一个完整 JSON 文档。"""
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def verify_artifact(exe: str, tenths: int) -> None:
    """确认生成的是真实 x64 GUI EXE，且 PE 版本与候选一致。"""
    import pefile
    with pefile.PE(exe) as pe:
        fixed = pe.VS_FIXEDFILEINFO[0]
        version = (fixed.FileVersionMS >> 16, fixed.FileVersionMS & 0xffff,
                   fixed.FileVersionLS >> 16, fixed.FileVersionLS & 0xffff)
        expected = (*divmod(tenths, 10), 0, 0)
        if pe.FILE_HEADER.Machine != 0x8664 or pe.OPTIONAL_HEADER.Subsystem != 2:
            raise RuntimeError("产物不是 x64 GUI EXE")
        if version != expected:
            raise RuntimeError(f"PE 版本不一致：{version} != {expected}")
    import marshal
    from PyInstaller.archive.readers import CArchiveReader
    embedded = marshal.loads(CArchiveReader(exe).extract("main"))
    expected_code = compile((Path(PROJECT) / "main.py").read_bytes(),
                            embedded.co_filename, "exec", dont_inherit=True)
    if embedded != expected_code:
        raise RuntimeError("EXE 内嵌主程序与当前源码不一致")


def main() -> int:
    """所有发布门禁通过后才替换 EXE、写入成功版本及发布报告。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-sign", action="store_true")
    parser.add_argument("--no-smoke", action="store_true")
    options = parser.parse_args()
    if options.no_sign or options.no_smoke:
        parser.error("正式发布不能跳过签名或后台启动验证；失败不消耗版本")
    start = time.monotonic()
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ.setdefault("OMP_NUM_THREADS", "2")
    result = run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"], cwd=PROJECT)
    if result.returncode != 0:
        raise RuntimeError("回归测试未通过：\n" + (result.stderr or "")[-6000:])
    print("[tests] " + "\n".join((result.stderr or "").splitlines()[-4:]))
    tenths = current_tenths() + 1
    version = version_text(tenths)
    name = APP_NAME + "V" + version
    source = Path(PROJECT) / "main.py"
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    resource = candidate_resource(tenths, name + ".exe")
    with tempfile.TemporaryDirectory(prefix="pospal_release_") as staging:
        candidate = Path(staging) / "version_info.txt"
        candidate.write_text(resource, encoding="utf-8")
        ensure_icon()
        exe = build(str(candidate), name, staging)
        thumb, _cer = ensure_cert()
        # 复用已信任证书，不在构建过程中更改用户证书信任配置。
        if not sign(exe, thumb) or not verify(exe):
            raise RuntimeError("签名或校验失败，保留上一个成功版本")
        verify_artifact(exe, tenths)
        if not smoke(exe):
            raise RuntimeError("隐藏窗口独立启动验证失败，保留上一个成功版本")
        if hashlib.sha256(source.read_bytes()).hexdigest() != source_hash:
            raise RuntimeError("构建期间源码变化，拒绝发布不一致产物")
        digest = hashlib.sha256(Path(exe).read_bytes()).hexdigest().upper()
        final = Path(PROJECT) / (name + ".exe")
        report = {"version": "V" + version, "version_tenths": tenths,
                  "artifact": final.name, "sha256": digest,
                  "size_bytes": os.path.getsize(exe), "main_sha256": source_hash,
                  "built_at": datetime.now().astimezone().isoformat(),
                  "tests": "PASS", "signature": "verified, self-signed",
                  "smoke": "PASS, hidden offline standalone GUI",
                  "manual_visible_desktop_check": "not performed"}
        for destination in (final, Path(PROJECT) / (APP_NAME + ".exe")):
            temporary = destination.with_suffix(".exe.tmp")
            shutil.copy2(exe, temporary)
            os.replace(temporary, destination)
        # 到此所有门禁已通过；失败的候选不会进入成功版本状态。
        atomic_json(Path(HERE) / "release_report.json", report)
        Path(VERSION_FILE).write_text(resource, encoding="utf-8")
        atomic_json(Path(PROJECT) / "release_version.json", report)
    print("[done] V%s %.1fs SHA256=%s" % (version, time.monotonic() - start, digest))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print("[failed] " + str(exc), file=sys.stderr)
        sys.exit(1)
