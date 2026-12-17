#!/usr/bin/env python3
"""first_run_check.py — support for the first-run conversation (preflight + answers -> config + ready-to-use schedule prompts).

  check    [--home ~]                      READ-ONLY environment check: Python version, home writable, disk space, which memory files exist,
                                           whether the kit is already configured, rough size of a backup. Prints JSON incl. "ready" and "issues".
  defaults [--home ~] [--name NAME]        prints the DEFAULT answers (the parameters the author runs) as JSON; save it as answers.json to use them as-is.
  render   --answers FILE [--home ~] [--apply] [--force] [--templates DIR]
                                           validates the answers; DRY RUN by default (prints the plan). With --apply it writes
                                           <home>/workspace/memory_kit/config.json, answers.json and rendered/{daily_backup_prompt,weekly_review_prompt}.txt.
                                           Existing files are never overwritten unless --force. It does NOT create schedules or touch any cloud storage:
                                           the assistant does that with its own scheduler and connector, using the rendered text verbatim.

Answers (JSON). Required: assistant_name, utc_offset_hours, timezone_name, cloud_enabled, backup_frequency, backup_time, keep_local, approve_trash.
  cloud_enabled=true also needs: provider, folder_name, folder_id (filled in after the assistant found exactly one folder with that exact name), keep_remote.
  backup_frequency: "daily" | "every_n_days" (+ every_n_days: 2..30) | "weekly" (+ backup_weekday: 1=Mon..7=Sun)
  review_weekday (1..7), review_time "HH:MM" are optional (default Sunday 21:00).
  create_folder_if_missing (default true): if no folder with that exact name exists, the assistant creates ONE (after the final confirmation) instead of stopping.
  approve_trash: true/false — whether the assistant may move cloud copies beyond keep_remote to the trash (recoverable). Must be answered explicitly.
"""
import argparse, glob, json, os, re, shutil, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kit_common as kc

WEEKDAYS = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "日"}
REQUIRED = ["assistant_name", "utc_offset_hours", "timezone_name", "cloud_enabled", "backup_frequency", "backup_time", "keep_local", "approve_trash"]
OPTIONAL = ["provider", "folder_name", "folder_id", "keep_remote", "every_n_days", "backup_weekday", "review_weekday", "review_time", "mode",
            "create_folder_if_missing"]
RE_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class Invalid(Exception):
    pass


def default_answers(name="muse"):
    """The parameters the author's own assistant has been running with (daily 00:00 Asia/Taipei, keep 3 locally and in Google Drive)."""
    return {
        "mode": "default", "assistant_name": name, "utc_offset_hours": 8, "timezone_name": "Asia/Taipei",
        "cloud_enabled": True, "provider": "Google Drive", "folder_name": f"{name}_backup", "folder_id": "", "create_folder_if_missing": True,
        "backup_frequency": "daily", "backup_time": "00:00", "keep_local": 3, "keep_remote": 3, "approve_trash": True,
        "review_weekday": 7, "review_time": "21:00",
    }


def _int(v, lo, hi, what):
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise Invalid(f"{what} must be an integer {lo}..{hi}, got {v!r}")
    return v


def validate(a):
    unknown = sorted(set(a) - set(REQUIRED) - set(OPTIONAL))
    if unknown:
        raise Invalid(f"unknown answer keys: {unknown}")
    missing = [k for k in REQUIRED if k not in a]
    if missing:
        raise Invalid(f"missing answers: {missing}")
    v = dict(a)
    name = v["assistant_name"]
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", name):
        raise Invalid("assistant_name must be 1-32 characters of letters, digits, _ or - (it becomes part of the backup file name)")
    off = v["utc_offset_hours"]
    if isinstance(off, bool) or not isinstance(off, (int, float)) or not -12 <= off <= 14:
        raise Invalid("utc_offset_hours must be a number between -12 and 14")
    if not isinstance(v["timezone_name"], str) or not v["timezone_name"].strip():
        raise Invalid("timezone_name is required (e.g. Asia/Taipei)")
    for k in ("cloud_enabled", "approve_trash"):
        if not isinstance(v[k], bool):
            raise Invalid(f"{k} must be true or false (answer it explicitly)")
    if not isinstance(v["backup_time"], str) or not RE_TIME.match(v["backup_time"]):
        raise Invalid("backup_time must be HH:MM (24h)")
    v["keep_local"] = _int(v["keep_local"], 1, 30, "keep_local")
    freq = v["backup_frequency"]
    if freq not in ("daily", "every_n_days", "weekly"):
        raise Invalid("backup_frequency must be daily, every_n_days or weekly")
    if freq == "every_n_days":
        v["every_n_days"] = _int(v.get("every_n_days"), 2, 30, "every_n_days")
    if freq == "weekly":
        v["backup_weekday"] = _int(v.get("backup_weekday"), 1, 7, "backup_weekday")
    v["review_weekday"] = _int(v.get("review_weekday", 7), 1, 7, "review_weekday")
    v["review_time"] = v.get("review_time", "21:00")
    if not isinstance(v["review_time"], str) or not RE_TIME.match(v["review_time"]):
        raise Invalid("review_time must be HH:MM (24h)")
    if v["cloud_enabled"]:
        fn = v.get("folder_name")
        if not isinstance(fn, str) or not fn or fn != fn.strip() or "/" in fn or "\\" in fn:
            raise Invalid("folder_name must be non-empty, without leading/trailing spaces and without slashes "
                          "(a trailing space once made an exact-name search find nothing)")
        v["create_folder_if_missing"] = v.get("create_folder_if_missing", True)
        if not isinstance(v["create_folder_if_missing"], bool):
            raise Invalid("create_folder_if_missing must be true or false")
        fid = v.get("folder_id")
        if not isinstance(fid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,}", fid):
            raise Invalid("folder_id is required when cloud_enabled: first confirm that exactly ONE folder with that exact name exists, then record its id")
        if not isinstance(v.get("provider"), str) or not v["provider"].strip():
            raise Invalid("provider is required when cloud_enabled (e.g. Google Drive)")
        v["keep_remote"] = _int(v.get("keep_remote"), 1, 30, "keep_remote")
    return v


def schedule_text(v):
    t, tz = v["backup_time"], v["timezone_name"]
    f = v["backup_frequency"]
    if f == "daily":
        return f"每天 {t} {tz}"
    if f == "every_n_days":
        return f"每 {v['every_n_days']} 天 {t} {tz}（從設定當天起算）"
    return f"每週{WEEKDAYS[v['backup_weekday']]} {t} {tz}"


def stale_hours(v):
    f = v["backup_frequency"]
    return 36 if f == "daily" else (v["every_n_days"] * 24 + 12 if f == "every_n_days" else 7 * 24 + 12)


def cleanup_block(v):
    k = v["keep_remote"]
    prefix = re.sub(r"[^A-Za-z0-9_-]", "", v["assistant_name"])
    pattern = "^" + prefix + "-backup-" + chr(92) + "d{8}-" + chr(92) + "d{4}" + chr(92) + ".tar" + chr(92) + ".gz$"
    if v["approve_trash"]:
        return ("清理雲端舊備份（只有第 3 步已驗證成功，且使用者已核准「超過最新 %d 份的備份移到垃圾桶」）：列出該資料夾內所有檔案；"
                "只有檔名符合 %s 的才是候選；依檔名排序，保留最新 %d 份，其餘候選「移到垃圾桶」（可還原，不要永久刪除）。"
                "不符合命名規則的檔案與任何子資料夾一律不碰。" % (k, pattern, k))
    return ("雲端舊備份：使用者**沒有**核准自動清理。只列出資料夾內符合備份命名的檔案數；若超過 %d 份，在回報裡提醒使用者自行處理，"
            "你不要移動或刪除任何東西。" % k)


def folder_missing_block(v):
    name = v["folder_name"]
    if not v["create_folder_if_missing"]:
        return "找不到、或有兩個以上同名資料夾：停止並回報，不要自己建立或選一個。"
    return ("若 ~/workspace/memory_kit/cloud_folder_id.txt 存在，優先用裡面的 id。先用 id 查，再用名稱查。"
            "兩次查詢都必須是「成功回傳 0 筆」才算找不到（查詢本身出錯、逾時、沒權限都不算找不到，那種情況停止並回報原文）。"
            "確定找不到時：建立一個名稱完全等於 " + name + " 的資料夾（只建一個，建完再用名稱查一次，必須剛好 1 個），"
            "把新 id 寫進 ~/workspace/memory_kit/cloud_folder_id.txt，並在回報最上面標明「原資料夾不見，已重建，新 id …」。"
            "有兩個以上同名資料夾：停止並回報，不要建立或選一個。")


def folder_rule(v):
    return "不改名資料夾（只有在上述「確定找不到」時才可以建立一個）" if v["create_folder_if_missing"] else "不建立或改名資料夾"


def render_text(template, mapping):
    out = re.sub(r"\{([A-Z_]+)\}", lambda m: str(mapping[m.group(1)]) if m.group(1) in mapping else m.group(0), template)
    left = re.findall(r"\{[A-Z_]+\}", out)
    if left:
        raise Invalid(f"unresolved placeholders in template: {sorted(set(left))}")
    return out


def build(v, templates_dir):
    name = v["assistant_name"]
    mapping = {"ASSISTANT_NAME": name, "NAME_PREFIX": name, "SCHEDULE_TEXT": schedule_text(v), "TIMEZONE": v["timezone_name"],
               "REVIEW_SCHEDULE_TEXT": f"每週{WEEKDAYS[v['review_weekday']]} {v['review_time']} {v['timezone_name']}"}
    if v["cloud_enabled"]:
        mapping.update({"CLOUD_FOLDER_NAME": v["folder_name"], "CLOUD_FOLDER_ID": v["folder_id"], "CLEANUP_BLOCK": cleanup_block(v), "KEEP": v["keep_remote"],
                        "PROVIDER": v["provider"], "FOLDER_MISSING_BLOCK": folder_missing_block(v), "FOLDER_RULE": folder_rule(v)})
    tpl_daily = "cron_daily_backup.md" if v["cloud_enabled"] else "cron_daily_backup_local_only.md"
    daily = render_text(open(os.path.join(templates_dir, tpl_daily), encoding="utf-8").read(), mapping)
    weekly = render_text(open(os.path.join(templates_dir, "cron_weekly_review.md"), encoding="utf-8").read(), mapping)
    cfg = {"assistant_name": name, "utc_offset_hours": v["utc_offset_hours"], "keep_local": v["keep_local"], "backup_stale_hours": stale_hours(v)}
    if v["cloud_enabled"]:
        cfg["keep_remote"] = v["keep_remote"]
    return cfg, daily, weekly


def cmd_check(a):
    home = kc.expand_home(a.home)
    issues, info = [], {"home": home}
    info["python"] = sys.version.split()[0]
    if sys.version_info < (3, 8):
        issues.append("Python 3.8+ is required")
    info["home_exists"] = os.path.isdir(home)
    info["home_writable"] = os.access(home, os.W_OK) if info["home_exists"] else False
    if not info["home_writable"]:
        issues.append("home directory is missing or not writable")
    try:
        info["free_gb"] = round(shutil.disk_usage(home).free / 1e9, 1)
        if info["free_gb"] < 1:
            issues.append(f"only {info['free_gb']} GB free disk space")
    except OSError:
        info["free_gb"] = None
    files = {}
    for fn in ("SOUL.md", "IDENTITY.md", "USER.md", "AGENTS.md", "MEMORY.md", "TOOLS.md"):
        p = os.path.join(home, fn)
        files[fn] = len(kc.read_text(p)) if os.path.isfile(p) else None
    info["memory_files_chars"] = files
    for fn in ("MEMORY.md", "AGENTS.md"):
        if files[fn] is None:
            issues.append(f"{fn} not found in the home directory (the kit expects the standard layout; adjust config.json if yours differs)")
    cfgp = os.path.join(home, "workspace", "memory_kit", "config.json")
    info["first_run"] = not os.path.exists(cfgp)
    info["kit_scripts_present"] = all(os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), s))
                                      for s in ("make_backup.py", "memory_audit.py", "memory_archive.py", "restore_backup.py"))
    info["existing_backups"] = sorted(os.path.basename(p) for p in glob.glob(os.path.join(home, "workspace", "backup_out", "*-backup-*.tar.gz")))
    n = size = 0
    for inc in ("memory", "dreams", "workspace/goals", "workspace/custom-skills", "workspace/custom-connectors", "workspace/tools", "workspace/backups"):
        base = os.path.join(home, *inc.split("/"))
        for d, _dirs, fs in os.walk(base):
            for f in fs:
                n += 1
                try:
                    size += os.path.getsize(os.path.join(d, f))
                except OSError:
                    pass
            if n > 50000:
                break
    info["estimated_backup_files"], info["estimated_backup_mb"] = n, round(size / 1e6, 1)
    info["issues"], info["ready"] = issues, not issues
    return info


def cmd_render(a):
    home = kc.expand_home(a.home)
    with open(a.answers, encoding="utf-8") as f:
        v = validate(json.load(f))
    tdir = os.path.abspath(a.templates) if a.templates else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "templates")
    cfg, daily, weekly = build(v, tdir)
    kitdir = os.path.join(home, "workspace", "memory_kit")
    targets = {"config.json": json.dumps(cfg, ensure_ascii=False, indent=1) + "\n", "answers.json": json.dumps(v, ensure_ascii=False, indent=1) + "\n",
               "rendered/daily_backup_prompt.txt": daily, "rendered/weekly_review_prompt.txt": weekly}
    plan = {"mode": "apply" if a.apply else "dry-run", "backup_schedule": schedule_text(v),
            "review_schedule": f"每週{WEEKDAYS[v['review_weekday']]} {v['review_time']} {v['timezone_name']}",
            "cloud": (f"{v['provider']} / 資料夾 {v['folder_name']} (id {v['folder_id']}) / 保留 {v['keep_remote']} 份 / 垃圾桶清理："
                      f"{'已核准' if v['approve_trash'] else '未核准（只提醒）'} / 找不到資料夾時："
                      f"{'自動建立一個' if v['create_folder_if_missing'] else '停止並回報'}") if v["cloud_enabled"] else "不上傳雲端（只留本機）",
            "keep_local": v["keep_local"], "backup_stale_hours": stale_hours(v),
            "files": [os.path.relpath(os.path.join(kitdir, k), home).replace(os.sep, "/") for k in targets]}
    existing = [k for k in targets if os.path.exists(os.path.join(kitdir, k))]
    if a.apply:
        if existing and not a.force:
            raise Invalid(f"already exist (use --force to replace): {existing}")
        for k, text in targets.items():
            path = os.path.join(kitdir, *k.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if os.path.exists(path):
                shutil.copyfile(path, path + ".prev")
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        plan["written"] = True
    else:
        plan["would_overwrite"] = existing
    return plan


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    c = sp.add_parser("check"); c.add_argument("--home")
    d = sp.add_parser("defaults"); d.add_argument("--home"); d.add_argument("--name", default="muse")
    r = sp.add_parser("render"); r.add_argument("--answers", required=True); r.add_argument("--home"); r.add_argument("--apply", action="store_true")
    r.add_argument("--force", action="store_true"); r.add_argument("--templates")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        res = cmd_check(a) if a.cmd == "check" else (default_answers(a.name) if a.cmd == "defaults" else cmd_render(a))
    except Invalid as e:
        print(json.dumps({"invalid": str(e)}, ensure_ascii=False))
        sys.exit(2)
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
