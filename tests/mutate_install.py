"""Mutation check for install.py: break one rule at a time in a COPY of the repo and make sure tests/test_install.py notices.
The copy's KIT_MANIFEST.sha256 is regenerated after each mutation, otherwise every mutation would be 'killed' for the trivial
reason that install.py no longer matches its own manifest. Run: python3 tests/mutate_install.py"""
import hashlib, os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)

MUTATIONS = [
    ("skip manifest verification", "        n = verify_source()", "        n = 0"),
    ("overwrite conflicts without --force", "        if conflicts and not a.force:", "        if False:"),
    ("never verify after install", "            if wrong:", "            if False:"),
    ("accept path traversal in manifest", 'if ".." in rel.split("/") or ', "if "),
    ("install tests dir too", 'INSTALL_DIRS = ("scripts", "templates")', 'INSTALL_DIRS = ("scripts", "templates", "tests")'),
    ("skip .prev backup", '                    shutil.copyfile(dst, dst + ".prev")', "                    pass"),
    ("apply by default", 'ap.add_argument("--apply", action="store_true")', 'ap.add_argument("--apply", action="store_true", default=True)'),
    ("dry run still writes", "        if a.apply:\n            for src, dst, rel in jobs:", "        if True:\n            for src, dst, rel in jobs:"),
    ("ignore the size column", " or os.path.getsize(p) != int(size)", ""),
]


def rewrite_manifest(root):
    lines = []
    for dp, dirs, fs in os.walk(root):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for fn in fs:
            full = os.path.join(dp, fn)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if rel != "KIT_MANIFEST.sha256":
                lines.append(f"{hashlib.sha256(open(full, 'rb').read()).hexdigest()}  {os.path.getsize(full)}  {rel}\n")
    with open(os.path.join(root, "KIT_MANIFEST.sha256"), "w", newline="\n") as f:
        f.write("".join(sorted(lines, key=lambda l: l.split("  ", 2)[2])))


def run_tests(root):
    r = subprocess.run([sys.executable, os.path.join(root, "tests", "test_install.py")], capture_output=True, timeout=300,
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    return r.returncode


def main():
    tmp = tempfile.mkdtemp(prefix="mutinst_")
    try:
        base = os.path.join(tmp, "base")
        shutil.copytree(REPO, base, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        rewrite_manifest(base)
        if run_tests(base) != 0:
            print("BASELINE FAILS: the harness itself is broken")
            sys.exit(2)
        survivors = []
        for i, (why, old, new) in enumerate(MUTATIONS, 1):
            d = os.path.join(tmp, f"m{i}")
            shutil.copytree(base, d)
            p = os.path.join(d, "install.py")
            s = open(p, encoding="utf-8", newline="").read()
            if s.count(old) != 1:
                print(f"[{i:02}] SETUP-ERROR ({s.count(old)} matches) {why}")
                survivors.append(why + " (setup)")
                continue
            open(p, "w", encoding="utf-8", newline="").write(s.replace(old, new))
            rewrite_manifest(d)
            killed = run_tests(d) != 0
            print(f"[{i:02}] {'KILLED  ' if killed else 'SURVIVED'} {why}")
            if not killed:
                survivors.append(why)
        print("SURVIVORS:", survivors)
        sys.exit(1 if survivors else 0)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
