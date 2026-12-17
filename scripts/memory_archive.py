#!/usr/bin/env python3
"""memory_archive.py — the MECHANICAL half of memory tidying. It never deletes anything.

Moving text out of a memory file means: copy the original to archive/raw/, append the exact text to the month file
archive/YYYY-MM.md, verify it is there (including every number/ID/URL token), and only then rewrite the source.
Deciding WHAT to move and writing summaries is the assistant's job; this tool only moves safely.

  archive-lines  --file F (--prefix "first chars of the entry" ... | --section "## Heading" ...) [--reason R] [--apply]
      Moves whole entries/sections out of F. Each --prefix must match exactly ONE line (>= 8 chars); each --section matches one
      heading and covers it up to the next heading of the same or higher level.
  archive-daily  --file memory/YYYY-MM-DD.md --summary-file S [--apply] [--force]
      Appends the summary S (written by the assistant; numbers/IDs copied verbatim) to archive/YYYY-MM.md and moves the whole
      original file to archive/daily/ (same bytes, sha256-checked). Refuses files newer than daily_keep_days unless --force.
Default is DRY RUN: prints the plan as JSON. Add --apply to execute. Common: --home ~  --config PATH  --now "YYYY-MM-DD HH:MM"
"""
import argparse, json, os, re, shutil, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kit_common as kc


class Refuse(Exception):
    pass


def _resolve(cfg, p, must_be_file=True):
    full = p if os.path.isabs(p) else os.path.join(cfg["_home"], *p.split("/"))
    full = os.path.abspath(full)
    home = cfg["_home"]
    if not (full == home or full.startswith(home + os.sep)):
        raise Refuse(f"{p}: outside the home directory")
    arch = kc.path_in(cfg, cfg["archive_dir"])
    if full.startswith(arch + os.sep):
        raise Refuse(f"{p}: files inside the archive are never edited")
    if os.path.islink(full):
        raise Refuse(f"{p}: symlink")
    if must_be_file and not os.path.isfile(full):
        raise Refuse(f"{p}: not a regular file")
    return full


def _unique_raw(raw_dir, base, now):
    stamp = now.strftime("%Y%m%d-%H%M")
    cand, i = os.path.join(raw_dir, f"{base}.{stamp}"), 1
    while os.path.exists(cand):
        i += 1
        cand = os.path.join(raw_dir, f"{base}.{stamp}-{i}")
    return cand


def _fence(text):
    f = "~~~"
    while re.search(r"^" + re.escape(f), text, re.M):
        f += "~"
    return f


def _append_archive(month_file, block):
    os.makedirs(os.path.dirname(month_file), exist_ok=True)
    prefix = ""
    if os.path.isfile(month_file):
        with open(month_file, "rb") as f:
            f.seek(0, 2)
            if f.tell():
                f.seek(-1, 2)
                if f.read(1) != b"\n":
                    prefix = "\n"
    with open(month_file, "a", encoding="utf-8", newline="") as f:
        f.write(prefix + block)


def plan_lines(text, prefixes, sections):
    lines = text.splitlines(keepends=True)
    idx = set()
    for p in prefixes:
        q = p.strip()
        if len(q) < 8:
            raise Refuse(f"prefix too short (need >= 8 chars): {p!r}")
        hits = [i for i, l in enumerate(lines) if l.lstrip().startswith(q)]
        if len(hits) != 1:
            raise Refuse(f"prefix must match exactly one line, got {len(hits)}: {p!r}")
        idx.add(hits[0])
    for h in sections:
        q = h.strip()
        m = re.match(r"^(#+)\s", q)
        if not m:
            raise Refuse(f"--section must start with '#': {h!r}")
        level = len(m.group(1))
        hits = [i for i, l in enumerate(lines) if l.lstrip().startswith(q)]
        if len(hits) != 1:
            raise Refuse(f"section heading must match exactly one line, got {len(hits)}: {h!r}")
        start, end = hits[0], len(lines)
        for j in range(start + 1, len(lines)):
            mm = re.match(r"^(#+)\s", lines[j])
            if mm and len(mm.group(1)) <= level:
                end = j
                break
        idx.update(range(start, end))
    if not idx:
        raise Refuse("nothing selected (give --prefix and/or --section)")
    removed = "".join(lines[i] for i in sorted(idx))
    kept = "".join(l for i, l in enumerate(lines) if i not in idx)
    if removed and not removed.endswith("\n"):
        removed += "\n"
    return removed, kept, len(idx)


def cmd_lines(cfg, a, now):
    path = _resolve(cfg, a.file)
    text = kc.read_text(path)
    sha0, _ = kc.sha256_file(path)
    removed, kept, n = plan_lines(text, a.prefix or [], a.section or [])
    r = kc.rel(cfg, path)
    res = {"mode": "apply" if a.apply else "dry-run", "file": r, "lines_moved": n, "chars_before": len(text), "chars_after": len(kept),
           "chars_moved": len(removed), "moved_preview": [l.strip()[:40] for l in removed.splitlines() if l.strip()][:30]}
    if not a.apply:
        return res
    arch = kc.path_in(cfg, cfg["archive_dir"])
    raw = _unique_raw(os.path.join(arch, "raw"), os.path.basename(path), now)
    os.makedirs(os.path.dirname(raw), exist_ok=True)
    shutil.copyfile(path, raw)
    if kc.sha256_file(raw)[0] != sha0:
        raise Refuse("raw copy does not match the source; nothing was changed")
    month = os.path.join(arch, now.strftime("%Y-%m") + ".md")
    reason = a.reason or "整理"
    fence = _fence(removed)
    block = f"\n## {now.strftime('%Y-%m-%d %H:%M')} 移出自 {r}（{reason}）\n\n{fence}text\n{removed}{fence}\n"
    _append_archive(month, block)
    arch_text = kc.read_text(month) if os.path.isfile(month) else ""
    if removed not in arch_text:
        raise Refuse("archive append could not be verified; source left unchanged")
    missing = [t for t in kc.number_tokens(removed) if t not in arch_text]
    if missing:
        raise Refuse(f"{len(missing)} number/ID tokens missing in archive; source left unchanged")
    if kc.sha256_file(path)[0] != sha0:
        raise Refuse("source changed while working (someone else wrote it); archive block was added, source left unchanged")
    kc.write_text_atomic(path, kept)
    sha1, b1 = kc.sha256_file(path)
    res.update({"raw_copy": kc.rel(cfg, raw), "raw_sha256": kc.sha256_file(raw)[0], "sha256_before": sha0, "sha256_after": sha1,
                "archive_file": kc.rel(cfg, month), "tokens_checked": len(kc.number_tokens(removed)), "tokens_missing": 0})
    return res


def cmd_daily(cfg, a, now):
    path = _resolve(cfg, a.file)
    name = os.path.basename(path)
    m = kc.RE_DAILY.match(name)
    if not m or os.path.dirname(path) != os.path.abspath(kc.path_in(cfg, cfg["daily_dir"])):
        raise Refuse(f"{a.file}: not a daily note ({cfg['daily_dir']}/YYYY-MM-DD.md)")
    import datetime
    d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    age = (now.date() - d).days
    if age <= cfg["daily_keep_days"] and not a.force:
        raise Refuse(f"{name} is only {age} days old (keep {cfg['daily_keep_days']}); use --force to override")
    summary = kc.read_text(os.path.abspath(a.summary_file)) if a.summary_file else ""
    if not summary.strip():
        raise Refuse("--summary-file is missing or empty")
    original = kc.read_text(path)
    sha0, size0 = kc.sha256_file(path)
    orig_tokens = set(kc.number_tokens(original))
    lost = sorted(t for t in orig_tokens if t not in summary)
    arch = kc.path_in(cfg, cfg["archive_dir"])
    dest = os.path.join(arch, "daily", name)
    res = {"mode": "apply" if a.apply else "dry-run", "file": kc.rel(cfg, path), "age_days": age, "chars": len(original),
           "summary_chars": len(summary), "destination": kc.rel(cfg, dest), "tokens_in_original": len(orig_tokens),
           "tokens_not_in_summary": len(lost), "note": "the full original is kept in archive/daily/, so tokens missing from the summary are not lost"}
    if os.path.exists(dest):
        raise Refuse(f"{kc.rel(cfg, dest)} already exists; refusing to overwrite")
    if not a.apply:
        return res
    month = os.path.join(arch, f"{m.group(1)}-{m.group(2)}.md")
    body = summary if summary.endswith("\n") else summary + "\n"
    _append_archive(month, f"\n## {d.isoformat()} 每日檔摘要（原檔：{kc.rel(cfg, dest)}）\n\n{body}")
    if body not in (kc.read_text(month) if os.path.isfile(month) else ""):
        raise Refuse("archive append could not be verified; original left in place")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if kc.sha256_file(path)[0] != sha0:
        raise Refuse("daily note changed while working; original left in place")
    os.replace(path, dest)
    sha1, size1 = kc.sha256_file(dest)
    if (sha1, size1) != (sha0, size0):
        raise Refuse("moved file differs from the original (should be impossible); check archive/daily")
    res.update({"sha256": sha1, "bytes": size1, "archive_file": kc.rel(cfg, month), "original_removed_from_place": not os.path.exists(path)})
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home"); ap.add_argument("--config"); ap.add_argument("--now")
    sp = ap.add_subparsers(dest="cmd", required=True)
    l = sp.add_parser("archive-lines")
    l.add_argument("--file", required=True); l.add_argument("--prefix", action="append"); l.add_argument("--section", action="append")
    l.add_argument("--reason"); l.add_argument("--apply", action="store_true")
    d = sp.add_parser("archive-daily")
    d.add_argument("--file", required=True); d.add_argument("--summary-file"); d.add_argument("--apply", action="store_true"); d.add_argument("--force", action="store_true")
    a = ap.parse_args()
    cfg = kc.load_config(a.config, a.home)
    now = kc.now_local(cfg, a.now)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        res = (cmd_lines if a.cmd == "archive-lines" else cmd_daily)(cfg, a, now)
    except Refuse as e:
        print(json.dumps({"refused": str(e)}, ensure_ascii=False))
        sys.exit(2)
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
