# SETUP — 在新的 Muse 上安裝（約 15 分鐘，使用者與助理各做一部分）

前提：助理有家目錄、Python 3（只用標準函式庫）、排程功能、雲端硬碟連接器（例如 Google Drive）。不需要任何外部主機或伺服器。

## 使用者要做的（只有這幾件）
1. 在雲端硬碟建立一個資料夾，例如 `muse_backup`（名稱**不要有前後空白**；曾經因為尾端多一個空格造成「找不到資料夾」）。
2. 授權助理的雲端連接器（寫入）。第一次上傳若跳出核准卡，確認後可選「一律允許」（若平台有此選項）。
3. 在對話中對助理說（把整段貼給它，以你本人身分）：
   > 我要你安裝「記憶整理與自動備份」。請依 SETUP.md 做：先備份、先預演、每一步回報；刪除與花錢仍要先問我。

## 助理要做的
1. **安裝**：依 `INSTALL_FOR_MUSE.md` 取得專案、執行 `python3 install.py` 預演並讓使用者確認，再 `python3 install.py --apply`（會驗證每個檔案的雜湊，只新增檔案）。技能檔格式是否符合你的平台要先確認。
2. **照 `templates/first_run_dialog.md` 跟使用者對話**：環境檢查 → 預設（沿用作者實際運行的參數）或自訂 → 總確認 → 套用。對話會做完：初始化、產生設定與排程文字、建立每日備份與每週巡檢排程、手動測一次、在 MEMORY.md 記一行。
3. **把規則寫進 AGENTS.md**：把 `templates/AGENTS_memory_section.md` 貼到「記憶與防失憶」之後（先備份舊 AGENTS.md，讓使用者看過再改）。
4. **第一次整理只列計畫**：依規則為 `MEMORY.md` 與各主題檔逐條列出「類別／處理方式／預計字元變化」，給使用者審；核准後才用 `memory_archive.py --apply` 執行，並回報改前改後的字元數與雜湊。

## 驗收清單（使用者可以逐項問助理）
- [ ] `restore_backup.py verify` 對最新備份回報 `ok: true`
- [ ] 雲端資料夾有備份檔，大小與本機相同
- [ ] 每日排程存在，指令全文與模板逐字相同
- [ ] 每週巡檢排程存在
- [ ] `memory_audit.py` 沒有「超標」
- [ ] `archive/raw/` 有改前複本，`archive/2026-xx.md` 有被搬出的原文
- [ ] 第 4 份備份之後，雲端只剩最新 3 份（舊的在垃圾桶，可還原）

## 設定（對話會自動產生 `~/workspace/memory_kit/config.json`；也可以手動改，全部選填）
```json
{
  "assistant_name": "muse",
  "utc_offset_hours": 8,
  "cap_memory_chars": 12000,
  "cap_topic_chars": 6000,
  "daily_keep_days": 7,
  "pending_days": 14,
  "event_days": 7,
  "verify_days": 90,
  "keep_local": 3,
  "backup_stale_hours": 36
}
```
寫錯的鍵名會被拒絕（避免打錯字卻以為生效）。

## 怎麼知道備份壞了？
沒有外部監看。靠兩層：每日備份在對話回報（失敗貼原文）；每週巡檢讀 `backup_log.md`，超過 36 小時沒有紀錄就在報告最上面標明。若你需要更強的保證，另外請使用者每週看一眼雲端資料夾。
