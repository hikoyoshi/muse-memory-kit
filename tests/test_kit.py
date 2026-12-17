import hashlib, io, json, os, shutil, subprocess, sys, tarfile, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
S = os.path.join(os.path.dirname(HERE), "scripts")


def run(script, *args, home=None, now=None, expect=0):
    cmd = [sys.executable, os.path.join(S, script)]
    if script == "first_run_check.py":            # here --home belongs after the sub-command
        cmd += [args[0]] + (["--home", home] if home else [])
        args = args[1:]
    elif home and script not in ("restore_backup.py",):
        cmd += ["--home", home]
    if now and script not in ("restore_backup.py", "init_kit.py"):
        cmd += ["--now", now]
    cmd += list(args)
    p = subprocess.run(cmd, capture_output=True, timeout=120)
    out = p.stdout.decode("utf-8")
    if expect is not None and p.returncode != expect:
        raise AssertionError(f"{script} rc={p.returncode} expected {expect}\nSTDOUT:{out}\nSTDERR:{p.stderr.decode('utf-8', 'replace')}")
    try:
        return json.loads(out)
    except ValueError:
        return out


def w(path, text, nl="\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace("\n", nl))


def r(path):
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="kit_")

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def p(self, *parts):
        return os.path.join(self.home, *parts)


class TestInit(Base):
    def test_creates_then_idempotent_and_never_overwrites(self):
        a = run("init_kit.py", "--name", "luna", "--utc-offset", "9", home=self.home)
        self.assertIn("workspace/memory_kit/config.json", a["created"])
        self.assertTrue(os.path.isdir(self.p("memory", "archive", "raw")))
        cfg = json.loads(r(self.p("workspace", "memory_kit", "config.json")))
        self.assertEqual(cfg, {"assistant_name": "luna", "utc_offset_hours": 9})
        w(self.p("workspace", "memory_kit", "config.json"), '{"assistant_name": "edited"}\n')
        w(self.p("workspace", "tools", "backup_includes.txt"), "mine\n")
        b = run("init_kit.py", "--name", "other", home=self.home)
        self.assertEqual(b["created"], [])
        self.assertEqual(r(self.p("workspace", "memory_kit", "config.json")), '{"assistant_name": "edited"}\n')
        self.assertEqual(r(self.p("workspace", "tools", "backup_includes.txt")), "mine\n")

    def test_unknown_config_key_is_rejected(self):
        w(self.p("workspace", "memory_kit", "config.json"), '{"cap_memry_chars": 5}')
        p = subprocess.run([sys.executable, os.path.join(S, "memory_audit.py"), "--home", self.home], capture_output=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn(b"unknown keys", p.stderr)


class TestAudit(Base):
    def test_counts_characters_not_bytes_and_flags(self):
        w(self.p("workspace", "memory_kit", "config.json"), '{"cap_memory_chars": 4000, "cap_topic_chars": 100}')
        w(self.p("MEMORY.md"), "# M\n" + "- [永久] " + "字" * 3000 + "｜建立 2026-12-01｜確認 2026-12-01｜user\n")   # ~3000 chars, ~9000 bytes
        w(self.p("memory", "topics", "big.md"), "- [狀態] " + "x" * 200 + "\n")
        o = run("memory_audit.py", "--json", home=self.home, now="2026-12-17 09:00")
        f = {x["path"]: x for x in o["files"]}
        self.assertLess(f["MEMORY.md"]["chars"], 4000)
        self.assertGreater(f["MEMORY.md"]["bytes"], 8000)
        self.assertEqual([x["path"] for x in o["over_cap"]], ["memory/topics/big.md"])
        self.assertTrue(o["needs_action"])

    def test_pending_events_verify_untagged_and_daily(self):
        w(self.p("MEMORY.md"), "\n".join([
            "- [待答] 舊的問題 還沒回答｜建立 2026-11-20｜確認 2026-11-20｜x",      # 27 days -> overdue
            "- [待答] 新的問題｜建立 2026-12-10｜確認 2026-12-10｜x",               # 7 days -> fine
            "- [事件] 舊事件｜建立 2026-12-01｜確認 2026-12-01｜x",                 # 16 days -> due
            "- [狀態] 很久沒確認的狀態｜建立 2026-06-01｜確認 2026-06-01｜x",       # verify due
            "- [永久] 偏好不會過期｜建立 2026-01-01｜確認 2026-01-01｜x",
            "- 沒有標類別的舊條目",
        ]) + "\n")
        for d in ("2026-12-01", "2026-12-12", "2026-12-17"):
            w(self.p("memory", d + ".md"), "x" * 50)
        o = run("memory_audit.py", "--json", home=self.home, now="2026-12-17 09:00")
        self.assertEqual(len(o["pending_overdue"]), 1)
        self.assertTrue(o["pending_overdue"][0]["text"].startswith("- [待答] 舊的問題"))
        self.assertEqual(len(o["events_due"]), 1)
        self.assertEqual(len(o["verify_due"]), 1)
        self.assertEqual(o["untagged_entries"], 1)
        self.assertEqual(o["tag_counts"]["永久"], 1)
        self.assertEqual([x["path"] for x in o["daily_old"]], ["memory/2026-12-01.md"])   # 12-01 is 16 days old; 12-12 is 5
        self.assertEqual(o["daily_total_chars"], 150)

    def test_duplicates_across_files(self):
        fact = "- [狀態] 帳號 @someone 的追蹤人數為 15 位，每週更新一次"
        w(self.p("MEMORY.md"), fact + "｜建立 2026-12-01｜確認 2026-12-01｜a\n")
        w(self.p("memory", "topics", "t.md"), fact + "｜建立 2026-12-02｜確認 2026-12-02｜b\n")
        o = run("memory_audit.py", "--json", home=self.home, now="2026-12-17 09:00")
        self.assertEqual(len(o["duplicates"]), 1)
        self.assertEqual(len(o["duplicates"][0]["where"]), 2)

    def test_audit_is_read_only(self):
        w(self.p("MEMORY.md"), "- [永久] a\n")
        before = {n: sha(self.p(n)) for n in ("MEMORY.md",)}
        run("memory_audit.py", home=self.home)
        self.assertEqual(before, {n: sha(self.p(n)) for n in before})
        self.assertEqual(sorted(os.listdir(self.home)), ["MEMORY.md", "memory"] if os.path.isdir(self.p("memory")) else ["MEMORY.md"])


class TestArchiveLines(Base):
    SRC = ("# Topic\n\n## 現況\n- 現行規則 A 版本 v0.5.2 逐字保留\n- 一次性事件：2026-12-16 晚間例外，金額 1,234 元，連結 https://x.test/a/9?id=77\n"
           "- 另一條永久事實\n\n## 一次性例外（2026-12-16 晚間）\n- 例外內容 abc123def456\n- 第二行 98%\n\n## 其他\n- 其他內容\n")

    def setUp(self):
        super().setUp()
        self.f = self.p("memory", "topics", "t.md")
        w(self.f, self.SRC)

    def test_dry_run_changes_nothing(self):
        before = sha(self.f)
        o = run("memory_archive.py", "archive-lines", "--file", "memory/topics/t.md", "--prefix", "- 一次性事件：2026-12-16", home=self.home, now="2026-12-17 09:10")
        self.assertEqual(o["mode"], "dry-run")
        self.assertEqual(sha(self.f), before)
        self.assertFalse(os.path.exists(self.p("memory", "archive")))

    def test_apply_prefix_and_section(self):
        before_text, before_sha = r(self.f), sha(self.f)
        o = run("memory_archive.py", "archive-lines", "--file", "memory/topics/t.md", "--apply", "--reason", "過期",
                "--prefix", "- 一次性事件：2026-12-16", "--section", "## 一次性例外（2026-12-16 晚間）", home=self.home, now="2026-12-17 09:10")
        self.assertEqual(o["lines_moved"], 5)             # 1 prefix line + section heading, 2 body lines, 1 blank line
        self.assertEqual(o["tokens_missing"], 0)
        raw = self.p(*o["raw_copy"].split("/"))
        self.assertEqual(sha(raw), before_sha)                       # raw copy is byte-identical to the original
        self.assertEqual(r(raw), before_text)
        arch = r(self.p("memory", "archive", "2026-12.md"))
        for must in ("金額 1,234 元", "https://x.test/a/9?id=77", "abc123def456", "98%", "移出自 memory/topics/t.md（過期）"):
            self.assertIn(must, arch)
        now_text = r(self.f)
        self.assertNotIn("一次性事件", now_text)
        self.assertNotIn("abc123def456", now_text)
        self.assertIn("現行規則 A 版本 v0.5.2 逐字保留", now_text)  # untouched lines survive verbatim
        self.assertIn("## 其他\n- 其他內容\n", now_text)             # the next heading is not swallowed
        self.assertEqual(o["sha256_after"], sha(self.f))

    def test_ambiguous_missing_and_short_prefix_refused_nothing_changes(self):
        w(self.f, "- 重複的一行內容 ABCDEFGH\n- 重複的一行內容 ABCDEFGH 第二\n")
        before = sha(self.f)
        for pref in ("- 重複的一行內容 ABCDEFGH", "- 完全不存在的那一行字串", "- 短短短"):
            o = run("memory_archive.py", "archive-lines", "--file", "memory/topics/t.md", "--apply", "--prefix", pref, home=self.home, now="2026-12-17 09:10", expect=2)
            self.assertIn("refused", o)
        self.assertEqual(sha(self.f), before)
        self.assertFalse(os.path.exists(self.p("memory", "archive", "2026-12.md")))

    def test_raw_copy_never_overwritten_same_minute(self):
        for pref in ("- 現行規則 A 版本", "- 另一條永久事實"):
            run("memory_archive.py", "archive-lines", "--file", "memory/topics/t.md", "--apply", "--prefix", pref, home=self.home, now="2026-12-17 09:10")
        raws = sorted(os.listdir(self.p("memory", "archive", "raw")))
        self.assertEqual(len(raws), 2)
        self.assertEqual(raws[0], "t.md.20261217-0910")
        self.assertTrue(raws[1].endswith("-2"))

    def test_keeps_crlf_line_endings_and_archive_files_are_protected(self):
        w(self.f, self.SRC, nl="\r\n")
        run("memory_archive.py", "archive-lines", "--file", "memory/topics/t.md", "--apply", "--prefix", "- 另一條永久事實", home=self.home, now="2026-12-17 09:10")
        txt = r(self.f)
        self.assertNotIn("另一條永久事實", txt)
        self.assertEqual(txt.count("\n"), txt.count("\r\n"))
        o = run("memory_archive.py", "archive-lines", "--file", "memory/archive/2026-12.md", "--prefix", "## 2026-12-17 09:10", home=self.home, now="2026-12-17 09:10", expect=2)
        self.assertIn("archive", o["refused"])

    def test_outside_home_refused(self):
        o = run("memory_archive.py", "archive-lines", "--file", "../outside.md", "--prefix", "- something long enough", home=self.home, expect=2)
        self.assertIn("refused", o)


class TestArchiveDaily(Base):
    def setUp(self):
        super().setUp()
        self.f = self.p("memory", "2026-12-10.md")
        w(self.f, "# 2026-12-10\n- 事件 A：金額 5,000 元，版本 v0.2.0\n- 事件 B：id f0d1dd35\n")
        self.s = self.p("summary.md")

    def test_too_young_and_empty_summary_refused(self):
        w(self.s, "摘要")
        o = run("memory_archive.py", "archive-daily", "--file", "memory/2026-12-10.md", "--summary-file", self.s, home=self.home, now="2026-12-15 09:00", expect=2)
        self.assertIn("days old", o["refused"])
        w(self.s, "  \n")
        o = run("memory_archive.py", "archive-daily", "--file", "memory/2026-12-10.md", "--summary-file", self.s, home=self.home, now="2026-12-20 09:00", expect=2)
        self.assertIn("summary", o["refused"])
        self.assertTrue(os.path.exists(self.f))

    def test_apply_moves_original_byte_identical_and_appends_summary(self):
        w(self.s, "- 事件 A：5,000 元（v0.2.0）\n")
        before = sha(self.f)
        o = run("memory_archive.py", "archive-daily", "--file", "memory/2026-12-10.md", "--summary-file", self.s, "--apply", home=self.home, now="2026-12-20 09:00")
        self.assertFalse(os.path.exists(self.f))
        dest = self.p("memory", "archive", "daily", "2026-12-10.md")
        self.assertEqual(sha(dest), before)
        self.assertIn("5,000 元（v0.2.0）", r(self.p("memory", "archive", "2026-12.md")))
        self.assertGreaterEqual(o["tokens_not_in_summary"], 1)       # f0d1dd35 is only in the preserved original

    def test_destination_exists_refused_and_dry_run_default(self):
        w(self.s, "x")
        run("memory_archive.py", "archive-daily", "--file", "memory/2026-12-10.md", "--summary-file", self.s, home=self.home, now="2026-12-20 09:00")
        self.assertTrue(os.path.exists(self.f))                      # dry run left it in place
        w(self.p("memory", "archive", "daily", "2026-12-10.md"), "already here")
        o = run("memory_archive.py", "archive-daily", "--file", "memory/2026-12-10.md", "--summary-file", self.s, "--apply", home=self.home, now="2026-12-20 09:00", expect=2)
        self.assertIn("already exists", o["refused"])
        self.assertTrue(os.path.exists(self.f))

    def test_non_daily_name_refused(self):
        w(self.p("memory", "notes.md"), "x"); w(self.s, "x")
        o = run("memory_archive.py", "archive-daily", "--file", "memory/notes.md", "--summary-file", self.s, "--apply", home=self.home, now="2026-12-20 09:00", expect=2)
        self.assertIn("not a daily note", o["refused"])


class TestBackupAndRestore(Base):
    def setUp(self):
        super().setUp()
        w(self.p("SOUL.md"), "soul\n"); w(self.p("MEMORY.md"), "memory ✓\n")
        w(self.p("memory", "2026-12-16.md"), "daily\n")
        w(self.p("memory", "topics", "t.md"), "topic\n")
        w(self.p("memory", "leaky.md"), "token = abcdefghijklmnop1234567890\n")
        w(self.p("memory", "key.md"), "sk-" + "a" * 30 + "\n")
        w(self.p("memory", ".env"), "A=1\n")
        if os.name != "nt":                       # Windows cannot create names with a colon; that rule is exercised on Linux
            w(self.p("memory", "a:b.md"), "colon\n")
        w(self.p("workspace", "tools", "backup_includes.txt"), "extra/dir\n")
        w(self.p("extra", "dir", "f.txt"), "extra\n")
        w(self.p("workspace", "memory_kit", "config.json"), '{"assistant_name": "luna", "keep_local": 2}')

    def build(self, now):
        return run("make_backup.py", home=self.home, now=now)

    def test_contents_skips_manifest_log_and_naming(self):
        o = self.build("2026-12-17 00:00")
        self.assertEqual(o["file"], "luna-backup-20261217-0000.tar.gz")
        self.assertEqual(o["sha256"], sha(o["path"]))
        self.assertEqual(o["md5"], hashlib.md5(open(o["path"], "rb").read()).hexdigest())
        with tarfile.open(o["path"]) as tf:
            names = set(tf.getnames())
            manifest = tf.extractfile("MANIFEST.txt").read().decode()
        for ok in ("SOUL.md", "MEMORY.md", "memory/2026-12-16.md", "memory/topics/t.md", "extra/dir/f.txt", "RESTORE.md", "SKIPPED.txt", "MANIFEST.txt"):
            self.assertIn(ok, names)
        for bad in ("memory/leaky.md", "memory/key.md", "memory/.env", "memory/a:b.md"):
            self.assertNotIn(bad, names)
        self.assertEqual(len(manifest.splitlines()), len(names) - 1)
        self.assertEqual(len(o["skipped"]), 3 if os.name == "nt" else 4)
        self.assertNotIn("abcdefghijklmnop", json.dumps(o))       # the secret value is never echoed
        log = r(self.p("workspace", "backup_log.md"))
        self.assertIn("luna-backup-20261217-0000.tar.gz", log)

    def test_prune_keeps_n_only_matching_pattern_and_never_overwrites(self):
        out = self.p("workspace", "backup_out")
        os.makedirs(out, exist_ok=True)
        w(os.path.join(out, "notes.txt"), "keep me")
        w(os.path.join(out, "other-backup-20260101-0000.tar.gz"), "not ours")
        for t in ("2026-12-15 00:00", "2026-12-16 00:00", "2026-12-17 00:00"):
            o = self.build(t)
        left = sorted(os.listdir(out))
        self.assertEqual([n for n in left if n.startswith("luna-")], ["luna-backup-20261216-0000.tar.gz", "luna-backup-20261217-0000.tar.gz"])
        self.assertIn("notes.txt", left); self.assertIn("other-backup-20260101-0000.tar.gz", left)
        p = subprocess.run([sys.executable, os.path.join(S, "make_backup.py"), "--home", self.home, "--now", "2026-12-17 00:00"], capture_output=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn(b"refusing to overwrite", p.stderr)

    def test_verify_extract_compare(self):
        o = self.build("2026-12-17 00:00")
        v = run("restore_backup.py", "verify", o["path"])
        self.assertTrue(v["ok"])
        dest = self.p("restore_tmp")
        e = run("restore_backup.py", "extract", o["path"], "--to", dest)
        self.assertEqual(r(os.path.join(dest, "MEMORY.md")), "memory ✓\n")
        run("restore_backup.py", "extract", o["path"], "--to", dest, expect=2)           # not empty -> refused
        w(self.p("MEMORY.md"), "changed later\n")
        os.remove(self.p("SOUL.md"))
        w(self.p("memory", "new-since.md"), "new\n")
        c = run("restore_backup.py", "compare", o["path"], "--home", self.home)
        self.assertIn("SOUL.md", c["only_in_backup"])
        self.assertEqual([d["path"] for d in c["differs"]], ["MEMORY.md"])
        self.assertIn("memory/new-since.md", c["only_on_machine"])

    def test_verify_detects_tampering_and_unsafe_members(self):
        o = self.build("2026-12-17 00:00")
        bad = self.p("bad.tar.gz")
        with tarfile.open(o["path"]) as src, tarfile.open(bad, "w:gz") as dst:
            for m in src:
                data = src.extractfile(m).read()
                if m.name == "MEMORY.md":
                    data = b"TAMPERED\n"; m.size = len(data)
                dst.addfile(m, io.BytesIO(data))
            ti = tarfile.TarInfo("../evil.txt"); ti.size = 1
            dst.addfile(ti, io.BytesIO(b"x"))
        v = run("restore_backup.py", "verify", bad, expect=1)
        self.assertEqual(v["mismatch"], ["MEMORY.md"])
        self.assertTrue(any("unsafe" in p for p in v["problems"]))
        run("restore_backup.py", "extract", bad, "--to", self.p("nope"), expect=1)
        self.assertFalse(os.path.exists(self.p("nope")))

    def test_truncated_archive_is_rejected(self):
        o = self.build("2026-12-17 00:00")
        data = open(o["path"], "rb").read()
        cut = self.p("cut.tar.gz")
        open(cut, "wb").write(data[: len(data) - 20])
        v = run("restore_backup.py", "verify", cut, expect=1)
        self.assertFalse(v["ok"])


class TestAuditBackupFreshness(Base):
    def test_missing_fresh_and_stale_backup_log(self):
        w(self.p("MEMORY.md"), "- [永久] a" + chr(0xff1a) + "b\n")
        o = run("memory_audit.py", "--json", home=self.home, now="2026-12-17 09:00")
        self.assertIsNone(o["backup"]["last"]); self.assertTrue(o["backup"]["stale"]); self.assertTrue(o["needs_action"])
        w(self.p("workspace", "backup_log.md"), "2026-12-17 00:00｜x.tar.gz｜1｜1｜skipped 0｜本機完成\n2026-12-16 00:00｜old｜1｜1｜skipped 0｜本機完成\n")
        o = run("memory_audit.py", "--json", home=self.home, now="2026-12-17 09:00")
        self.assertEqual(o["backup"], {"last": "2026-12-17 00:00", "age_hours": 9.0, "stale": False})
        self.assertFalse(o["needs_action"])
        o = run("memory_audit.py", "--json", home=self.home, now="2026-12-18 14:00")        # 38 h later
        self.assertTrue(o["backup"]["stale"]); self.assertTrue(o["needs_action"])
        self.assertIn("超過期限", run("memory_audit.py", home=self.home, now="2026-12-18 14:00"))


class TestInProcessSafetyNets(Base):
    """Checks that cannot fire in normal runs, exercised by injecting a fault."""
    def setUp(self):
        super().setUp()
        sys.path.insert(0, S)
        import importlib, kit_common, memory_archive, make_backup
        self.kc, self.ma, self.mb = kit_common, memory_archive, make_backup
        self.cfg = kit_common.load_config(None, self.home)

    def tearDown(self):
        sys.path.remove(S)
        super().tearDown()

    def args(self, **kw):
        import argparse
        d = dict(file="memory/topics/t.md", prefix=["- 這一行會被搬走的內容 12345"], section=None, reason=None, apply=True)
        d.update(kw)
        return argparse.Namespace(**d)

    def test_unverifiable_archive_write_leaves_source_untouched(self):
        import datetime
        f = self.p("memory", "topics", "t.md")
        w(f, "- 這一行會被搬走的內容 12345\n- 留下\n")
        before = sha(f)
        orig = self.ma._append_archive
        self.ma._append_archive = lambda month_file, block: None          # simulate a write that silently did not happen
        try:
            with self.assertRaises(self.ma.Refuse) as cm:
                self.ma.cmd_lines(self.cfg, self.args(), datetime.datetime(2026, 12, 17, 9, 0))
        finally:
            self.ma._append_archive = orig
        self.assertIn("could not be verified", str(cm.exception))
        self.assertEqual(sha(f), before)

    def test_short_prefix_that_matches_exactly_one_line_is_still_refused(self):
        import datetime
        f = self.p("memory", "topics", "t.md")
        w(f, "- 短短短\n- 其他很長很長很長的一行內容\n")
        with self.assertRaises(self.ma.Refuse) as cm:
            self.ma.cmd_lines(self.cfg, self.args(prefix=["- 短短短"]), datetime.datetime(2026, 12, 17, 9, 0))
        self.assertIn("too short", str(cm.exception))

    def test_absolute_path_outside_home_is_refused(self):
        import datetime
        outside = tempfile.mkdtemp(prefix="outside_")
        try:
            f = os.path.join(outside, "x.md")
            w(f, "- 這一行會被搬走的內容 12345\n")
            with self.assertRaises(self.ma.Refuse) as cm:
                self.ma.cmd_lines(self.cfg, self.args(file=f), datetime.datetime(2026, 12, 17, 9, 0))
            self.assertIn("outside the home", str(cm.exception))
            self.assertIn("12345", r(f))
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_names_with_colon_or_backslash_are_skipped(self):
        """Cannot create such files on Windows, so feed collect() fake directory listings."""
        from unittest import mock
        os.makedirs(self.p("memory"), exist_ok=True)
        real_isfile = os.path.isfile
        for bad in ("a:b.md",) + (("a" + chr(92) + "b.md",) if os.sep == "/" else ()):   # on Windows the backslash is a path separator, so only Linux can test that name
            skipped = []
            with mock.patch("os.walk", return_value=[(self.p("memory"), [], [bad, "ok.md"])]), \
                 mock.patch("os.path.isfile", side_effect=lambda p: True if p.endswith((bad, "ok.md")) else real_isfile(p)), \
                 mock.patch.object(self.mb, "scan_file", return_value=None), \
                 mock.patch("os.path.relpath", side_effect=lambda p, start=None: "memory/" + (bad if p.endswith(bad) else "ok.md")), \
                 mock.patch("os.path.getsize", return_value=1):
                items = self.mb.collect(self.home, ["memory"], skipped)
            self.assertEqual([i[0] for i in items], ["memory/ok.md"], bad)
            self.assertTrue(any("unsafe file name" in why for _r, why in skipped), bad)


class TestFirstRun(Base):
    def answers(self, **over):
        a = json.loads(json.dumps(run("first_run_check.py", "defaults", "--name", "luna", home=self.home)))
        a["folder_id"] = "1AbCdEfGhIjKlMnOp"
        a.update(over)
        f = self.p("answers_input.json")
        w(f, json.dumps(a, ensure_ascii=False))
        return f

    def render(self, f, *extra, expect=0):
        return run("first_run_check.py", "render", "--answers", f, "--templates", os.path.join(os.path.dirname(S), "templates"), *extra, home=self.home, expect=expect)

    def test_defaults_are_the_reference_parameters(self):
        d = run("first_run_check.py", "defaults", "--name", "luna", home=self.home)
        self.assertEqual((d["backup_frequency"], d["backup_time"], d["timezone_name"], d["keep_local"], d["keep_remote"], d["approve_trash"]),
                         ("daily", "00:00", "Asia/Taipei", 3, 3, True))
        self.assertEqual((d["provider"], d["folder_name"], d["review_weekday"], d["review_time"]), ("Google Drive", "luna_backup", 7, "21:00"))

    def test_check_reports_environment_and_is_read_only(self):
        w(self.p("MEMORY.md"), "- [永久] a" + chr(0xff1a) + "b\n"); w(self.p("AGENTS.md"), "x")
        before = sorted(os.listdir(self.home))
        c = run("first_run_check.py", "check", home=self.home)
        self.assertTrue(c["ready"]); self.assertTrue(c["first_run"]); self.assertTrue(c["kit_scripts_present"])
        self.assertEqual(c["memory_files_chars"]["SOUL.md"], None)
        self.assertEqual(sorted(os.listdir(self.home)), before)
        os.remove(self.p("MEMORY.md"))
        c = run("first_run_check.py", "check", home=self.home)
        self.assertFalse(c["ready"]); self.assertTrue(any("MEMORY.md" in i for i in c["issues"]))
        c = run("first_run_check.py", "check", home=self.p("does-not-exist"))
        self.assertFalse(c["ready"])

    def test_dry_run_writes_nothing_then_apply_writes_everything_without_placeholders(self):
        f = self.answers()
        plan = self.render(f)
        self.assertEqual(plan["mode"], "dry-run")
        self.assertFalse(os.path.exists(self.p("workspace", "memory_kit", "config.json")))
        self.assertIn("每天 00:00 Asia/Taipei", plan["backup_schedule"])
        self.assertEqual(plan["backup_stale_hours"], 36)
        self.render(f, "--apply")
        kit = self.p("workspace", "memory_kit")
        cfg = json.loads(r(os.path.join(kit, "config.json")))
        self.assertEqual(cfg, {"assistant_name": "luna", "utc_offset_hours": 8, "keep_local": 3, "backup_stale_hours": 36, "keep_remote": 3})
        daily = r(os.path.join(kit, "rendered", "daily_backup_prompt.txt"))
        weekly = r(os.path.join(kit, "rendered", "weekly_review_prompt.txt"))
        import re
        self.assertEqual(re.findall(r"\{[A-Z_]+\}", daily + weekly), [])
        for must in ("每天 00:00 Asia/Taipei", "luna_backup", "1AbCdEfGhIjKlMnOp", "Google Drive", "保留最新 3 份", "^luna-backup-", "移到垃圾桶", "scripts/make_backup.py"):
            self.assertIn(must, daily)
        self.assertIn("每週日 21:00 Asia/Taipei", weekly)
        # the generated config is accepted by the other tools (no unknown keys)
        run("memory_audit.py", "--json", home=self.home, now="2026-12-17 09:00")

    def test_custom_weekly_every_n_days_and_stale_hours(self):
        f = self.answers(backup_frequency="weekly", backup_weekday=3, backup_time="23:30", keep_local=5, keep_remote=7, timezone_name="Asia/Tokyo", utc_offset_hours=9)
        p = self.render(f)
        self.assertEqual(p["backup_schedule"], "每週三 23:30 Asia/Tokyo"); self.assertEqual(p["backup_stale_hours"], 180)
        f = self.answers(backup_frequency="every_n_days", every_n_days=3)
        p = self.render(f)
        self.assertIn("每 3 天 00:00", p["backup_schedule"]); self.assertEqual(p["backup_stale_hours"], 84)

    def test_local_only_has_no_cloud_steps(self):
        f = self.answers(cloud_enabled=False)
        self.render(f, "--apply")
        daily = r(self.p("workspace", "memory_kit", "rendered", "daily_backup_prompt.txt"))
        self.assertIn("只備份在本機", daily); self.assertIn("restore_backup.py verify", daily)
        for banned in ("上傳到 ", "luna_backup", "md5", "垃圾桶（可還原，不要永久刪除）", "資料夾"):
            self.assertNotIn(banned, daily)
        self.assertNotIn("keep_remote", json.loads(r(self.p("workspace", "memory_kit", "config.json"))))

    def test_trash_not_approved_removes_cleanup_instructions(self):
        self.render(self.answers(approve_trash=False), "--apply")
        daily = r(self.p("workspace", "memory_kit", "rendered", "daily_backup_prompt.txt"))
        self.assertIn("沒有**核准自動清理", daily.replace("**沒有**", "沒有**"))
        self.assertNotIn("移到垃圾桶（可還原", daily)
        self.assertIn("你不要移動或刪除任何東西", daily)

    def test_invalid_answers_are_rejected_with_a_reason_and_write_nothing(self):
        bad = [
            (dict(folder_name="luna_backup "), "trailing"),
            (dict(folder_name=" luna_backup"), "trailing"),
            (dict(folder_name="a/b"), "slashes"),
            (dict(folder_id=""), "folder_id"),
            (dict(backup_time="24:00"), "backup_time"),
            (dict(backup_time="9:00"), "backup_time"),
            (dict(keep_local=0), "keep_local"),
            (dict(keep_remote=31), "keep_remote"),
            (dict(keep_local="3"), "keep_local"),
            (dict(backup_frequency="hourly"), "backup_frequency"),
            (dict(backup_frequency="every_n_days"), "every_n_days"),
            (dict(backup_frequency="weekly"), "backup_weekday"),
            (dict(assistant_name="lu na"), "assistant_name"),
            (dict(assistant_name="../x"), "assistant_name"),
            (dict(approve_trash="yes"), "approve_trash"),
            (dict(cloud_enabled="true"), "cloud_enabled"),
            (dict(utc_offset_hours=99), "utc_offset_hours"),
            (dict(review_time="25:00"), "review_time"),
            (dict(typo_key=1), "unknown answer keys"),
        ]
        for over, why in bad:
            o = self.render(self.answers(**over), "--apply", expect=2)
            self.assertIn(why, o["invalid"], over)
        self.assertFalse(os.path.exists(self.p("workspace", "memory_kit")))
        a = json.loads(r(self.answers()))
        del a["approve_trash"]
        w(self.p("answers_input.json"), json.dumps(a))
        self.assertIn("approve_trash", self.render(self.p("answers_input.json"), expect=2)["invalid"])   # must be answered explicitly

    def test_local_only_does_not_require_a_folder(self):
        f = self.answers(cloud_enabled=False, folder_id="", folder_name="")
        self.assertEqual(self.render(f)["cloud"], "不上傳雲端（只留本機）")

    def test_never_overwrites_without_force_and_keeps_prev(self):
        f = self.answers()
        self.render(f, "--apply")
        cfgp = self.p("workspace", "memory_kit", "config.json")
        before = r(cfgp)
        o = self.render(self.answers(keep_local=9), "--apply", expect=2)
        self.assertIn("already exist", o["invalid"]); self.assertEqual(r(cfgp), before)
        self.render(self.answers(keep_local=9), "--apply", "--force")
        self.assertEqual(json.loads(r(cfgp))["keep_local"], 9)
        self.assertEqual(r(cfgp + ".prev"), before)

    def test_template_with_unknown_placeholder_is_rejected(self):
        tdir = self.p("tpl"); shutil.copytree(os.path.join(os.path.dirname(S), "templates"), tdir)
        with open(os.path.join(tdir, "cron_weekly_review.md"), "a", encoding="utf-8") as f:
            f.write("{SOME_NEW_THING}"+chr(10))
        o = run("first_run_check.py", "render", "--answers", self.answers(), "--templates", tdir, home=self.home, expect=2)
        self.assertIn("unresolved placeholders", o["invalid"]); self.assertIn("SOME_NEW_THING", o["invalid"])
        self.assertFalse(os.path.exists(self.p("workspace", "memory_kit")))

    def test_missing_folder_is_created_by_default_with_safeguards(self):
        d = run("first_run_check.py", "defaults", "--name", "luna", home=self.home)
        self.assertTrue(d["create_folder_if_missing"])
        plan = self.render(self.answers())
        self.assertIn("找不到資料夾時：自動建立一個", plan["cloud"])
        self.render(self.answers(), "--apply")
        daily = r(self.p("workspace", "memory_kit", "rendered", "daily_backup_prompt.txt"))
        for must in ("cloud_folder_id.txt", "成功回傳 0 筆", "查詢本身出錯", "只建一個", "剛好 1 個", "原資料夾不見，已重建", "有兩個以上同名資料夾：停止並回報", "不改名資料夾"):
            self.assertIn(must, daily)
        self.assertNotIn("不要自己建立或選一個。先看", daily)

    def test_create_folder_can_be_switched_off(self):
        self.render(self.answers(create_folder_if_missing=False), "--apply")
        daily = r(self.p("workspace", "memory_kit", "rendered", "daily_backup_prompt.txt"))
        self.assertIn("找不到、或有兩個以上同名資料夾：停止並回報，不要自己建立或選一個。", daily)
        self.assertIn("不建立或改名資料夾", daily)
        self.assertNotIn("cloud_folder_id.txt", daily)
        self.assertIn("找不到資料夾時：停止並回報", self.render(self.answers(create_folder_if_missing=False))["cloud"])

    def test_create_folder_flag_must_be_boolean_and_is_optional(self):
        o = self.render(self.answers(create_folder_if_missing="yes"), expect=2)
        self.assertIn("create_folder_if_missing", o["invalid"])
        a = json.loads(r(self.answers()))
        del a["create_folder_if_missing"]
        w(self.p("answers_input.json"), json.dumps(a))
        self.assertIn("自動建立一個", self.render(self.p("answers_input.json"))["cloud"])      # absent = default on

    def test_local_only_ignores_the_folder_flag(self):
        self.render(self.answers(cloud_enabled=False, folder_id="", folder_name=""), "--apply")
        self.assertNotIn("cloud_folder_id", r(self.p("workspace", "memory_kit", "rendered", "daily_backup_prompt.txt")))


if __name__ == "__main__":
    unittest.main(verbosity=1)
