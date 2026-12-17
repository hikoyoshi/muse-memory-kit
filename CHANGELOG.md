# Changelog

## v1.2.0
- 備份資料夾找不到時，預設由助理建立一個：第一次使用在你最後確認之後建立；排程執行時只在「用 id 與名稱兩次都成功回傳 0 筆」時重建，並在回報最上面通知你。可用 `create_folder_if_missing: false` 關閉。

## v1.1.0
- 第一次公開版本。
- 記憶健檢（`memory_audit.py`）、安全整理（`memory_archive.py`，預設預演、不刪除）、備份（`make_backup.py`）、還原（`restore_backup.py`）、第一次使用對話與輔助（`first_run_check.py`）。
- `install.py`：驗證 SHA-256 後安裝，只新增檔案；`INSTALL_FOR_MUSE.md` 讓助理自行安裝。
- 測試：`tests/test_kit.py`、`tests/test_install.py`；變異測試 `tests/mutate_kit.py`；GitHub Actions 在 Linux 與 Windows 上執行。
