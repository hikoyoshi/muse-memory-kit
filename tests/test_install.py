import json, os, shutil, subprocess, sys, tempfile, unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def copy_repo(dst):
    shutil.copytree(REPO, dst, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.prev"))


def run(src, *args, expect=0):
    p = subprocess.run([sys.executable, os.path.join(src, "install.py"), *args], capture_output=True, timeout=120)
    out = p.stdout.decode("utf-8")
    if p.returncode != expect:
        raise AssertionError(f"rc={p.returncode} expected {expect}\n{out}\n{p.stderr.decode('utf-8', 'replace')}")
    return json.loads(out)


class TestInstall(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="inst_")
        self.src = os.path.join(self.tmp, "download")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        copy_repo(self.src)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def kit(self, *p):
        return os.path.join(self.home, "workspace", "tools", "memory_kit", *p)

    def test_dry_run_writes_nothing(self):
        r = run(self.src, "--home", self.home)
        self.assertEqual(r["mode"], "dry-run")
        self.assertGreater(r["to_create"], 10)
        self.assertEqual(os.listdir(self.home), [])

    def test_apply_installs_verified_and_excludes_tests(self):
        r = run(self.src, "--home", self.home, "--apply")
        self.assertEqual(r["installed_and_verified"], r["to_create"])
        for f in ("scripts/first_run_check.py", "scripts/make_backup.py", "templates/first_run_dialog.md", "SKILL.md", "KIT_MANIFEST.sha256"):
            self.assertTrue(os.path.isfile(self.kit(*f.split("/"))), f)
        self.assertFalse(os.path.exists(self.kit("tests")))
        self.assertTrue(os.path.isfile(os.path.join(self.home, "workspace", "custom-skills", "memory-and-backup", "SKILL.md")))
        # nothing outside the two install locations is touched
        self.assertEqual(sorted(os.listdir(os.path.join(self.home, "workspace"))), ["custom-skills", "tools"])

    def test_second_run_is_a_no_op(self):
        run(self.src, "--home", self.home, "--apply")
        r = run(self.src, "--home", self.home, "--apply")
        self.assertEqual((r["to_create"], r["conflicts"]), (0, []))

    def test_tampered_download_is_refused_before_anything_is_written(self):
        with open(os.path.join(self.src, "scripts", "make_backup.py"), "a", encoding="utf-8") as f:
            f.write("\n# injected\n")
        r = run(self.src, "--home", self.home, "--apply", expect=2)
        self.assertIn("KIT_MANIFEST", r["refused"])
        self.assertEqual(os.listdir(self.home), [])

    def test_missing_manifest_is_refused(self):
        os.remove(os.path.join(self.src, "KIT_MANIFEST.sha256"))
        self.assertIn("MANIFEST", run(self.src, "--home", self.home, expect=2)["refused"])

    def test_conflict_blocks_everything_unless_force_then_keeps_prev(self):
        run(self.src, "--home", self.home, "--apply")
        mine = self.kit("templates", "first_run_dialog.md")
        with open(mine, "w", encoding="utf-8") as f:
            f.write("my local edit")
        os.remove(self.kit("scripts", "init_kit.py"))                # a missing file must NOT be installed while a conflict exists
        r = run(self.src, "--home", self.home, "--apply", expect=2)
        self.assertIn("already exist", r["refused"])
        self.assertFalse(os.path.exists(self.kit("scripts", "init_kit.py")))
        self.assertEqual(open(mine, encoding="utf-8").read(), "my local edit")
        run(self.src, "--home", self.home, "--apply", "--force")
        self.assertEqual(open(mine + ".prev", encoding="utf-8").read(), "my local edit")
        self.assertTrue(os.path.isfile(self.kit("scripts", "init_kit.py")))

    def test_never_touches_user_data(self):
        for rel, text in (("MEMORY.md", "m"), ("workspace/memory_kit/config.json", "{}"), ("workspace/backup_out/x.tar.gz", "b"), ("memory/archive/2026-12.md", "a")):
            p = os.path.join(self.home, *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write(text)
        run(self.src, "--home", self.home, "--apply")
        for rel, text in (("MEMORY.md", "m"), ("workspace/memory_kit/config.json", "{}"), ("workspace/backup_out/x.tar.gz", "b"), ("memory/archive/2026-12.md", "a")):
            self.assertEqual(open(os.path.join(self.home, *rel.split("/"))).read(), text)

    def test_no_skill_and_custom_skill_dir(self):
        run(self.src, "--home", self.home, "--apply", "--no-skill")
        self.assertFalse(os.path.exists(os.path.join(self.home, "workspace", "custom-skills")))
        alt = os.path.join(self.tmp, "skills")
        run(self.src, "--home", self.home, "--apply", "--skill-dir", alt)
        self.assertTrue(os.path.isfile(os.path.join(alt, "SKILL.md")))

    def test_installed_kit_works_end_to_end(self):
        run(self.src, "--home", self.home, "--apply")
        p = subprocess.run([sys.executable, self.kit("scripts", "first_run_check.py"), "check", "--home", self.home], capture_output=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(json.loads(p.stdout.decode("utf-8"))["kit_scripts_present"])

    def _rewrite_manifest(self, edit):
        mf = os.path.join(self.src, "KIT_MANIFEST.sha256")
        lines = open(mf, encoding="utf-8").read().splitlines()
        lines = edit(lines)
        with open(mf, "w", encoding="utf-8", newline="") as f:
            f.write("".join(l + chr(10) for l in lines))

    def test_wrong_size_in_manifest_is_refused_even_if_hash_matches(self):
        def edit(lines):
            d, size, rel = lines[0].split("  ", 2)
            lines[0] = f"{d}  {int(size) + 1}  {rel}"
            return lines
        self._rewrite_manifest(edit)
        self.assertIn("KIT_MANIFEST", run(self.src, "--home", self.home, expect=2)["refused"])

    def test_manifest_entry_pointing_outside_the_download_is_refused(self):
        import hashlib
        outside = os.path.join(self.tmp, "outside.txt")
        with open(outside, "wb") as f:
            f.write(b"outside")
        entry = f"{hashlib.sha256(b'outside').hexdigest()}  7  ../outside.txt"
        self._rewrite_manifest(lambda lines: lines + [entry])
        self.assertIn("KIT_MANIFEST", run(self.src, "--home", self.home, expect=2)["refused"])

    def test_corrupted_copy_is_detected_after_install(self):
        """In-process: make the copy step corrupt the bytes and check the post-install hash check refuses."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("install_mod", os.path.join(self.src, "install.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        real = shutil.copyfile

        def corrupting(a, b, *args, **kw):
            real(a, b, *args, **kw)
            if b.endswith("make_backup.py.install-tmp"):
                with open(b, "ab") as f:
                    f.write(b"corrupt")
            return b

        import io, contextlib

        class Buf(io.StringIO):
            def reconfigure(self, **kw):
                pass

        old_argv, buf = sys.argv, Buf()
        sys.argv = ["install.py", "--home", self.home, "--apply"]
        shutil.copyfile = corrupting
        try:
            with contextlib.redirect_stdout(buf), self.assertRaises(SystemExit) as cm:
                mod.main()
        finally:
            shutil.copyfile = real
            sys.argv = old_argv
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("post-install hash check failed", buf.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=1)
