#!/usr/bin/env python3
"""init_kit.py — one-time, idempotent setup. Creates what is missing, NEVER overwrites or deletes anything.

Creates (only if absent): config.json, backup_includes.txt (comment-only template), memory/archive/{raw,daily}, backup_out/,
and copies nothing else. Run it from the folder where the kit's scripts live.
Usage: init_kit.py [--home ~] [--name <assistant name>] [--utc-offset 8]
Prints a JSON list of what it created and what already existed.
"""
import argparse, json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kit_common as kc

INCLUDES_TEMPLATE = """# Extra paths to include in the backup, relative to your home directory, one per line.
# Lines starting with # are comments. The default set (SOUL/IDENTITY/USER/AGENTS/MEMORY/TOOLS.md, memory/, dreams/,
# workspace/goals, custom-skills, custom-connectors, tools, memory_kit, backups, backup_staging) is always included.
# Example:
# workspace/your_files
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home"); ap.add_argument("--name", default=None); ap.add_argument("--utc-offset", type=float, default=None)
    a = ap.parse_args()
    home = kc.expand_home(a.home)
    cfg = kc.load_config(None, home)
    created, existed = [], []

    def ensure_dir(p):
        (existed if os.path.isdir(p) else created).append(kc.rel(cfg, p))
        os.makedirs(p, exist_ok=True)

    cfgdir = os.path.dirname(cfg["_config_path"])
    ensure_dir(cfgdir)
    if os.path.exists(cfg["_config_path"]):
        existed.append(kc.rel(cfg, cfg["_config_path"]))
    else:
        data = {}
        if a.name:
            data["assistant_name"] = a.name
        if a.utc_offset is not None:
            data["utc_offset_hours"] = int(a.utc_offset) if a.utc_offset == int(a.utc_offset) else a.utc_offset
        with open(cfg["_config_path"], "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.write("\n")
        created.append(kc.rel(cfg, cfg["_config_path"]))
    arch = kc.path_in(cfg, cfg["archive_dir"])
    for d in (arch, os.path.join(arch, "raw"), os.path.join(arch, "daily"), kc.path_in(cfg, cfg["backup_out"]),
              os.path.dirname(kc.path_in(cfg, cfg["include_file"])), kc.path_in(cfg, cfg["topics_dir"])):
        ensure_dir(d)
    inc = kc.path_in(cfg, cfg["include_file"])
    if os.path.exists(inc):
        existed.append(kc.rel(cfg, inc))
    else:
        with open(inc, "w", encoding="utf-8", newline="\n") as f:
            f.write(INCLUDES_TEMPLATE)
        created.append(kc.rel(cfg, inc))
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps({"home": home, "created": created, "already_existed": existed,
                      "next": "python3 memory_audit.py   # read-only baseline", "defaults": {k: v for k, v in kc.DEFAULTS.items()}}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
