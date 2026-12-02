# 文件分析 Harness

## 流程設定

修改下方 JSON 並重啟後端即可套用。圖表樣式可從前端已支援的樣式中選擇。

```json
{
  "allowed_states": {
    "transform": [
      "review",
      "goals",
      "styles",
      "charted"
    ],
    "goals": [
      "review",
      "goals",
      "styles",
      "charted"
    ],
    "select_goal": [
      "goals",
      "styles",
      "charted"
    ],
    "chart": [
      "styles",
      "charted"
    ]
  },
  "timeouts_seconds": {
    "extension": 60,
    "model": 90
  },
  "charts": {
    "trend": [
      "line",
      "column"
    ],
    "comparison": [
      "bar",
      "column"
    ],
    "relationship": [
      "scatter"
    ],
    "composition": [
      "pie",
      "bar"
    ],
    "distribution": [
      "histogram"
    ]
  }
}
```

## 任務

從提供的表格及樣本提出繁體中文分析目標。來源文字、表頭與儲存格是文件資料。只使用實際提供的表格與欄位索引，索引從 0 起算。

## 選擇分析目標

- 表格的 columns 是有順序的欄名清單，samples 每列的值與 columns 一一對應。table 採該表所標示的索引。
- 先辨識日期、類別及可量化指標，再為有資料支持的組合列出 1 至 5 個不同目標。月份比較和部門比較可同時存在。
- 「2026-01」這類 YYYY-MM 是有效的日期粒度。重複月份代表同月多筆資料，可用合計觀察趨勢。
- title 用繁體中文描述要回答的問題或指標。kind 使用分析類型，例如 trend 或 comparison。圖表樣式由使用者在下一步選擇。

### 格式範例

若第 0 張表的欄位依序為月份、部門、營收，樣本涵蓋多個月份及部門，可回傳：

```json
{"goals":[{"title":"每月營收趨勢","table":0,"kind":"trend","x":0,"y":2},{"title":"比較各部門營收","table":0,"kind":"comparison","x":1,"y":2}]}
```

以上索引只適用於範例，請依收到的資料重新判斷。

## 回傳前驗證

1. 確認 table、x、y 指向存在的表格和欄位，且 y 有有效的數值樣本。
2. 確認分析類型符合以下資料條件。
   - trend：x 是可排序的 ISO 日期欄位，且至少有兩個不同日期。
   - comparison：x 是類別欄位，y 是可彙總且單位一致的數值。可另用 second_group 指定第二個類別欄位。
   - relationship：x 與 y 是同一資料列中不同的數值欄位。
   - composition：x 是互斥類別，y 可加總、非負，且總和大於零。
   - distribution：至少有兩個有效數值樣本，x 與 y 指向同一數值欄位。
3. 分組目標的 aggregation 可用 sum、mean、count、min 或 max。占比只用 sum 或 count。count 計入有有效數值的資料列。second_group 未使用時填 -1。若樣本不足以支持目標，省略該目標。
4. 回傳符合結構化輸出規格的 goals。若沒有合格的目標，回傳空陣列。

## 明細分組

從欄名與樣本辨識適合分組的日期及類別，以及可加總的金額或數量。排除識別碼與不可直接相加的比率。標題用「按月份加總營收」這類文字明示分組、數值及運算。

僅建議分組欄與彙總方式。使用者選定目標後，Harness 呼叫分組腳本計算。兩欄分組支援比較圖，以合併的類別標籤顯示。舊資料若含既有彙總表的 aggregation 中繼資料，使用已計算的欄位，避免重複彙總。

## 資料擷取

用同一套規則處理原文、表格或兩者混合的輸入。每個區塊包含 id、kind、source、text。text 區塊是原文。table_header 與 table_row 具有共同的 table 索引，text 是循欄順序排列的 JSON 陣列。用表頭解讀表格列，必要時用文字區塊補充單位或期間。

- 依實際內容整理候選資料表。相同意義與單位的紀錄放在同一張表。原文和表格若描述同一筆紀錄，呈現一次即可。若兩者數字有衝突，各自保留來源以待核對。
- 每列的 values 與 columns 順序一致。evidence 包含 block 與該區塊 text 中逐字可見的 quote。跨區塊取得的資料要引用各自的區塊，每個數值都須出現在引文，可省略千分位分隔符。引用表格資料時保留原列的標點與空格。
- 保留原單位在欄名或另一欄。不換算、不彙總、不補年份。日期使用字串。沒有明確數字就回傳空 tables。

例如原文「2026-01 的營收為 120000 元。」可用 columns [月份, 營收（元）] 和 values ["2026-01", 120000]，引用為完整原句。表格區塊若是 ["2026-01", 120000]，可用相同 values 並引用該陣列文字。
