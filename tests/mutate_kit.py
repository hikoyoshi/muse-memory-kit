"""Mutation check: break one safety rule at a time in a COPY of the kit and make sure the tests notice. Run: python3 mutate_kit.py"""
import os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)

# The number-token check is redundant by construction: the removed text is verified to be in the archive verbatim just before,
# so every token in it is in the archive too. It is kept as defence in depth and cannot be killed by a test.
EQUIVALENT = {"skip number-token check"}

MUTATIONS = [
    ("scripts/memory_archive.py", 'if len(hits) != 1:\n            raise Refuse(f"prefix must match', 'if len(hits) < 1:\n            raise Refuse(f"prefix must match', "prefix may match several lines"),
    ("scripts/memory_archive.py", 'if len(q) < 8:', 'if len(q) < 0:', "no minimum prefix length"),
    ("scripts/memory_archive.py", "    if removed not in arch_text:", "    if False:", "skip archive verification"),
    ("scripts/memory_archive.py", "    if missing:\n        raise Refuse", "    if False:\n        raise Refuse", "skip number-token check"),
    ("scripts/memory_archive.py", "shutil.copyfile(path, raw)", "pass", "no raw copy"),
    ("scripts/memory_archive.py", "if os.path.exists(dest):\n        raise Refuse", "if False:\n        raise Refuse", "overwrite daily destination"),
    ("scripts/memory_archive.py", "if age <= cfg[\"daily_keep_days\"] and not a.force:", "if False:", "archive young daily notes"),
    ("scripts/memory_archive.py", "if full.startswith(arch + os.sep):\n        raise Refuse", "if False:\n        raise Refuse", "allow editing archive"),
    ("scripts/memory_archive.py", "if not (full == home or full.startswith(home + os.sep)):\n        raise Refuse", "if False:\n        raise Refuse", "allow paths outside home"),
    ("scripts/memory_archive.py", "i += 1\n        cand =", "i += 0\n        cand =", "raw copy name collision (loops/overwrites)"),
    ("scripts/make_backup.py", 'if RE_SECRET_DIR.search(rel) or RE_SECRET_NAME.search(rel):', 'if False:', "include credential-like file names"),
    ("scripts/make_backup.py", "        if why:\n            skipped.append", "        if False:\n            skipped.append", "include secret-like content"),
    ("scripts/make_backup.py", 'or ":" in rel or "\\\\" in rel:', 'or False:', "include names with colon/backslash"),
    ("scripts/make_backup.py", "for n in pruned:\n        os.remove", "for n in []:\n        os.remove", "never prune"),
    ("scripts/make_backup.py", "pruned = old[:-cfg[\"keep_local\"]] if cfg[\"keep_local\"] > 0 else []", "pruned = old", "prune everything"),
    ("scripts/make_backup.py", 'raise SystemExit(f"{name} already exists; refusing to overwrite")', "pass", "overwrite same-minute archive"),
    ("scripts/restore_backup.py", "            while g.read(1024 * 1024):\n                pass\n", "            pass\n", "no full-stream gzip read"),
    ("scripts/restore_backup.py", 'if not _safe(m.name):', 'if False:', "accept unsafe member names"),
    ("scripts/restore_backup.py", 'if os.path.exists(to) and (not os.path.isdir(to) or os.listdir(to)):', 'if False:', "extract into non-empty dir"),
    ("scripts/restore_backup.py", '    if not res["ok"]:\n        res["refused"]', '    if False:\n        res["refused"]', "extract without verifying"),
    ("scripts/memory_audit.py", "if chars > cap:", "if chars > cap * 100:", "never flag over-cap"),
    ("scripts/memory_audit.py", "chars = len(text)", "chars = len(text.encode('utf-8'))", "count bytes instead of characters"),
    ("scripts/memory_audit.py", '(today - created).days > cfg["pending_days"]', '(today - created).days > 9999', "ignore overdue pending"),
    ("scripts/init_kit.py", "if os.path.exists(cfg[\"_config_path\"]):", "if False:", "overwrite existing config"),
    ("scripts/first_run_check.py", 'fn != fn.strip() or ', '', "accept folder names with surrounding spaces"),
    ("scripts/first_run_check.py", 'if not isinstance(v[k], bool):', 'if False:', "accept non-boolean approve_trash/cloud_enabled"),
    ("scripts/first_run_check.py", 'or not re.fullmatch(r"[A-Za-z0-9_-]{8,}", fid)', '', "accept missing folder id"),
    ("scripts/first_run_check.py", 'if existing and not a.force:', 'if False:', "overwrite rendered files without --force"),
    ("scripts/first_run_check.py", 'if v["approve_trash"]:'+chr(10)+'        return', 'if True:'+chr(10)+'        return', "always instruct trash cleanup"),
    ("scripts/first_run_check.py", 'return 36 if f == "daily"', 'return 1 if f == "daily"', "wrong stale hours for daily"),
    ("scripts/first_run_check.py", '"backup_time": "00:00", "keep_local": 3', '"backup_time": "01:00", "keep_local": 3', "default time differs from reference"),
    ("scripts/first_run_check.py", '"keep_remote": 3, "approve_trash": True', '"keep_remote": 5, "approve_trash": True', "default keep differs from reference"),
    ("scripts/first_run_check.py", 'if left:', 'if False:', "ignore unresolved placeholders"),
    ("scripts/first_run_check.py", '    if not v["create_folder_if_missing"]:', '    if False:', "always allow folder creation"),
    ("scripts/first_run_check.py", '"folder_id": "", "create_folder_if_missing": True,', '"folder_id": "", "create_folder_if_missing": False,', "default no longer creates the folder"),
    ("scripts/first_run_check.py", '"兩次查詢都必須是「成功回傳 0 筆」才算找不到', '"兩次查詢有一次是 0 筆就算找不到', "creation on a single empty result"),
    ("scripts/first_run_check.py", 'if not isinstance(v["create_folder_if_missing"], bool):', 'if False:', "accept non-boolean create flag"),
]


def main():
    survivors = []
    for i, (rel, old, new, why) in enumerate(MUTATIONS, 1):
        tmp = tempfile.mkdtemp(prefix="mut_")
        try:
            dst = os.path.join(tmp, "kit")
            shutil.copytree(KIT, dst, ignore=shutil.ignore_patterns("__pycache__"))
            p = os.path.join(dst, rel)
            s = open(p, encoding="utf-8", newline="").read()
            if s.count(old) != 1:
                print(f"[{i:02}] SETUP-ERROR ({s.count(old)} matches) {why}")
                survivors.append(why + " (setup)")
                continue
            open(p, "w", encoding="utf-8", newline="").write(s.replace(old, new))
            r = subprocess.run([sys.executable, os.path.join(dst, "tests", "test_kit.py")], capture_output=True, timeout=300,
                               env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            killed = r.returncode != 0
            print(f"[{i:02}] {'KILLED  ' if killed else 'SURVIVED'} {why}")
            if not killed:
                survivors.append(why)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    real = [x for x in survivors if x not in EQUIVALENT]
    print("SURVIVORS (excluding known-equivalent):", real, "| known-equivalent:", [x for x in survivors if x in EQUIVALENT])
    sys.exit(1 if real else 0)


if __name__ == "__main__":
    main()
