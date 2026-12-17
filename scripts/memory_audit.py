#!/usr/bin/env python3
"""memory_audit.py — READ-ONLY health check of the assistant's memory files. Never modifies anything.

Reports:
  * character counts (not bytes) of MEMORY.md and every memory/topics/*.md against the configured caps
  * entries per category tag ([永久] [狀態] [時效] [待答] [事件]) and untagged entries
  * [待答] entries older than pending_days, [事件] entries older than event_days, entries not confirmed for verify_days
  * daily notes (memory/YYYY-MM-DD.md) older than daily_keep_days
  * the same fact written in more than one file (normalised line match)
Usage:  memory_audit.py [--home ~] [--config PATH] [--now "YYYY-MM-DD HH:MM"] [--json]
Entry format it understands:  - [類別] 內容｜建立 YYYY-MM-DD｜確認 YYYY-MM-DD｜來源
Exit code is always 0 (check "needs_action" in the output).
"""
import argparse, datetime, glob, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kit_common as kc


def _date(s):
    return datetime.datetime.strptime(s, "%Y-%m-%d").date()


def _norm(line):
    t = kc.RE_TAG.sub("", line.strip())
    t = re.sub(r"^-\s*", "", t)
    t = t.split("｜")[0]
    return re.sub(r"\s+", " ", t).strip().lower()


def audit(cfg, now):
    home, today = cfg["_home"], now.date()
    out = {"generated": now.strftime("%Y-%m-%d %H:%M"), "files": [], "over_cap": [], "near_cap": [], "pending_overdue": [],
           "events_due": [], "verify_due": [], "untagged_entries": 0, "tag_counts": {t: 0 for t in kc.TAGS},
           "daily_old": [], "daily_total_chars": 0, "duplicates": [], "backup": {"last": None, "age_hours": None, "stale": True}}
    targets = []
    mem = kc.path_in(cfg, cfg["memory_file"])
    if os.path.isfile(mem):
        targets.append((mem, cfg["cap_memory_chars"]))
    for p in sorted(glob.glob(os.path.join(kc.path_in(cfg, cfg["topics_dir"]), "*.md"))):
        targets.append((p, cfg["cap_topic_chars"]))
    seen = {}
    for path, cap in targets:
        text = kc.read_text(path)
        r = kc.rel(cfg, path)
        chars = len(text)
        out["files"].append({"path": r, "chars": chars, "cap": cap, "bytes": len(text.encode("utf-8"))})
        if chars > cap:
            out["over_cap"].append({"path": r, "chars": chars, "cap": cap, "over_by": chars - cap})
        elif chars >= cap * 0.9:
            out["near_cap"].append({"path": r, "chars": chars, "cap": cap})
        for no, line in enumerate(text.splitlines(), 1):
            if not re.match(r"^\s*-\s+", line):
                continue
            m = kc.RE_TAG.match(line)
            snippet = re.sub(r"\s+", " ", line.strip())[:40]
            if not m:
                out["untagged_entries"] += 1
            else:
                tag = m.group(1)
                out["tag_counts"][tag] += 1
                c, v = kc.RE_CREATED.search(line), kc.RE_CONFIRMED.search(line)
                try:
                    created = _date(c.group(1)) if c else None
                    confirmed = _date(v.group(1)) if v else None
                except ValueError:
                    created = confirmed = None
                item = {"path": r, "line": no, "text": snippet, "tag": tag}
                if tag == "待答" and created and (today - created).days > cfg["pending_days"]:
                    out["pending_overdue"].append(dict(item, age_days=(today - created).days))
                if tag == "事件" and created and (today - created).days > cfg["event_days"]:
                    out["events_due"].append(dict(item, age_days=(today - created).days))
                last = confirmed or created
                if tag in ("狀態", "時效") and last and (today - last).days > cfg["verify_days"]:
                    out["verify_due"].append(dict(item, age_days=(today - last).days))
            n = _norm(line)
            if len(n) >= 30:
                seen.setdefault(n, []).append((r, no))
    for n, locs in seen.items():
        if len({p for p, _ in locs}) >= 2:
            out["duplicates"].append({"text": n[:40], "where": [f"{p}:{no}" for p, no in locs]})
    daily_dir = kc.path_in(cfg, cfg["daily_dir"])
    if os.path.isdir(daily_dir):
        for fn in sorted(os.listdir(daily_dir)):
            m = kc.RE_DAILY.match(fn)
            full = os.path.join(daily_dir, fn)
            if not m or not os.path.isfile(full):
                continue
            chars = len(kc.read_text(full))
            out["daily_total_chars"] += chars
            try:
                d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                continue
            if (today - d).days > cfg["daily_keep_days"]:
                out["daily_old"].append({"path": kc.rel(cfg, full), "chars": chars, "age_days": (today - d).days})
    log = kc.path_in(cfg, cfg["log_file"])
    if os.path.isfile(log):
        stamps = [m.group(1) for m in (re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2})｜", l) for l in kc.read_text(log).splitlines()) if m]
        if stamps:
            last = datetime.datetime.strptime(max(stamps), "%Y-%m-%d %H:%M")
            age = (now - last).total_seconds() / 3600
            out["backup"] = {"last": max(stamps), "age_hours": round(age, 1), "stale": age > cfg["backup_stale_hours"]}
    out["needs_action"] = bool(out["backup"]["stale"] or out["over_cap"] or out["pending_overdue"] or out["events_due"] or out["daily_old"] or out["duplicates"])
    return out


def render(o):
    L = [f"記憶健檢（{o['generated']}）｜需要處理：{'是' if o['needs_action'] else '否'}", ""]
    L.append("檔案字元數（上限）：")
    for f in o["files"]:
        flag = " ← 超標" if f["chars"] > f["cap"] else (" ← 接近上限" if f["chars"] >= f["cap"] * 0.9 else "")
        L.append(f"  {f['path']}: {f['chars']:,} / {f['cap']:,}{flag}")
    L.append(f"條目類別：{o['tag_counts']}；未標類別：{o['untagged_entries']}")
    for key, title in (("pending_overdue", "待答超過期限"), ("events_due", "事件已超過保留天數"), ("verify_due", "久未確認（需人工複核）")):
        if o[key]:
            L.append(f"{title}：")
            L += [f"  {i['path']}:{i['line']} 〔{i['tag']}〕{i['text']}（{i['age_days']} 天）" for i in o[key]]
    if o["daily_old"]:
        L.append("超過保留天數的每日檔：")
        L += [f"  {d['path']}（{d['chars']:,} 字元，{d['age_days']} 天前）" for d in o["daily_old"]]
    L.append(f"每日檔總量：{o['daily_total_chars']:,} 字元")
    b = o["backup"]
    L.append("備份：沒有任何紀錄（backup_log.md 不存在或沒有備份行）" if b["last"] is None else
             f"備份：最後紀錄 {b['last']}（{b['age_hours']} 小時前）{' ← 超過期限，請使用者確認備份有在跑' if b['stale'] else ''}")
    if o["duplicates"]:
        L.append("跨檔重複：")
        L += [f"  {d['text']}… ← {', '.join(d['where'])}" for d in o["duplicates"]]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home"); ap.add_argument("--config"); ap.add_argument("--now"); ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    cfg = kc.load_config(a.config, a.home)
    o = audit(cfg, kc.now_local(cfg, a.now))
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(o, ensure_ascii=False, indent=1) if a.json else render(o))


if __name__ == "__main__":
    main()
