# 文件圖表工作台

WPF 前端透過本機 API 使用 Python Harness。Harness 路由文件 Skill、執行後處理腳本、保存工作狀態，並在分析目標確認後才開放圖表樣式。Google ADK 呼叫 Gemini 3.1 Pro Preview 產生分析目標。

## 啟動

需要 Windows、.NET 11 SDK、Python 3.12 和有 Gemini 3.1 API 存取權的帳號。

先建立後端虛擬環境並安裝相依套件。由專案根目錄執行：

```powershell
Set-Location backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

編輯 `backend/.env`，填入 `GOOGLE_API_KEY`。Python 後端啟動時會自行載入該檔案，現有的程序環境變數優先。修改金鑰後需重啟後端。`backend/.env` 不納入版本控制。

回到專案根目錄啟動 WPF，也可以直接開啟已編譯的前端：

```powershell
Set-Location ..
dotnet run --project frontend/DocumentCharts.csproj
```

WPF 啟動時會連線到 `127.0.0.1:8765`。若本機後端尚未執行，WPF 會使用 `backend/.venv` 啟動它，並在視窗關閉時停止自己啟動的程序。可用的既有後端會直接沿用。

若工作區內已有本機 SDK `.dotnet`，可使用 `.\.dotnet\dotnet.exe run --project frontend/DocumentCharts.csproj` 啟動。此目錄不納入版本控制。

## 試用

1. 匯入含表頭及數值資料列的 PDF 表格、Word 表格或 Excel 工作表。
2. 檢查資料預覽和來源。若要測試後處理，選擇 `scale`，輸入欄名和倍率並執行。
3. 按「產生分析目標」，選定目標及圖表樣式後匯出 PNG 或 CSV。
4. 直接匯入 `backend/examples/sales.csv`。CSV Skill 已隨專案啟用，選擇 `scale` 後可在「欄位」選擇「營收」。
5. 將倍率文字填錯，或使用不存在的欄名，確認仍可以預覽原資料並重新執行腳本。

## 擴充契約

以 `backend/skills/reading/file/csv` 和 `backend/skills/processing/scale` 為範本。讀取腳本放在 `backend/skills/reading/<來源分類>/<腳本名稱>`，後處理腳本放在 `backend/skills/processing/<腳本名稱>`。每個腳本提供 `manifest.json` 和 Python 入口。manifest 以 `enabled: false` 停用套件。讀取 Skill 使用 `kind: "reader"` 與小寫 `suffixes`。後處理腳本使用 `kind: "script"` 以及可選的參數型別對照，支援 `string`、`integer`、`number` 和 `boolean`。若套件需要其他 Python 相依套件，請先安裝至後端虛擬環境。

- 入口為 `run(request)`。Reader 接收本機文件路徑 `path`，回傳 `tables`、`text` 和 `warnings`。
- 每個表格包含 `columns`、`rows` 和 `source`。欄名須唯一，資料列與欄數一致，每個值使用 JSON 純量或 null。文字區塊使用 `source` 與 `text`。
- 腳本接收 `document` 和 `parameters`，回傳同格式的新文件資料。應保留或更新來源位置。工作狀態與舊資料版本保存在 `backend/jobs`。
- 擴充程式以本機帳號的權限執行。只安裝受信任的套件。Harness 以獨立子程序控管執行時間，主機檔案及網路仍受本機帳號權限支配。

圖表目前使用結構化表格。文字段落可以預覽。趨勢需 ISO 日期欄位，趨勢、類別比較及占比使用同類別加總。PDF 掃描頁會提示需要 OCR。Excel 使用公式快取值。模型請求包含表格欄名、來源位置和有限筆數的資料樣本。

## API 整合測試

從 `backend` 執行。測試在暫存目錄載入 CSV Skill，並走實際 API 路由及子程序。一般模式使用固定的模型回應，另可選擇以 Google ADK 呼叫 Gemini。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe -m unittest -v test_integration
```

如已在後端 `.env` 或程序環境設定 `GOOGLE_API_KEY`，可啟用真實模型測試。這會使用 API 額度。

```powershell
$env:RUN_LIVE_GEMINI = '1'
.\.venv\Scripts\python.exe -m unittest -v test_integration
Remove-Item Env:RUN_LIVE_GEMINI
```

## Harness 流程設定

編輯 `backend/HARNESS.md` 並重啟後端。檔案內的 JSON 區塊設定操作狀態、逾時及圖表樣式，後續文字是 ADK Agent 載入的分析與驗證指令。

## 分組彙總

Gemini 可建議一或兩個分組欄與彙總方式。選定分組目標後，後端自動呼叫 `backend/skills/processing/grouping.py` 計算圖表資料。兩欄分組目前用組合標籤繪製比較圖。

## 後端數值運算

四則運算由 `backend/arithmetic.py` 提供。後端及套件在需要數值運算時呼叫該模組。

## 讀取與統一處理

系統以一個讀取 Skill 接收檔案、網址及資料庫輸入，依來源類型選擇腳本。WPF 三個匯入入口共用讀取及驗證流程。

- 檔案讀取腳本在 `backend/skills/reading/file`，各格式由個別讀取器處理。純文字範例為 `backend/examples/sales-narrative.txt`。
- 網路讀取腳本在 `backend/skills/reading/network`。目前讀取直接回傳文字或 HTML 的公開 HTTPS 網址。
- 資料庫讀取腳本在 `backend/skills/reading/database`。目前支援唯讀匯入 SQLite 檔案。其他資料庫可實作個別連接器並沿用共用輸出格式。
- 讀取器輸出 `tables`、`text` 和 `warnings`。統一的處理 Skill 在 `backend/skills/processing`，其操作接收同一種資料格式。Harness 按需求呼叫文字擷取、候選表確認與目標分組。
- 單一 `POST /jobs` 匯入入口接收檔案或網址，自動執行讀取及擷取。Gemini 用同一份規則處理純文字、表格與混合來源。匯入後核對候選表的原文引句或表格列，再按「確認候選表格」。原有表格可直接分析。
