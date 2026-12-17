# Changelog

## v1.1.0
- 第一次公開版本。
- 記憶健檢（`memory_audit.py`）、安全整理（`memory_archive.py`，預設預演、不刪除）、備份（`make_backup.py`）、還原（`restore_backup.py`）、第一次使用對話與輔助（`first_run_check.py`）。
- `install.py`：驗證 SHA-256 後安裝，只新增檔案；`INSTALL_FOR_MUSE.md` 讓助理自行安裝。
- 測試：`tests/test_kit.py`、`tests/test_install.py`；變異測試 `tests/mutate_kit.py`；GitHub Actions 在 Linux 與 Windows 上執行。
