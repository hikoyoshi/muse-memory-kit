#!/usr/bin/env python3
"""make_backup.py v2.0.0 — build ONE backup archive of the assistant's memory & workspace (stdlib only; no external host needed).

Output: <backup_out>/<assistant_name>-backup-YYYYMMDD-HHMM.tar.gz containing
  <files>        copied from HOME, paths relative to HOME
  RESTORE.md     recovery manual (generated here)
  SKIPPED.txt    what was left out and why (never contains the secret itself)
  MANIFEST.txt   '<sha256>  <bytes>  <path>' for every other file (written last, from the bytes actually archived)
Upload to cloud storage is NOT done here: the assistant does it with its own connector (templates/cron_daily_backup.md).

No size cap (everything is streamed). The only guard is free disk space (selected size + 256 MB).
Safety:
  * credential-like FILE NAMES (.env, id_*, *.pem, *.key, cookies, tokens.json, .ssh/ ...) are skipped
  * files whose CONTENT looks like a secret (private key block, ghp_/sk-/AIza/ya29/JWT, 'password: <value>') are skipped
  * symlinks, special files and names with ':' '\\' or control characters are skipped (listed in SKIPPED.txt)
Nothing is deleted, except after a successful build: older archives with the same name pattern inside backup_out are pruned
to the newest `keep_local` (the folder is dedicated to these archives).
Also appends one line to log_file. Prints one JSON line: {file,path,bytes,sha256,md5,files,skipped,pruned}.
Usage: make_backup.py [--home ~] [--config PATH] [--out DIR] [--now "YYYY-MM-DD HH:MM"] [--no-log]
Extra paths (relative to HOME, one per line, '#' comments) go in include_file (default workspace/tools/backup_includes.txt).
"""
import argparse, datetime, hashlib, io, json, os, re, shutil, sys, tarfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kit_common as kc

DEFAULT_INCLUDES = [
    "SOUL.md", "IDENTITY.md", "USER.md", "AGENTS.md", "MEMORY.md", "TOOLS.md",
    "memory", "dreams", "workspace/goals", "workspace/custom-skills", "workspace/custom-connectors",
    "workspace/tools", "workspace/memory_kit", "workspace/backups", "workspace/backup_staging",
]

EXCLUDE_DIRS = {".git", "node_modules", "__pycache__", ".cache", ".ssh", "backup_out", "_backup_tmp"}
SCAN_CHUNK = 4 * 1024 * 1024
SCAN_OVERLAP = 4096
MAX_MEMBERS = 200000
DISK_MARGIN = 256 * 1024 * 1024
RE_SECRET_NAME = re.compile(
    r"(^|/)(\.env.*|id_(rsa|ed25519|ecdsa|dsa).*|.*\.(pem|key|ppk|p12|pfx|kdbx)|cookies?(\..*)?|\.netrc|"
    r"authorized_keys|known_hosts|credentials.*|secrets?(\..*)?|(access_|refresh_|auth_|api_)?tokens?\.(json|txt|ya?ml|env))$", re.I)
RE_SECRET_DIR = re.compile(r"(^|/)\.ssh(/|$)", re.I)
SECRET_PATTERNS = [
    ("private key block", re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("AWS access key id", re.compile(rb"AKIA[0-9A-Z]{16}")),
    ("GitHub token", re.compile(rb"(ghp|gho|ghs|ghu)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}")),
    ("API secret key (sk-)", re.compile(rb"sk-[A-Za-z0-9_\-]{20,}")),
    ("Slack token", re.compile(rb"xox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("Google API key", re.compile(rb"AIza[0-9A-Za-z_\-]{30,}")),
    ("Google OAuth token", re.compile(rb"ya29\.[0-9A-Za-z_\-]{20,}")),
    ("JWT", re.compile(rb"eyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}")),
    ("assigned secret value", re.compile(
        rb"(?i)\b(password|passwd|secret|token|client[_\-]?secret|private[_\-]?key|api[_\-]?key|access[_\-]?token|refresh[_\-]?token|auth[_\-]?token|bearer)\b"
        rb"[\"']?[ \t]*[:=][ \t]*[\"']?[A-Za-z0-9_\-/+=.]{16,}")),
]


RESTORE_TEMPLATE = """# RESTORE.md — {name} 復活手冊
產生時間：{stamp}｜本包檔案數：{count}

## 這是什麼
這是助理「{name}」的備份包：人格與記憶檔、memory/、goals、自建技能與連接器、工具、排程清單（workspace/backup_staging/SCHEDULES.md，如有）。
**不含**密碼、Cookie、Token、金鑰；被跳過的檔案列在 SKIPPED.txt。

## 還原步驟（新的助理／VM 照著做）
1. 先讀本檔，再讀 SOUL.md、AGENTS.md、MEMORY.md，了解你是誰、規則是什麼。
2. 驗證備份：python3 workspace/tools/memory_kit/scripts/restore_backup.py verify <備份檔>（用 MANIFEST.txt 逐檔核對 sha256）。
3. 解開到一個**新的空資料夾**：python3 .../scripts/restore_backup.py extract <備份檔> --to ~/restore_tmp ；不要直接解到家目錄。
4. 與現有檔案比較：python3 .../scripts/restore_backup.py compare <備份檔>，它會列出「只在備份」「只在現場」「內容不同（誰較新）」。
5. 逐項把記憶與人格檔恢復。**不要覆蓋比備份更新的記憶**：同名檔案若現場較新，先備份現場版本，再和使用者確認。
6. 依 workspace/backup_staging/SCHEDULES.md 重建排程。**不要自動啟用原本已暫停的排程**，先問使用者。
7. 服務環境（連接器、工具）只當參考，重新核對路徑與權限。**請使用者親自重新授權登入**所有連接器與金鑰（本包沒有任何憑證）。

## 還原守則
- 不覆蓋新記憶、不直接執行舊腳本（先讀懂再跑）、不自動開啟已暫停的任務、不擅自發布或付款。
- 還原後，把「還原時間、還原了什麼、跳過了什麼」寫進 MEMORY.md，並告訴使用者。
"""


class Changed(Exception):
    pass


class HashReader:
    """File wrapper: hash and count exactly the bytes handed to tarfile."""
    def __init__(self, f):
        self.f, self.h, self.n = f, hashlib.sha256(), 0

    def read(self, n=-1):
        b = self.f.read(n)
        self.h.update(b)
        self.n += len(b)
        return b


def scan_file(full):
    """Stream the file; return the label of the first secret-like pattern, else None. Raises OSError."""
    tail = b""
    with open(full, "rb") as f:
        while True:
            chunk = f.read(SCAN_CHUNK)
            if not chunk:
                return None
            buf = tail + chunk
            for label, rx in SECRET_PATTERNS:
                if rx.search(buf):
                    return label
            tail = buf[-SCAN_OVERLAP:]


def collect(home, includes, skipped):
    """Return sorted list of (relpath, fullpath, size) for files to archive."""
    out = {}

    def consider(rel, full):
        rel = rel.replace(os.sep, "/")
        if RE_SECRET_DIR.search(rel) or RE_SECRET_NAME.search(rel):
            skipped.append((rel, "credential-like file name")); return
        if os.path.islink(full) or not os.path.isfile(full):
            skipped.append((rel, "not a regular file (symlink/special)")); return
        if any(ord(c) < 32 or ord(c) == 127 for c in rel) or len(rel) > 200 or ":" in rel or "\\" in rel:
            skipped.append((rel, "unsafe file name")); return
        try:
            size = os.path.getsize(full)
            why = scan_file(full)
        except OSError:
            skipped.append((rel, "unreadable")); return
        if why:
            skipped.append((rel, f"secret-like content ({why})")); return
        out[rel] = (full, size)

    for inc in includes:
        inc = inc.strip().strip("/")
        if not inc or inc.startswith("#") or ".." in inc.split("/") or os.path.isabs(inc):
            continue
        full = os.path.join(home, inc)
        if os.path.islink(full):
            skipped.append((inc, "symlink")); continue
        if os.path.isfile(full):
            consider(inc, full)
        elif os.path.isdir(full):
            for root, dirs, files in os.walk(full, followlinks=False):
                dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_DIRS and not os.path.islink(os.path.join(root, d)))
                for fn in sorted(files):
                    p = os.path.join(root, fn)
                    consider(os.path.relpath(p, home), p)
    return [(r, f, s) for r, (f, s) in sorted(out.items())]


def _add_bytes(tf, name, data, now):
    ti = tarfile.TarInfo(name); ti.size = len(data); ti.mtime = int(now.timestamp()); ti.mode = 0o644
    tf.addfile(ti, io.BytesIO(data))
    return hashlib.sha256(data).hexdigest(), len(data)


def _write_archive(tmp, items, restore, skipped_txt, now):
    entries = {}
    with tarfile.open(tmp, "w:gz", compresslevel=6) as tf:
        for rel, full, _size in items:
            try:
                st = os.stat(full)
                ti = tarfile.TarInfo(rel); ti.size = st.st_size; ti.mtime = int(st.st_mtime); ti.mode = 0o644
                with open(full, "rb") as f:
                    hr = HashReader(f)
                    tf.addfile(ti, hr)
            except OSError as e:
                raise Changed(f"{rel}: {e}")
            if hr.n != ti.size:
                raise Changed(f"{rel}: size changed while reading")
            entries[rel] = (hr.h.hexdigest(), hr.n)
        entries["RESTORE.md"] = _add_bytes(tf, "RESTORE.md", restore, now)
        entries["SKIPPED.txt"] = _add_bytes(tf, "SKIPPED.txt", skipped_txt, now)
        manifest = "".join(f"{h}  {n}  {r}\n" for r, (h, n) in sorted(entries.items())).encode("utf-8")
        _add_bytes(tf, "MANIFEST.txt", manifest, now)
    return len(entries)


def _sha_file(path):
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as f:
        while True:
            c = f.read(1024 * 1024)
            if not c:
                return h.hexdigest(), n
            h.update(c); n += len(c)




def _md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            c = f.read(1024 * 1024)
            if not c:
                return h.hexdigest()
            h.update(c)


def build(cfg, outdir, now, write_log=True):
    home = cfg["_home"]
    includes = list(DEFAULT_INCLUDES)
    extra = kc.path_in(cfg, cfg["include_file"])
    if os.path.isfile(extra):
        with open(extra, encoding="utf-8", errors="replace") as f:
            includes += [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]
    skipped = []
    items = [(r, f, s) for r, f, s in collect(home, includes, skipped) if r not in ("MANIFEST.txt", "RESTORE.md", "SKIPPED.txt")]
    if len(items) + 3 > MAX_MEMBERS:
        raise SystemExit("too many files")
    total = sum(s for _r, _f, s in items)
    os.makedirs(outdir, exist_ok=True)
    if shutil.disk_usage(outdir).free < total + DISK_MARGIN:
        raise SystemExit(f"not enough free disk space (need about {total + DISK_MARGIN} bytes)")
    name_prefix = re.sub(r"[^A-Za-z0-9_-]", "", cfg["assistant_name"]) or "muse"
    stamp = now.strftime("%Y-%m-%d %H:%M")
    restore = RESTORE_TEMPLATE.format(name=cfg["assistant_name"], stamp=stamp, count=len(items) + 3).encode("utf-8")
    sk = (["# SKIPPED — 以下項目未放進備份（原因；不含任何機密內容）", ""] + [f"- {r}: {w}" for r, w in sorted(skipped)]) if skipped else \
         ["# SKIPPED — 沒有任何項目被跳過"]
    skipped_txt = ("\n".join(sk) + "\n").encode("utf-8")
    name = f"{name_prefix}-backup-" + now.strftime("%Y%m%d-%H%M") + ".tar.gz"
    path = os.path.join(outdir, name)
    if os.path.exists(path):
        raise SystemExit(f"{name} already exists; refusing to overwrite")
    tmp = path + ".tmp"
    count = 0
    for attempt in (1, 2):           # a file changing while it is read gets one more try
        try:
            count = _write_archive(tmp, items, restore, skipped_txt, now)
            break
        except Changed as e:
            if os.path.exists(tmp):
                os.remove(tmp)
            if attempt == 2:
                raise SystemExit(f"a file kept changing while it was being archived: {e}")
        except BaseException:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
    sha, size = _sha_file(tmp)
    os.replace(tmp, path)
    pat = re.compile("^" + re.escape(name_prefix) + r"-backup-\d{8}-\d{4}\.tar\.gz$")
    old = sorted(n for n in os.listdir(outdir) if pat.match(n))
    pruned = old[:-cfg["keep_local"]] if cfg["keep_local"] > 0 else []
    for n in pruned:
        os.remove(os.path.join(outdir, n))
    res = {"file": name, "path": path, "bytes": size, "sha256": sha, "md5": _md5_file(path), "files": count,
           "skipped": [f"{r}: {w}" for r, w in sorted(skipped)], "pruned": pruned}
    if write_log:
        lp = kc.path_in(cfg, cfg["log_file"])
        os.makedirs(os.path.dirname(lp), exist_ok=True)
        with open(lp, "a", encoding="utf-8", newline="\n") as f:
            f.write(f"{stamp}｜{name}｜{size}｜{count}｜skipped {len(skipped)}｜本機完成（雲端結果由助理補記）\n")
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home"); ap.add_argument("--config"); ap.add_argument("--out")
    ap.add_argument("--now", help="YYYY-MM-DD HH:MM (tests only)"); ap.add_argument("--no-log", action="store_true")
    a = ap.parse_args()
    cfg = kc.load_config(a.config, a.home)
    out = os.path.abspath(a.out) if a.out else kc.path_in(cfg, cfg["backup_out"])
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(build(cfg, out, kc.now_local(cfg, a.now), not a.no_log), ensure_ascii=False))


if __name__ == "__main__":
    main()
