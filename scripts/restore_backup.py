#!/usr/bin/env python3
"""restore_backup.py — verify, extract and compare a backup archive made by make_backup.py (stdlib only; no external host needed).

  verify  ARCHIVE                      check every file against MANIFEST.txt (sha256 + size), reject unsafe member names/types
  extract ARCHIVE --to DIR             verify first, then extract into a NEW or EMPTY directory. Never touches the home directory.
  compare ARCHIVE [--home ~]           list files that exist only in the backup, only on the machine, or differ (and which is newer)
All output is JSON. Exit code 0 = ok, 1 = verification/compare problem, 2 = refused (e.g. target directory not empty).
Restoring itself (copying files into place) is deliberately manual: read RESTORE.md inside the archive first.
"""
import argparse, gzip, hashlib, json, os, re, sys, tarfile, zlib

SPECIAL = {"MANIFEST.txt", "RESTORE.md", "SKIPPED.txt"}


def _safe(name):
    if not name or name.startswith("/") or "\\" in name or re.match(r"^[A-Za-z]:", name):
        return False
    return ".." not in name.split("/")


def _scan(path):
    """Return (members {name: (sha, size, mtime)}, manifest_text, problems)."""
    members, problems, manifest = {}, [], None
    try:
        with gzip.open(path, "rb") as g:            # read the WHOLE gzip stream: catches truncation and CRC errors
            while g.read(1024 * 1024):
                pass
        with tarfile.open(path, "r:gz") as tf:
            for m in tf:
                if not _safe(m.name):
                    problems.append(f"unsafe member name: {m.name!r}"); continue
                if not m.isreg():
                    problems.append(f"not a regular file: {m.name}"); continue
                h, n = hashlib.sha256(), 0
                f = tf.extractfile(m)
                while True:
                    c = f.read(1024 * 1024)
                    if not c:
                        break
                    h.update(c); n += len(c)
                    if m.name == "MANIFEST.txt":
                        manifest = (manifest or b"") + c
                members[m.name] = (h.hexdigest(), n, m.mtime)
    except (tarfile.TarError, EOFError, OSError, zlib.error) as e:
        problems.append(f"archive unreadable: {e}")
    return members, (manifest.decode("utf-8", "replace") if manifest is not None else None), problems


def verify(path):
    members, manifest, problems = _scan(path)
    res = {"archive": os.path.basename(path), "members": len(members), "problems": problems, "mismatch": [], "missing": [], "unlisted": []}
    if manifest is None:
        problems.append("MANIFEST.txt missing")
    else:
        listed = {}
        for line in manifest.splitlines():
            m = re.match(r"^([0-9a-f]{64})  (\d+)  (.+)$", line)
            if not m:
                problems.append(f"bad MANIFEST line: {line[:60]!r}"); continue
            listed[m.group(3)] = (m.group(1), int(m.group(2)))
        for name, (sha, size) in listed.items():
            got = members.get(name)
            if got is None:
                res["missing"].append(name)
            elif (got[0], got[1]) != (sha, size):
                res["mismatch"].append(name)
        res["unlisted"] = sorted(n for n in members if n not in listed and n != "MANIFEST.txt")
        res["manifest_entries"] = len(listed)
    res["ok"] = not (problems or res["mismatch"] or res["missing"] or res["unlisted"])
    return res, members


def extract(path, to):
    res, members = verify(path)
    if not res["ok"]:
        res["refused"] = "verification failed; nothing extracted"
        return res, 1
    to = os.path.abspath(to)
    if os.path.exists(to) and (not os.path.isdir(to) or os.listdir(to)):
        return {"refused": f"{to} exists and is not an empty directory"}, 2
    os.makedirs(to, exist_ok=True)
    n = 0
    with tarfile.open(path, "r:gz") as tf:
        for m in tf:
            dest = os.path.join(to, *m.name.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as out:
                out.write(tf.extractfile(m).read())
            os.utime(dest, (m.mtime, m.mtime))
            n += 1
    res.update({"extracted_to": to, "files_written": n})
    return res, 0


def compare(path, home):
    res, members = verify(path)
    home = os.path.abspath(os.path.expanduser(home))
    out = {"archive": res["archive"], "verified": res["ok"], "same": 0, "only_in_backup": [], "only_on_machine": [], "differs": []}
    roots = set()
    for name, (sha, size, mtime) in sorted(members.items()):
        if name in SPECIAL:
            continue
        roots.add(name.split("/")[0])
        full = os.path.join(home, *name.split("/"))
        if not os.path.isfile(full):
            out["only_in_backup"].append(name); continue
        h = hashlib.sha256()
        with open(full, "rb") as f:
            for c in iter(lambda: f.read(1024 * 1024), b""):
                h.update(c)
        if h.hexdigest() == sha:
            out["same"] += 1
        else:
            newer = "machine" if os.path.getmtime(full) > mtime else "backup"
            out["differs"].append({"path": name, "newer": newer})
    for root in sorted(roots):
        base = os.path.join(home, root)
        if os.path.isdir(base):
            for d, dirs, files in os.walk(base):
                dirs[:] = [x for x in dirs if x not in (".git", "node_modules", "__pycache__", "backup_out")]
                for fn in files:
                    rel = os.path.relpath(os.path.join(d, fn), home).replace(os.sep, "/")
                    if rel not in members:
                        out["only_on_machine"].append(rel)
    out["only_on_machine"] = out["only_on_machine"][:200]
    return out, (0 if res["ok"] else 1)


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    v = sp.add_parser("verify"); v.add_argument("archive")
    e = sp.add_parser("extract"); e.add_argument("archive"); e.add_argument("--to", required=True)
    c = sp.add_parser("compare"); c.add_argument("archive"); c.add_argument("--home", default="~")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if a.cmd == "verify":
        res, _ = verify(a.archive); code = 0 if res["ok"] else 1
    elif a.cmd == "extract":
        res, code = extract(a.archive, a.to)
    else:
        res, code = compare(a.archive, a.home)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    sys.exit(code)


if __name__ == "__main__":
    main()
