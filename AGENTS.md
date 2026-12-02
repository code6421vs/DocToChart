# AGENTS.md

## 專案用途

這是 Windows 文件圖表工作台。使用者匯入 PDF、DOCX、XLSX 或 CSV，預覽資料，可選擇執行後處理，再選分析目標、選相容圖表並匯出 PNG 或 CSV。產品範圍與完成條件見 [IMPLEMENTATION.md](IMPLEMENTATION.md)，安裝與操作見 [README.md](README.md)。

## 架構與入口

| 位置 | 職責 |
| --- | --- |
| `frontend/DocumentCharts.csproj` | WPF 專案，目標為 `net11.0-windows`。 |
| `frontend/MainWindow.xaml`、`MainWindow.xaml.cs` | 資料預覽、腳本參數、目標與樣式選單、圖表及匯出。啟動時先連線至 `127.0.0.1:8765`，必要時啟動 Uvicorn。關閉視窗時清理自己啟動的程序。 |
| `backend/main.py` | FastAPI 路由註冊與後端 `.env` 載入。 |
| `backend/workflow.py` | 文件工作狀態、套件發現與執行、資料驗證、版本、Gemini 建議、圖表數值。資料與執行紀錄保存在 `backend/jobs`。 |
| `backend/HARNESS.md` | 唯一的使用者可編輯 Harness 檔案。第一個 JSON 區塊定義允許狀態、逾時與圖表相容規則，後續文字由 ADK Agent 載入作為指令。修改後重啟後端。 |
| `backend/skills/`、`backend/worker.py` | 內建讀取與後處理套件，以及執行 Python 入口的子程序。 |
| `backend/test_integration.py`、`integration_samples.py` | FastAPI 流程測試與 PDF、DOCX、XLSX 代表樣本。 |

## 維護時要保留的行為

- WPF 只呼叫本機 API。金鑰由 Python 後端從 `backend/.env` 或程序環境取得。`.env.example` 保持空白，勿將金鑰寫入程式、測試、版本控制或輸出。
- Harness 依檔案格式選讀取 Skill，並執行套件的 `run(request)`。Google ADK 與 Gemini 負責從已解析的表格提出分析目標。此流程使用 `google-adk`，無須 `google.adk.skills`。
- 系統有 `reading/SKILL.md` 和 `processing/SKILL.md` 兩個 Skill 定義。擴充腳本各用一個資料夾，包含 `manifest.json` 與 Python 入口。用 `parameter_controls` 宣告 WPF 欄位下拉、可選值和標籤。CSV 套件已放在正式的 `backend/skills/reading/file/csv` 目錄。
- 資料經腳本修改後會產生新版本，並清除依賴舊資料的目標與圖表。腳本失敗時保留原資料。
- 目標通過後端驗證後才可選圖表樣式。圖表數值由後端從實際資料計算。Gemini 無可用建議時使用本機規則，回傳建議來源與備援原因供 WPF 顯示。

## 啟動與驗證

- 若使用工作區內的 .NET 11 SDK，在專案根目錄執行 `.\.dotnet\dotnet.exe build .\frontend\DocumentCharts.csproj`，將 `build` 換成 `run --project` 可啟動。系統已安裝 .NET 11 SDK 時，也可直接使用 `dotnet`。
- WPF 優先以 `backend/.venv/Scripts/python.exe` 啟動後端，否則使用 PATH 中的 `python`。確認實際啟動的 Python 已安裝 `requirements.txt`。
- 從 `backend` 執行 `python -m unittest -v test_integration`。測試依賴見 `requirements-test.txt`。設定 `RUN_LIVE_GEMINI=1` 可用後端金鑰跑真實 Gemini 路徑。
- 手動驗收時確認 WPF 啟動前 API 未運行。直接開啟 WPF，匯入 `backend/examples/sales.csv`，執行 `scale` 並選「營收」，再產生分析目標、選圖表及匯出。確認建議來源、圖表數值和匯出檔案。

## 最近一次驗證結果

- WPF 使用 .NET 11 編譯成功。
- Word、Excel、CSV 後處理與產圖、真實 Gemini 及本機備援已通過 API 整合測試。
- PDF 測試曾因執行測試的 Python 缺少 `pdfplumber` 失敗。套件已列在 `requirements.txt`。安裝後應重跑測試確認 PDF 解析。
- WPF 視窗的後端自動啟動、下拉選單點選與匯出尚未完成端到端手動驗收。修改相關功能後，按 [IMPLEMENTATION.md](IMPLEMENTATION.md) 驗證。

選定分組目標後，`workflow.py` 呼叫 `backend/skills/processing/grouping.py` 產圖表資料。分組提案可含一至兩個分組欄和彙總運算，後處理套件目錄不提供分組。

四則運算集中在 `backend/arithmetic.py`。後處理套件與圖表彙總共用這個後端模組。

## 讀取與統一處理

系統以一個讀取 Skill 接收檔案、網址及資料庫輸入，依來源類型選擇腳本。WPF 三個匯入入口共用讀取及驗證流程。

- 檔案讀取腳本在 `backend/skills/reading/file`，各格式由個別讀取器處理。純文字範例為 `backend/examples/sales-narrative.txt`。
- 網路讀取腳本在 `backend/skills/reading/network`。目前讀取直接回傳文字或 HTML 的公開 HTTPS 網址。
- 資料庫讀取腳本在 `backend/skills/reading/database`。目前支援唯讀匯入 SQLite 檔案。其他資料庫可實作個別連接器並沿用共用輸出格式。
- 讀取器輸出 `tables`、`text` 和 `warnings`。統一的處理 Skill 在 `backend/skills/processing`，其操作接收同一種資料格式。Harness 按需求呼叫文字擷取、候選表確認與目標分組。
- 單一 `POST /jobs` 匯入入口接收檔案或網址，自動執行讀取及擷取。Gemini 用同一份規則處理純文字、表格與混合來源。匯入後核對候選表的原文引句或表格列，再按「確認候選表格」。原有表格可直接分析。
