using System.Data;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net.Http;
using System.Net.Http.Json;
using System.Text;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Shapes;
using Microsoft.Win32;

namespace DocumentCharts;

public partial class MainWindow : Window
{
    private readonly HttpClient http = new() { BaseAddress = new Uri("http://127.0.0.1:8765"), Timeout = TimeSpan.FromMinutes(3) };
    private Process? backend;
    private readonly CancellationTokenSource closing = new();
    private string? backendError;
    private JsonArray extensions = new();
    private JsonObject? job;
    private JsonObject? chart;
    private bool busy;
    private readonly Dictionary<string, (string Type, Func<string> Read)> parameters = new();
    private static readonly Dictionary<string, string> styleNames = new()
    {
        ["line"] = "折線圖", ["column"] = "直條圖", ["bar"] = "橫條圖",
        ["scatter"] = "散佈圖", ["pie"] = "圓餅圖", ["histogram"] = "直方圖"
    };

    public MainWindow()
    {
        InitializeComponent();
        Loaded += (_, _) => Refresh(this, new RoutedEventArgs());
        Closed += (_, _) => StopBackend();
    }

    private async Task Try(Func<Task> action)
    {
        if (busy) return;
        busy = true;
        IsEnabled = false;
        Status.Text = "處理中…";
        try { await action(); }
        catch (Exception error) { Status.Text = error.Message; }
        finally { IsEnabled = true; busy = false; }
    }

    private async Task<JsonNode> Read(HttpResponseMessage response)
    {
        using (response)
        {
            string body = await response.Content.ReadAsStringAsync();
            JsonNode? data = JsonNode.Parse(body);
            if (!response.IsSuccessStatusCode)
                throw new InvalidOperationException(data?["detail"]?.ToString() ?? body);
            return data ?? throw new InvalidOperationException("後端回應空白");
        }
    }

    private async Task<JsonNode> Post(string endpoint, object payload) =>
        await Read(await http.PostAsJsonAsync($"/jobs/{job!["id"]}/{endpoint}", payload));

    private async Task<JsonArray> LoadExtensions(CancellationToken cancellationToken)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timeout.CancelAfter(TimeSpan.FromSeconds(2));
        return (await Read(await http.GetAsync("/extensions", timeout.Token))).AsArray();
    }

    private static string FindBackendDirectory()
    {
        for (var directory = new DirectoryInfo(AppContext.BaseDirectory);
             directory is not null; directory = directory.Parent)
        {
            string candidate = System.IO.Path.Combine(directory.FullName, "backend");
            if (File.Exists(System.IO.Path.Combine(candidate, "main.py"))) return candidate;
        }
        throw new DirectoryNotFoundException("找不到 backend 資料夾，請將前端放在同一個專案內。");
    }

    private void StartBackend()
    {
        string directory = FindBackendDirectory();
        string virtualPython = System.IO.Path.Combine(directory, ".venv", "Scripts", "python.exe");
        var start = new ProcessStartInfo
        {
            FileName = File.Exists(virtualPython) ? virtualPython : "python",
            WorkingDirectory = directory,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardError = true
        };
        foreach (string argument in new[] { "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8765" })
            start.ArgumentList.Add(argument);

        backend?.Dispose();
        backendError = null;
        var process = new Process { StartInfo = start };
        process.ErrorDataReceived += (_, args) =>
        {
            if (!string.IsNullOrWhiteSpace(args.Data)) backendError = args.Data;
        };
        try
        {
            process.Start();
            backend = process;
            process.BeginErrorReadLine();
        }
        catch
        {
            if (backend != process) process.Dispose();
            throw;
        }
    }

    private void StopBackend()
    {
        closing.Cancel();

        if (backend is null) return;
        try
        {
            if (!backend.HasExited) backend.Kill(entireProcessTree: true);
        }
        catch (InvalidOperationException) { }
        catch (System.ComponentModel.Win32Exception) { }
        finally { backend.Dispose(); backend = null; }
    }

    private async Task<JsonArray> EnsureBackend()
    {
        try { return await LoadExtensions(closing.Token); }
        catch (HttpRequestException error) when (error.HttpRequestError == HttpRequestError.ConnectionError) { }
        catch (OperationCanceledException) when (!closing.IsCancellationRequested) { }

        closing.Token.ThrowIfCancellationRequested();
        if (backend is null || backend.HasExited) StartBackend();
        var deadline = Stopwatch.StartNew();
        while (deadline.Elapsed < TimeSpan.FromSeconds(15))
        {
            try { return await LoadExtensions(closing.Token); }
            catch (HttpRequestException error) when (error.HttpRequestError == HttpRequestError.ConnectionError) { }
            catch (OperationCanceledException) when (!closing.IsCancellationRequested) { }

            if (backend?.HasExited == true)
            {
                backend.WaitForExit();
                throw new InvalidOperationException($"後端啟動失敗。{backendError}");
            }
            await Task.Delay(250, closing.Token);
        }
        throw new TimeoutException("等候本機後端逾時，請確認 Python 環境與後端相依套件。");
    }

    private async Task Reload()
    {
        string? previous = Scripts.SelectedItem as string;
        extensions = await EnsureBackend();
        var available = extensions.Where(item => (string?)item!["kind"] == "script")
            .Select(item => (string)item!["id"]!).ToArray();
        Scripts.ItemsSource = available;
        if (previous is not null && available.Contains(previous)) Scripts.SelectedItem = previous;
        else if (available.Length == 1) Scripts.SelectedIndex = 0;
        BuildParameterInputs();
    }

    private async void Refresh(object sender, RoutedEventArgs e) =>
        await Try(async () => { await Reload(); Status.Text = "已重新載入套件，可匯入文件。"; });

    private async void OpenFile(object sender, RoutedEventArgs e)
    {
        var dialog = new OpenFileDialog { Filter = "所有文件|*.*" };
        if (dialog.ShowDialog(this) == true) await Import(dialog.FileName, "file");
    }

    private async void OpenDatabase(object sender, RoutedEventArgs e)
    {
        var dialog = new OpenFileDialog { Filter = "SQLite 資料庫|*.sqlite;*.sqlite3;*.db|所有檔案|*.*" };
        if (dialog.ShowDialog(this) == true) await Import(dialog.FileName, "database");
    }

    private async void OpenNetwork(object sender, RoutedEventArgs e)
    {
        var input = new TextBox { Margin = new Thickness(12), MinWidth = 400 };
        AutomationProperties.SetName(input, "公開 HTTPS 網址");
        var accept = new Button { Content = "匯入", IsDefault = true, Margin = new Thickness(12, 0, 12, 12) };
        var body = new StackPanel();
        body.Children.Add(input);
        body.Children.Add(accept);
        var dialog = new Window { Owner = this, Content = body, Title = "匯入公開 HTTPS 網址",
            SizeToContent = SizeToContent.WidthAndHeight, WindowStartupLocation = WindowStartupLocation.CenterOwner };
        dialog.Loaded += (_, _) => input.Focus();
        accept.Click += (_, _) => dialog.DialogResult = true;
        if (dialog.ShowDialog() != true) return;

        await Try(async () =>
        {
            await Reload();
            var readers = extensions.Where(item => (string?)item!["family"] == "network" &&
                    (string?)item["input"] == "url").Select(item => (string)item!["id"]!).ToArray();
            if (readers.Length == 0) throw new InvalidOperationException("未載入網路讀取 Skill。");
            string? reader = readers.Length == 1 ? readers[0] : PickReader(readers);
            if (reader is null) { Status.Text = "已取消匯入"; return; }
            using var content = new FormUrlEncodedContent(new Dictionary<string, string> { ["url"] = input.Text.Trim() });
            job = (await Read(await http.PostAsync("/jobs?reader=" + Uri.EscapeDataString(reader), content))).AsObject();
            ShowImportedDocument();
        });
    }

    private async void OnDrop(object sender, DragEventArgs e)
    {
        if (e.Data.GetData(DataFormats.FileDrop) is string[] { Length: > 0 } paths)
            await Import(paths[0]);
    }

    private Task Import(string path, string? family = null) => Try(async () =>
    {
        await Reload();
        string suffix = System.IO.Path.GetExtension(path).ToLowerInvariant();
        var readers = extensions.Where(item => (string?)item!["kind"] == "reader" &&
            (family is null || (string?)item["family"] == family) && item["suffixes"]!.AsArray().Any(value => (string?)value == suffix))
            .Select(item => (string)item!["id"]!).ToArray();
        if (readers.Length == 0) throw new InvalidOperationException("找不到支援此格式的讀取 Skill。");
        string? reader = readers.Length == 1 ? readers[0] : PickReader(readers);
        if (reader is null) { Status.Text = "已取消匯入"; return; }
        using var content = new MultipartFormDataContent();
        using var stream = File.OpenRead(path);
        content.Add(new StreamContent(stream), "file", System.IO.Path.GetFileName(path));
        job = (await Read(await http.PostAsync("/jobs?reader=" + Uri.EscapeDataString(reader), content))).AsObject();
        ShowImportedDocument();
    });

    private string? PickReader(string[] readers)
    {
        var combo = new ComboBox { ItemsSource = readers, SelectedIndex = 0, Margin = new Thickness(12) };
        var accept = new Button { Content = "使用此 Skill", Margin = new Thickness(12) };
        var panel = new StackPanel();
        panel.Children.Add(combo);
        panel.Children.Add(accept);
        var window = new Window { Title = "選擇讀取 Skill", Content = panel, Owner = this, Width = 300,
            SizeToContent = SizeToContent.Height, WindowStartupLocation = WindowStartupLocation.CenterOwner };
        accept.Click += (_, _) => window.DialogResult = true;
        return window.ShowDialog() == true ? (string)combo.SelectedItem : null;
    }

    private void ClearChart()
    {
        chart = null;
        Plot.Children.Clear();
    }

    private void ShowDocument(bool selectLastTable = false, bool previewCandidate = false)
    {
        var document = job!["document"]!;
        Goals.ItemsSource = null;
        Styles.ItemsSource = null;
        ClearChart();
        var confirmed = document["tables"]!.AsArray();
        var candidates = job["candidates"]?.AsArray() ?? [];
        Tables.ItemsSource = confirmed.Select(item => item!["source"]!.ToString())
            .Concat(candidates.Select(item => $"待確認 · {item!["source"]}")).ToArray();
        Tables.SelectedIndex = Tables.Items.Count == 0 ? -1
            : previewCandidate && candidates.Count > 0 ? confirmed.Count
            : selectLastTable && confirmed.Count > 0 ? confirmed.Count - 1 : 0;
        BuildParameterInputs();
        ShowSourceNotes(SelectedPreviewTable());
        Tabs.SelectedIndex = 0;
        Status.Text = $"資料版本 {job["version"]}，有 {confirmed.Count} 個可分析表格與 {candidates.Count} 個待確認表格。";
    }

    private void TableChanged(object sender, SelectionChangedEventArgs e)
    {
        Preview.ItemsSource = null;
        var table = SelectedPreviewTable();
        ShowSourceNotes(table);
        if (table is null) return;
        var data = new DataTable();
        foreach (var column in table["columns"]!.AsArray()) data.Columns.Add(column!.ToString());
        foreach (var row in table["rows"]!.AsArray().Take(500))
            data.Rows.Add(row!.AsArray().Select(value => (object?)value?.ToString() ?? DBNull.Value).ToArray());
        Preview.ItemsSource = data.DefaultView;
        BuildParameterInputs();
    }

    private int CandidateIndex => Tables.SelectedIndex - (job?["document"]?["tables"]?.AsArray().Count ?? 0);

    private JsonNode? SelectedPreviewTable()
    {
        if (job is null || Tables.SelectedIndex < 0) return null;
        var tables = job["document"]!["tables"]!.AsArray();
        if (Tables.SelectedIndex < tables.Count) return tables[Tables.SelectedIndex];
        var candidates = job["candidates"]?.AsArray();
        return candidates is not null && CandidateIndex < candidates.Count ? candidates[CandidateIndex] : null;
    }

    private void ShowSourceNotes(JsonNode? table)
    {
        ConfirmButton.IsEnabled = CandidateIndex >= 0 && table is not null;
        var document = job?["document"];
        var warnings = document?["warnings"]?.AsArray().Select(item => item!.ToString()) ?? [];
        var evidence = table?["evidence"]?.AsArray().SelectMany((row, index) =>
            row!.AsArray().Select(refItem => $"第 {index + 1} 筆 · {refItem!["source"]}  {refItem["quote"]}"));
        var text = evidence ?? document?["text"]?.AsArray().Take(10)
            .Select(item => $"{item!["source"]}  {item["text"]}") ?? [];
        Notes.Text = string.Join(Environment.NewLine, warnings.Concat(text));
    }

    private void ShowImportedDocument()
    {
        ShowDocument(previewCandidate: true);
        string? message = (string?)job!["extraction_status"] switch
        {
            "ready" => "請核對候選表格及來源，再按「確認候選表格」。",
            "missing_credentials" => "已讀取來源。後端未設定 Gemini 金鑰，無法擷取候選資料。",
            "too_large" => "已讀取來源。內容超過擷取大小限制，可分段匯入。",
            "model_error" => "已讀取來源。Gemini 擷取失敗，可重新匯入重試。",
            "empty" when Tables.Items.Count == 0 => "已讀取來源，沒有找到可核對的數值資料。",
            _ => null
        };
        if (message is not null) Status.Text = message;
    }

    private async void ConfirmExtraction(object sender, RoutedEventArgs e) => await Try(async () =>
    {
        if (job is null || CandidateIndex < 0) return;
        job = (await Post("confirm-extraction", new { index = CandidateIndex })).AsObject();
        ShowDocument(selectLastTable: true);
        Status.Text = "已確認候選資料。可繼續確認其他候選表格，或產生分析目標。";
    });

    private void ScriptChanged(object sender, SelectionChangedEventArgs e) => BuildParameterInputs();

    private void BuildParameterInputs()
    {
        Parameters.Children.Clear();
        parameters.Clear();
        var selected = extensions.FirstOrDefault(item => (string?)item!["id"] == Scripts.SelectedItem as string);
        if (selected?["parameters"] is not JsonObject fields) return;
        foreach (var (name, kind) in fields)
        {
            var control = selected["parameter_controls"]?[name];
            string label = (string?)control?["label"] ?? name;
            Parameters.Children.Add(new TextBlock { Text = label, VerticalAlignment = VerticalAlignment.Center });
            string? source = (string?)control?["source"];
            if (source == "selected_table")
            {
                parameters[name] = (kind!.ToString(), () => Tables.SelectedIndex.ToString(CultureInfo.InvariantCulture));
                Parameters.Children.RemoveAt(Parameters.Children.Count - 1);
                continue;
            }
            bool currentTable = source is "table_columns" or "table_numeric_columns";
            bool useColumns = currentTable || source is "columns" or "numeric_columns";
            if (useColumns || control?["options"] is JsonArray || (string?)kind == "boolean")
            {
                string[] options = useColumns
                    ? DocumentColumns(numericOnly: source is "numeric_columns" or "table_numeric_columns", currentTable)
                    : control?["options"] is JsonArray choices
                        ? choices.Select(choice => choice!.ToString()).ToArray()
                        : ["true", "false"];
                if (useColumns && options.Length > 0 && control?["options"] is JsonArray extraChoices)
                    options = extraChoices.Select(choice => choice!.ToString()).Concat(options).ToArray();
                var dropdown = new ComboBox
                {
                    Width = useColumns ? 130 : 92, Margin = new Thickness(4, 0, 8, 0),
                    IsEditable = (bool?)control?["editable"] == true, ItemsSource = options
                };
                string? initial = (string?)control?["default"];
                if (initial is not null && dropdown.IsEditable) dropdown.Text = initial;
                else if (initial is not null && options.Contains(initial)) dropdown.SelectedItem = initial;
                else if (useColumns && options.Length == 1) dropdown.SelectedIndex = 0;
                if (useColumns && options.Length == 0)
                {
                    dropdown.IsEnabled = false;
                    dropdown.ToolTip = job is null ? "請先匯入文件" : "文件沒有符合此腳本的欄位";
                }
                Parameters.Children.Add(dropdown);
                parameters[name] = (kind!.ToString(), () => dropdown.Text);
            }
            else
            {
                var input = new TextBox { Width = 85, Margin = new Thickness(4, 0, 8, 0) };
                Parameters.Children.Add(input);
                parameters[name] = (kind!.ToString(), () => input.Text);
            }
        }
    }

    private string[] DocumentColumns(bool numericOnly, bool currentTable)
    {
        var names = new HashSet<string>(StringComparer.Ordinal);
        if (job?["document"]?["tables"] is not JsonArray tables) return [];
        var selectedTables = currentTable ? tables.Skip(Tables.SelectedIndex).Take(Tables.SelectedIndex < 0 ? 0 : 1) : tables;
        foreach (var table in selectedTables)
        {
            var columns = table!["columns"]!.AsArray();
            var rows = table["rows"]!.AsArray();
            for (int index = 0; index < columns.Count; index++)
            {
                if (!numericOnly || rows.Any(row =>
                        row?[index] is JsonValue value && value.TryGetValue<double>(out _)))
                    names.Add(columns[index]!.ToString());
            }
        }
        return names.ToArray();
    }

    private async void Transform(object sender, RoutedEventArgs e) => await Try(async () =>
    {
        if (job is null || Scripts.SelectedItem is not string script)
            throw new InvalidOperationException("請先匯入文件並選擇腳本。");
        if (CandidateIndex >= 0)
            throw new InvalidOperationException("請先確認候選表格，再執行後處理。");
        if (parameters.Values.Any(parameter => string.IsNullOrWhiteSpace(parameter.Read())))
            throw new InvalidOperationException("請先填寫或選擇腳本參數。");
        var args = parameters.ToDictionary(item => item.Key, item => ParseParameter(item.Value.Type, item.Value.Read()));
        int previousTableCount = job["document"]!["tables"]!.AsArray().Count;
        job = (await Post("transform", new { script, parameters = args })).AsObject();
        ShowDocument(selectLastTable: job["document"]!["tables"]!.AsArray().Count > previousTableCount);
    });

    private static object ParseParameter(string type, string value) => type switch
    {
        "integer" => int.Parse(value, CultureInfo.InvariantCulture),
        "number" => double.Parse(value, CultureInfo.InvariantCulture),
        "boolean" => bool.Parse(value),
        _ => value
    };

    private async void Analyze(object sender, RoutedEventArgs e) => await Try(async () =>
    {
        if (job is null) throw new InvalidOperationException("請先匯入文件。");
        job = (await Post("goals", new { })).AsObject();
        Styles.ItemsSource = null;
        ClearChart();
        Goals.ItemsSource = job["goals"]!.AsArray().Select(goal => DescribeGoal(goal!)).ToArray();
        string reason = (string?)job["goal_fallback_reason"] switch
        {
            "missing_credentials" => "後端尚未收到 Gemini 金鑰",
            "model_error" => "Gemini 呼叫失敗",
            "no_valid_goals" => "Gemini 回傳的目標未通過資料驗證",
            _ => ""
        };
        Status.Text = Goals.Items.Count == 0 ? "沒有可繪圖的資料，請確認文件含有數值欄位。"
            : reason.Length > 0 ? $"{reason}。已列出本機分析目標，請選擇。"
            : "請選擇分析目標。";
    });

    private string DescribeGoal(JsonNode goal)
    {
        var table = job!["document"]!["tables"]![(int)goal["table"]!]!;
        string title = goal["title"]!.ToString();
        string kind = goal["kind"]!.ToString();
        if (kind is not ("trend" or "comparison" or "composition")) return $"{title} · {table["source"]}";

        var columns = table["columns"]!;
        string groups = columns[(int)goal["x"]!]!.ToString();
        int second = (int?)goal["second_group"] ?? -1;
        if (second >= 0) groups += "、" + columns[second];
        string operation = (string?)goal["aggregation"] switch
        {
            "mean" => "平均", "count" => "計數", "min" => "最小值", "max" => "最大值", _ => "加總"
        };
        return $"{title} · 依 {groups} 分組 · {columns[(int)goal["y"]!]}{operation}";
    }

    private async void GoalChanged(object sender, SelectionChangedEventArgs e)
    {
        if (Goals.SelectedIndex < 0) return;
        await Try(async () =>
        {
            Styles.ItemsSource = null;
            ClearChart();
            var response = await Post("goal", new { index = Goals.SelectedIndex });
            Styles.ItemsSource = response["styles"]!.AsArray().Select(style => styleNames[(string)style!]).ToArray();
            Status.Text = "選擇圖表樣式。";
        });
    }

    private async void StyleChanged(object sender, SelectionChangedEventArgs e)
    {
        if (Styles.SelectedItem is not string label) return;
        await Try(async () =>
        {
            chart = (await Post("chart", new { style = styleNames.First(pair => pair.Value == label).Key })).AsObject();
            Draw(chart);
            Tabs.SelectedIndex = 1;
            Status.Text = $"來源：{chart["source"]}";
        });
    }

    private void Label(string text, double x, double y)
    {
        var label = new TextBlock { Text = text, FontSize = 13, TextTrimming = TextTrimming.CharacterEllipsis, MaxWidth = Math.Max(40, 900-x) };
        Canvas.SetLeft(label, x);
        Canvas.SetTop(label, y);
        Plot.Children.Add(label);
    }

    private void Line(double x1, double y1, double x2, double y2, Brush brush, double width = 1) =>
        Plot.Children.Add(new Line { X1=x1, Y1=y1, X2=x2, Y2=y2, Stroke=brush, StrokeThickness=width });

    private void Box(double x, double y, double width, double height, Brush brush)
    {
        var box = new Rectangle { Width = width, Height = height, Fill = brush };
        Canvas.SetLeft(box, x);
        Canvas.SetTop(box, y);
        Plot.Children.Add(box);
    }

    private void Draw(JsonObject result)
    {
        Plot.Children.Clear();
        Label(result["title"]!.ToString(), 24, 15);
        Label($"{result["x"]} ／ {result["y"]}   ·   {result["source"]}", 24, 38);
        var points = result["points"]!.AsArray().Select(row => (X: row![0]!.ToString(), Y: (double)row[1]!)).ToArray();
        string style = result["style"]!.ToString();
        if (style == "pie")
        {
            DrawPie(points);
            return;
        }
        const double left = 140, right = 870, top = 85, bottom = 375;
        double min = Math.Min(0, points.Min(point => point.Y));
        double max = Math.Max(0, points.Max(point => point.Y));
        double span = max > min ? max-min : 1;
        bool bars = style == "bar";
        double Value(double number) => bars ? left + (number-min)/span*(right-left) : bottom - (number-min)/span*(bottom-top);
        double slot = (bars ? bottom-top : right-left) / points.Length;
        double[] numericX = style == "scatter" ? points.Select(point => double.Parse(point.X, CultureInfo.InvariantCulture)).ToArray() : [];
        double xMin = numericX.Length > 0 ? numericX.Min() : 0;
        double xMax = numericX.Length > 0 ? numericX.Max() : 0;
        double X(int i) => style == "scatter" ? left + (xMax == xMin ? .5 : (numericX[i]-xMin)/(xMax-xMin))*(right-left) : left+(i+.5)*slot;
        for (int tick=0; tick<=4; tick++)
        {
            double value = min+tick*span/4;
            double location = Value(value);
            if (bars) { Line(location, top, location, bottom, Brushes.Gainsboro); Label(value.ToString("G4"), location-10, bottom+8); }
            else { Line(left, location, right, location, Brushes.Gainsboro); Label(value.ToString("G4"), 68, location-8); }
        }
        var ink = Brushes.RoyalBlue;
        for (int i=0; i<points.Length; i++)
        {
            double x = X(i), y = Value(points[i].Y), zero = Value(0);
            bool showLabel = i % Math.Max(1, (int)Math.Ceiling(points.Length / 8d)) == 0;
            if (bars)
            {
                double row = top+i*slot;
                Box(Math.Min(y, zero), row+slot*.15, Math.Abs(y-zero), slot*.7, ink);
                if (showLabel) Label(points[i].X[..Math.Min(18, points[i].X.Length)], 12, row);
            }
            else if (style is "column" or "histogram")
                Box(x-slot*.35, Math.Min(y, zero), slot*.7, Math.Abs(y-zero), ink);
            else
            {
                if (style == "line" && i>0) Line(X(i-1), Value(points[i-1].Y), x, y, ink, 2);
                Box(x-2, y-2, 4, 4, ink);
            }
            if (!bars && style != "scatter" && showLabel)
                Label(points[i].X[..Math.Min(12, points[i].X.Length)], x-24, bottom+8);
        }
        if (style == "scatter")
            for (int tick=0; tick<=4; tick++)
                Label((xMin+(xMax-xMin)*tick/4).ToString("G4"), left+(right-left)*tick/4-10, bottom+8);
    }

    private void DrawPie((string X, double Y)[] points)
    {
        Brush[] colors = [Brushes.RoyalBlue, Brushes.SeaGreen, Brushes.DarkOrange, Brushes.MediumVioletRed,
            Brushes.DarkCyan, Brushes.Indigo, Brushes.SlateGray, Brushes.Firebrick];
        double total = points.Sum(point => point.Y);
        double angle = -Math.PI / 2;
        var center = new Point(250, 240);
        Point Edge(double radians) => new(center.X+145*Math.Cos(radians), center.Y+145*Math.Sin(radians));
        for (int i=0; i<points.Length; i++)
        {
            var color = colors[i%colors.Length];
            double sweep = 2*Math.PI*points[i].Y/total;
            if (sweep > 0)
            {
                var figure = new PathFigure { StartPoint = center, IsClosed = true };
                figure.Segments.Add(new LineSegment(Edge(angle), true));
                figure.Segments.Add(new ArcSegment(Edge(angle+sweep/2), new Size(145,145), 0, false, SweepDirection.Clockwise, true));
                figure.Segments.Add(new ArcSegment(Edge(angle+sweep), new Size(145,145), 0, false, SweepDirection.Clockwise, true));
                Plot.Children.Add(new System.Windows.Shapes.Path { Fill=color, Data=new PathGeometry(new[] { figure }) });
            }
            angle += sweep;
            if (i < 15)
            {
                Box(440, 85+i*20, 12, 12, color);
                Label($"{points[i].X}  {points[i].Y/total:P1}", 460, 82+i*20);
            }
        }
    }

    private void ExportPng(object sender, RoutedEventArgs e)
    {
        if (chart is null) return;
        var dialog = new SaveFileDialog { Filter="PNG|*.png", FileName="chart.png" };
        if (dialog.ShowDialog(this) != true) return;
        try
        {
            var bitmap = new RenderTargetBitmap(900, 440, 96, 96, PixelFormats.Pbgra32);
            bitmap.Render(Plot);
            var encoder = new PngBitmapEncoder();
            encoder.Frames.Add(BitmapFrame.Create(bitmap));
            using var file = File.Create(dialog.FileName);
            encoder.Save(file);
        }
        catch (Exception error) { Status.Text = error.Message; }
    }

    private void ExportCsv(object sender, RoutedEventArgs e)
    {
        if (chart is null) return;
        var dialog = new SaveFileDialog { Filter="CSV|*.csv", FileName="chart.csv" };
        if (dialog.ShowDialog(this) != true) return;
        static string Cell(string value) => "\"" + value.Replace("\"", "\"\"") + "\"";
        try
        {
            var rows = chart["points"]!.AsArray().Select(point => $"{Cell(point![0]!.ToString())},{Cell(point[1]!.ToString())}");
            File.WriteAllLines(dialog.FileName, new[] { $"{Cell(chart["x"]!.ToString())},{Cell(chart["y"]!.ToString())}" }.Concat(rows), new UTF8Encoding(true));
        }
        catch (Exception error) { Status.Text = error.Message; }
    }
}
