"""kit_common.py — shared helpers for the Muse memory & backup kit (stdlib only, Python 3.8+).

Config file (JSON, optional): <home>/workspace/memory_kit/config.json  (or --config / env MEMORY_KIT_CONFIG).
Every key is optional; missing keys fall back to DEFAULTS.
"""
import datetime, hashlib, json, os, re

DEFAULTS = {
    "assistant_name": "muse",          # used in backup file names: <name>-backup-YYYYMMDD-HHMM.tar.gz
    "utc_offset_hours": 8,             # local time zone of the user (Asia/Taipei = 8)
    "memory_file": "MEMORY.md",
    "topics_dir": "memory/topics",
    "daily_dir": "memory",             # daily notes: <daily_dir>/YYYY-MM-DD.md
    "archive_dir": "memory/archive",
    "cap_memory_chars": 12000,         # MEMORY.md upper limit, in characters (NOT bytes)
    "cap_topic_chars": 6000,           # each memory/topics/*.md
    "daily_keep_days": 7,              # daily notes older than this are archived
    "pending_days": 14,                # [待答] entries older than this are moved out
    "event_days": 7,                   # [事件] entries older than this go to the monthly summary
    "verify_days": 90,                 # entries not re-confirmed for this long are listed for review
    "backup_out": "workspace/backup_out",
    "keep_local": 3,                   # local archives kept by make_backup.py
    "backup_stale_hours": 36,          # the weekly review flags a backup log older than this
    "keep_remote": 3,                  # cloud copies kept (done by the assistant, see templates/cron_daily_backup.md)
    "log_file": "workspace/backup_log.md",
    "include_file": "workspace/tools/backup_includes.txt",
}
TAGS = ("永久", "狀態", "時效", "待答", "事件")
RE_TAG = re.compile(r"^\s*-\s*\[(" + "|".join(TAGS) + r")\]\s*")
RE_CREATED = re.compile(r"建立\s*(\d{4}-\d{2}-\d{2})")
RE_CONFIRMED = re.compile(r"確認\s*(\d{4}-\d{2}-\d{2})")
RE_DAILY = re.compile(r"^(\d{4})-(\d{2})-(\d{2})\.md$")


def expand_home(h):
    return os.path.abspath(os.path.expanduser(h or "~"))


def load_config(config_path=None, home=None):
    home = expand_home(home)
    path = config_path or os.environ.get("MEMORY_KIT_CONFIG") or os.path.join(home, "workspace", "memory_kit", "config.json")
    cfg = dict(DEFAULTS)
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            user = json.load(f)
        unknown = sorted(set(user) - set(DEFAULTS))
        if unknown:
            raise SystemExit(f"config.json has unknown keys: {unknown}")
        cfg.update(user)
    cfg["_home"] = home
    cfg["_config_path"] = path
    return cfg


def now_local(cfg, override=None):
    """Naive datetime in the user's local time. override: 'YYYY-MM-DD HH:MM' (tests / dry runs)."""
    if override:
        return datetime.datetime.strptime(override, "%Y-%m-%d %H:%M")
    tz = datetime.timezone(datetime.timedelta(hours=cfg["utc_offset_hours"]))
    return datetime.datetime.now(tz).replace(tzinfo=None)


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha256_file(path):
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as f:
        while True:
            c = f.read(1024 * 1024)
            if not c:
                return h.hexdigest(), n
            h.update(c)
            n += len(c)


def read_text(path):
    """Read UTF-8 without newline translation (so a later write keeps the file's own line endings)."""
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def write_text_atomic(path, text):
    tmp = path + ".kit-tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def number_tokens(text):
    """Every whitespace-delimited token that contains a digit (ids, versions, amounts, urls with digits, dates...)."""
    return re.findall(r"\S*\d\S*", text)


def rel(cfg, path):
    return os.path.relpath(path, cfg["_home"]).replace(os.sep, "/")


def path_in(cfg, key_or_rel):
    v = cfg.get(key_or_rel, key_or_rel)
    return os.path.join(cfg["_home"], *str(v).split("/"))
