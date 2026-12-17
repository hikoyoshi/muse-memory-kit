#!/usr/bin/env python3
"""install.py — install the Muse memory & backup kit into a home directory (stdlib only, Python 3.8+).

Run it from the downloaded repository folder:
    python3 install.py                  # DRY RUN: verifies the download, prints what would be written
    python3 install.py --apply          # install

What it does
  1. Verifies every file of this download against KIT_MANIFEST.sha256 (refuses to install if anything differs).
  2. Copies scripts/, templates/, SKILL.md, SETUP.md, KIT_MANIFEST.sha256 (+ LICENSE) to  <home>/workspace/tools/memory_kit/
  3. Copies SKILL.md to the custom-skill folder (default <home>/workspace/custom-skills/memory-and-backup/SKILL.md; --no-skill to skip,
     --skill-dir to change). Whether your platform accepts this skill format must be checked by the assistant.
  4. Re-hashes every installed file.
It never deletes anything, never touches your memory files, config or backups, and creates no schedules.
If a destination file already exists with different content, NOTHING is written unless you add --force
(then the old file is kept next to it as <name>.prev).
Options: --home DIR (default ~)   --skill-dir DIR   --no-skill   --apply   --force
Exit codes: 0 ok, 2 refused (verification failed or conflicts).
"""
import argparse, hashlib, json, os, shutil, sys

ROOT = os.path.dirname(os.path.abspath(__file__))
INSTALL_DIRS = ("scripts", "templates")
INSTALL_FILES = ("SKILL.md", "SETUP.md", "KIT_MANIFEST.sha256", "LICENSE")


class Refuse(Exception):
    pass


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1024 * 1024), b""):
            h.update(c)
    return h.hexdigest()


def verify_source():
    mf = os.path.join(ROOT, "KIT_MANIFEST.sha256")
    if not os.path.isfile(mf):
        raise Refuse("KIT_MANIFEST.sha256 is missing: this does not look like a complete download")
    bad, n = [], 0
    with open(mf, encoding="utf-8") as f:
        for line in f:
            parts = line.rstrip("\n").split("  ", 2)
            if len(parts) != 3:
                raise Refuse(f"bad manifest line: {line[:60]!r}")
            digest, size, rel = parts
            n += 1
            p = os.path.join(ROOT, *rel.split("/"))
            if ".." in rel.split("/") or not os.path.isfile(p) or sha256(p) != digest or os.path.getsize(p) != int(size):
                bad.append(rel)
    if bad:
        raise Refuse(f"{len(bad)} file(s) do not match KIT_MANIFEST.sha256 (incomplete or modified download): {bad[:8]}")
    return n


def source_files():
    out = []
    for d in INSTALL_DIRS:
        base = os.path.join(ROOT, d)
        for dp, dirs, files in os.walk(base):
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            for fn in sorted(files):
                if not fn.endswith(".pyc"):
                    out.append(os.path.relpath(os.path.join(dp, fn), ROOT).replace(os.sep, "/"))
    out += [f for f in INSTALL_FILES if os.path.isfile(os.path.join(ROOT, f))]
    return sorted(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home"); ap.add_argument("--skill-dir"); ap.add_argument("--no-skill", action="store_true")
    ap.add_argument("--apply", action="store_true"); ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    home = os.path.abspath(os.path.expanduser(a.home or "~"))
    try:
        n = verify_source()
        dest_root = os.path.join(home, "workspace", "tools", "memory_kit")
        jobs = [(os.path.join(ROOT, *rel.split("/")), os.path.join(dest_root, *rel.split("/")), rel) for rel in source_files()]
        skill_dir = os.path.abspath(os.path.expanduser(a.skill_dir)) if a.skill_dir else os.path.join(home, "workspace", "custom-skills", "memory-and-backup")
        if not a.no_skill:
            jobs.append((os.path.join(ROOT, "SKILL.md"), os.path.join(skill_dir, "SKILL.md"), "SKILL.md (skill folder)"))
        create, same, conflicts = [], [], []
        for src, dst, rel in jobs:
            if not os.path.exists(dst):
                create.append(rel)
            elif os.path.isfile(dst) and sha256(dst) == sha256(src):
                same.append(rel)
            else:
                conflicts.append(rel)
        res = {"mode": "apply" if a.apply else "dry-run", "source_verified_files": n, "install_dir": dest_root,
               "skill_file": None if a.no_skill else os.path.join(skill_dir, "SKILL.md"),
               "to_create": len(create), "unchanged": len(same), "conflicts": conflicts}
        if conflicts and not a.force:
            raise Refuse(f"{len(conflicts)} destination file(s) already exist with different content (nothing written). "
                         f"Review them, or re-run with --force to replace them (old copies are kept as .prev): {conflicts[:8]}")
        if a.apply:
            for src, dst, rel in jobs:
                if os.path.isfile(dst) and sha256(dst) == sha256(src):
                    continue
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                if os.path.exists(dst):
                    shutil.copyfile(dst, dst + ".prev")
                tmp = dst + ".install-tmp"
                shutil.copyfile(src, tmp)
                os.replace(tmp, dst)
            wrong = [rel for src, dst, rel in jobs if not os.path.isfile(dst) or sha256(dst) != sha256(src)]
            if wrong:
                raise Refuse(f"post-install hash check failed for: {wrong}")
            res["installed_and_verified"] = len(jobs)
            res["next"] = ["python3 " + os.path.join(dest_root, "scripts", "first_run_check.py") + " check",
                           "then follow " + os.path.join(dest_root, "templates", "first_run_dialog.md") + " with the user"]
        else:
            res["next"] = ["re-run with --apply to install"]
    except Refuse as e:
        print(json.dumps({"refused": str(e)}, ensure_ascii=False, indent=1))
        sys.exit(2)
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
