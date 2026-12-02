"""Integration tests for the local document workflow and its extension contract."""
import json
import os
import sqlite3
import shutil
import tempfile
import unittest
from contextlib import closing
from decimal import Decimal, DivisionByZero
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import workflow
from arithmetic import calculate
from main import app
from integration_samples import excel_sample, pdf_sample, word_sample, word_text_sample

LIVE = os.getenv("RUN_LIVE_GEMINI") == "1"


class ArithmeticTests(unittest.TestCase):
    def test_four_operations_and_divide_by_zero(self):
        for operator, left, right, expected in [
            ("+", 0.1, 0.2, "0.3"), ("-", 10, 1.25, "8.75"),
            ("*", 19.99, 3, "59.97"), ("/", 5, 2, "2.5"),
        ]:
            with self.subTest(operator=operator):
                self.assertEqual(calculate(operator, left, right), Decimal(expected))
        with self.assertRaises(DivisionByZero):
            calculate("/", 1, 0)


class DocumentWorkflow(unittest.TestCase):
    def setUp(self):
        if not self._testMethodName.startswith("test_live_"):
            self.enterContext(patch.dict(os.environ, {
                "GOOGLE_API_KEY": "", "GEMINI_API_KEY": "", "GOOGLE_GENAI_USE_VERTEXAI": "",
            }))
        workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        skills = workspace / "skills"
        shutil.copytree(workflow.SKILLS, skills)
        self.enterContext(patch.object(workflow, "SKILLS", skills))
        self.enterContext(patch.object(workflow, "JOBS", workspace / "jobs"))
        self.client = self.enterContext(TestClient(app))

    def result(self, response, status=200):
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def import_sample(self):
        self.assertIn("csv", {item["id"] for item in self.result(self.client.get("/extensions"))})
        sample = (workflow.ROOT / "examples" / "sales.csv").read_bytes()
        return self.result(self.client.post(
            "/jobs?reader=csv", files={"file": ("sales.csv", sample, "text/csv")}))

    def test_builtin_readers_extract_tables_and_sources(self):
        cases = [
            ("report.pdf", pdf_sample, "pdf", ["Region", "Revenue"], ["North", 1200], "第 1 頁"),
            ("report.docx", word_sample, "word", ["部門", "營收"], ["北區", 1200], "Word 表格 1"),
            ("report.xlsx", excel_sample, "excel", ["部門", "營收"], ["北區", 1200], "銷售!A1:B2"),
        ]
        for name, sample, reader, columns, row, source in cases:
            with self.subTest(reader=reader):
                response = self.client.post("/jobs", files={
                    "file": (name, sample(), "application/octet-stream"),
                })
                if response.status_code != 200:
                    logs = [log.read_text(errors="replace") for log in workflow.JOBS.glob("*/worker.log")]
                    self.fail(f"{response.status_code}: {response.text}\n" + "\n".join(logs))
                imported = response.json()
                self.assertEqual(imported["reader"], reader)
                table, = imported["document"]["tables"]
                self.assertEqual(table["columns"], columns)
                self.assertEqual(table["rows"], [row])
                self.assertIn(source, table["source"])

    def test_import_transform_select_and_render(self):
        imported = self.import_sample()
        self.assertEqual(imported["state"], "review")
        self.assertEqual(imported["document"]["tables"][0]["columns"], ["月份", "部門", "營收"])
        self.assertEqual(imported["document"]["tables"][0]["rows"][0], ["2026-01", "北區", 1200])
        job = f"/jobs/{imported['id']}"
        self.result(self.client.post(f"{job}/chart", json={"style": "line"}), 409)

        invalid = {"script": "scale", "parameters": {"column": "missing", "factor": 2}}
        self.result(self.client.post(f"{job}/transform", json=invalid), 422)
        self.assertEqual(self.result(self.client.get(job)), imported)

        valid = {"script": "scale", "parameters": {"column": "營收", "factor": 2}}
        transformed = self.result(self.client.post(f"{job}/transform", json=valid))
        self.assertEqual(transformed["version"], 2)
        self.assertEqual(transformed["document"]["tables"][0]["rows"][0][2], 2400)
        self.assertEqual(transformed["history"][-1]["input_version"], 1)

        suggestions = [
            workflow.Goal(title="月營收", table=0, kind="trend", x=0, y=2),
            workflow.Goal(title="欄位超出範圍", table=0, kind="trend", x=0, y=10),
        ]
        with patch.dict(os.environ, {"GOOGLE_API_KEY": "test-placeholder"}), \
                patch.object(workflow, "suggest", return_value=suggestions) as suggest:
            analyzed = self.result(self.client.post(f"{job}/goals"))
            suggest.assert_awaited_once()
            self.assertEqual(suggest.await_args.args[0]["document"], transformed["document"])
        self.assertEqual(analyzed["state"], "goals")
        self.assertEqual([goal["title"] for goal in analyzed["goals"]], ["月營收"])
        self.result(self.client.post(f"{job}/chart", json={"style": "line"}), 409)

        styles = self.result(self.client.post(f"{job}/goal", json={"index": 0}))
        self.assertEqual(styles["styles"], ["line", "column"])
        self.result(self.client.post(f"{job}/chart", json={"style": "scatter"}), 422)
        chart = self.result(self.client.post(f"{job}/chart", json={"style": "line"}))
        self.assertEqual(chart["points"], [["2026-01", 4300], ["2026-02", 5200]])
        self.assertEqual(chart["source"], imported["document"]["tables"][0]["source"])
        saved = self.result(self.client.get(job))
        self.assertEqual(saved["state"], "charted")
        self.assertEqual(saved["chart"], chart)

        reset = self.result(self.client.post(f"{job}/transform", json=valid))
        self.assertEqual(reset["version"], 3)
        self.assertEqual(reset["state"], "review")
        self.assertNotIn("chart", reset)
        self.result(self.client.post(f"{job}/chart", json={"style": "line"}), 409)

    def test_without_gemini_keeps_goals_and_styles_available(self):
        imported = self.import_sample()
        job = f"/jobs/{imported['id']}"
        with patch.dict(os.environ, {}, clear=True):
            analyzed = self.result(self.client.post(f"{job}/goals"))
        self.assertEqual(analyzed["goal_source"], "local")
        index = next(i for i, goal in enumerate(analyzed["goals"]) if goal["kind"] == "trend")
        styles = self.result(self.client.post(f"{job}/goal", json={"index": index}))
        self.assertEqual(styles["styles"], ["line", "column"])
        chart = self.result(self.client.post(f"{job}/chart", json={"style": "line"}))
        self.assertEqual(chart["points"], [["2026-01", 2150], ["2026-02", 2600]])

    def test_selected_goal_automatically_groups_two_columns(self):
        imported = self.import_sample()
        job = f"/jobs/{imported['id']}"
        goal = workflow.Goal(title="每月各部門平均營收", table=0, kind="comparison",
                             x=0, y=2, second_group=1, aggregation="mean")
        with patch.dict(os.environ, {"GOOGLE_API_KEY": "test-placeholder"}), \
                patch.object(workflow, "suggest", return_value=[goal]), \
                patch.object(workflow, "prepare_points", wraps=workflow.prepare_points) as group_script:
            analyzed = self.result(self.client.post(f"{job}/goals"))
            self.assertEqual(analyzed["goals"][0]["second_group"], 1)
            group_script.assert_not_called()
            self.assertEqual(self.result(self.client.post(f"{job}/goal", json={"index": 0}))["styles"],
                             ["bar", "column"])
            group_script.assert_called_once()
            chart = self.result(self.client.post(f"{job}/chart", json={"style": "bar"}))
            group_script.assert_called_once()
        self.assertEqual(chart["points"], [
            ["2026-01／北區", 1200], ["2026-02／北區", 1500],
            ["2026-01／南區", 950], ["2026-02／南區", 1100],
        ])
        saved = self.result(self.client.get(job))
        self.assertEqual(saved["document"], imported["document"])
        self.assertNotIn("aggregate", [item["id"] for item in self.result(self.client.get("/extensions"))])

    def test_network_reader_exports_same_document_contract(self):
        adapter = workflow.SKILLS / "reading" / "network" / "sample"
        adapter.mkdir()
        (adapter / "manifest.json").write_text(json.dumps({
            "id": "sample-network", "version": "1.0", "kind": "reader",
            "input": "url", "entry": "read.py", "suffixes": [],
        }), encoding="utf-8")
        (adapter / "read.py").write_text(
            'def run(request):\n'
            '    return {"tables": [], "text": [{"source": request["url"], '
            '"text": "Monthly sales: 1200"}], "warnings": []}\n',
            encoding="utf-8",
        )
        catalog = {item["id"]: item["family"] for item in self.result(self.client.get("/extensions"))}
        self.assertEqual({key: catalog[key] for key in ("text", "sqlite", "https", "scale")},
                         {"text": "file", "sqlite": "database", "https": "network", "scale": "processing"})
        url = "https://example.com/sales"
        self.result(self.client.post("/jobs?reader=text", data={"url": url}), 422)
        self.result(self.client.post("/jobs", data={"url": "https://127.0.0.1/"}), 422)
        result = self.result(self.client.post("/jobs?reader=sample-network", data={"url": url}))
        self.assertEqual(result["source_family"], "network")
        self.assertEqual(result["document"]["text"], [{"source": url, "text": "Monthly sales: 1200"}])

    def test_sqlite_reader_then_independent_processing_and_chart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sales.sqlite3"
            with closing(sqlite3.connect(path)) as connection:
                connection.execute('CREATE TABLE "monthly sales" (月份 TEXT, 營收 INTEGER)')
                connection.executemany('INSERT INTO "monthly sales" VALUES (?, ?)', [
                    ("2026-01", 1200), ("2026-02", 1500), ("2026-01", 950),
                ])
                connection.commit()
            imported = self.result(self.client.post("/jobs", files={
                "file": ("sales.sqlite3", path.read_bytes()),
            }))
        self.assertEqual(imported["reader"], "sqlite")
        self.assertEqual(imported["source_family"], "database")
        table, = imported["document"]["tables"]
        self.assertEqual(table["columns"], ["月份", "營收"])
        self.assertEqual(table["source"], "SQLite 表格 monthly sales")
        job = f"/jobs/{imported['id']}"
        self.result(self.client.post(f"{job}/transform", json={
            "script": "scale", "parameters": {"column": "營收", "factor": 2},
        }))
        with patch.dict(os.environ, {}, clear=True):
            analyzed = self.result(self.client.post(f"{job}/goals"))
        index = next(i for i, goal in enumerate(analyzed["goals"]) if goal["kind"] == "trend")
        self.result(self.client.post(f"{job}/goal", json={"index": index}))
        chart = self.result(self.client.post(f"{job}/chart", json={"style": "line"}))
        self.assertEqual(chart["points"], [["2026-01", 4300], ["2026-02", 3000]])
        self.assertEqual(chart["source"], table["source"])

    def test_one_extraction_endpoint_accepts_table_only_and_mixed_sources(self):
        csv = (workflow.ROOT / "examples" / "sales.csv").read_bytes()
        for name, sample, expected_kinds in [
            ("sales.csv", csv, {"table_header", "table_row"}),
            ("sales.docx", word_sample("本報告的營收單位為元。"), {"text", "table_header", "table_row"}),
        ]:
            with self.subTest(file=name):
                async def propose(job, blocks):
                    self.assertEqual({block["kind"] for block in blocks}, expected_kinds)
                    model_rows = []
                    for block in blocks:
                        if block["kind"] == "table_row":
                            values = json.loads(block["text"])
                            evidence = [{"block": block["id"], "quote": block["text"]}]
                            if name.endswith(".docx"):
                                paragraph = next(block for block in blocks if block["kind"] == "text")
                                evidence.append({"block": paragraph["id"], "quote": paragraph["text"]})
                            model_rows.append({"values": values, "evidence": evidence})
                    return workflow.Extraction.model_validate({"tables": [{
                        "title": "營收明細",
                        "columns": job["document"]["tables"][0]["columns"],
                        "rows": model_rows,
                    }]})

                with patch.dict(os.environ, {"GOOGLE_API_KEY": "test-placeholder"}), \
                        patch.object(workflow, "extract_candidates", side_effect=propose):
                    preview = self.result(self.client.post("/jobs", files={"file": (name, sample)}))
                job = f"/jobs/{preview['id']}"
                self.assertEqual(preview["extraction_status"], "ready")
                candidate, = preview["candidates"]
                self.assertEqual(candidate["rows"], preview["document"]["tables"][0]["rows"])
                self.assertIn("資料列 1", candidate["evidence"][0][0]["source"])
                if name.endswith(".docx"):
                    self.assertEqual(candidate["evidence"][0][1]["source"], "Word 段落 1")
                confirmed = self.result(self.client.post(f"{job}/confirm-extraction", json={"index": 0}))
                self.assertEqual(len(confirmed["document"]["tables"]), 2)

    def test_text_extraction_requires_confirmation_and_rejects_invented_values(self):
        text = (workflow.ROOT / "examples" / "sales-narrative.txt").read_text(encoding="utf-8")
        for name, sample, source in [("sales.txt", text.encode(), "文字第 2 行"),
                                     ("sales.docx", word_text_sample(text), "Word 段落 2")]:
            with self.subTest(file=name):
                self.check_text_extraction(name, sample, source)

    def check_text_extraction(self, name, sample, source):
        extraction = workflow.Extraction.model_validate({"tables": [{
            "title": "月營收", "columns": ["月份", "營收（元）"],
            "rows": [
                {"values": ["2026-01", 120000], "evidence": [
                    {"block": 1, "quote": "2026-01 的營收為 120000 元。"}]},
                {"values": ["2026-02", 150000], "evidence": [
                    {"block": 2, "quote": "2026-02 的營收為 150000 元。"}]},
                {"values": ["2026-03", 999999], "evidence": [
                    {"block": 3, "quote": "2026-03 的營收為 135000 元。"}]},
                {"values": ["2026-04", 150000], "evidence": [
                    {"block": 2, "quote": "2026-04 的營收為 150000 元。"}]},
            ],
        }]})
        with patch.dict(os.environ, {"GOOGLE_API_KEY": "test-placeholder"}), \
                patch.object(workflow, "extract_candidates", return_value=extraction):
            preview = self.result(self.client.post("/jobs", files={"file": (name, sample)}))
        job = f"/jobs/{preview['id']}"
        self.assertEqual(preview["extraction_status"], "ready")
        self.assertEqual(len(preview["candidates"][0]["rows"]), 2)
        self.assertEqual(preview["candidates"][0]["evidence"][0][0]["source"], source)
        self.assertEqual(preview["document"]["tables"], [])
        self.result(self.client.post(f"{job}/goals"), 422)
        confirmed = self.result(self.client.post(f"{job}/confirm-extraction", json={"index": 0}))
        self.assertEqual(confirmed["version"], 2)
        self.assertEqual(confirmed["candidates"], [])
        with patch.dict(os.environ, {}, clear=True):
            goals = self.result(self.client.post(f"{job}/goals"))["goals"]
        index = next(i for i, goal in enumerate(goals) if goal["kind"] == "trend")
        self.result(self.client.post(f"{job}/goal", json={"index": index}))
        chart = self.result(self.client.post(f"{job}/chart", json={"style": "line"}))
        self.assertEqual(chart["points"], [["2026-01", 120000], ["2026-02", 150000]])
        self.assertIn(source, chart["source"])

    @unittest.skipUnless(LIVE, "set RUN_LIVE_GEMINI=1 to exercise Google ADK")
    def test_live_extraction_from_mixed_word_document(self):
        content = word_sample("本報告的營收單位為元。")
        preview = self.result(self.client.post("/jobs", files={"file": ("mixed.docx", content)}))
        records = [(candidate, index) for candidate in preview["candidates"]
                   for index, row in enumerate(candidate["rows"]) if "北區" in row and 1200 in row]
        self.assertTrue(records)
        candidate, index = records[0]
        self.assertTrue(any("Word 表格 1／資料列 1" in reference["source"]
                            for reference in candidate["evidence"][index]))

    @unittest.skipUnless(LIVE, "set RUN_LIVE_GEMINI=1 to exercise Google ADK")
    def test_live_text_extraction_and_chart(self):
        sample = (workflow.ROOT / "examples" / "sales-narrative.txt").read_bytes()
        preview = self.result(self.client.post("/jobs", files={"file": ("sales.txt", sample)}))
        job = f"/jobs/{preview['id']}"
        self.assertTrue(preview["candidates"])
        confirmed = self.result(self.client.post(f"{job}/confirm-extraction", json={"index": 0}))
        self.assertEqual(len(confirmed["document"]["tables"][0]["rows"]), 3)
        analyzed = self.result(self.client.post(f"{job}/goals"))
        self.assertEqual(analyzed["goal_source"], "gemini")
        index = next(i for i, goal in enumerate(analyzed["goals"]) if goal["kind"] == "trend")
        self.result(self.client.post(f"{job}/goal", json={"index": index}))
        chart = self.result(self.client.post(f"{job}/chart", json={"style": "line"}))
        self.assertEqual(chart["points"], [["2026-01", 120000], ["2026-02", 150000], ["2026-03", 135000]])

    @unittest.skipUnless(LIVE, "set RUN_LIVE_GEMINI=1 to exercise Google ADK")
    def test_live_adk_document_to_chart(self):
        self.assertTrue(os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY"),
                        "Set the Gemini API key in the environment.")
        imported = self.import_sample()
        job = f"/jobs/{imported['id']}"
        analyzed = self.result(self.client.post(f"{job}/goals"))
        self.assertEqual(analyzed["goal_source"], "gemini")
        self.assertTrue(analyzed["goals"], "Gemini returned no valid goals for the sample.")
        styles = self.result(self.client.post(f"{job}/goal", json={"index": 0}))
        chart = self.result(self.client.post(f"{job}/chart", json={"style": styles["styles"][0]}))
        self.assertTrue(chart["points"])
        self.assertEqual(chart["source"], imported["document"]["tables"][0]["source"])
        self.assertEqual(self.result(self.client.get(job))["state"], "charted")


if __name__ == "__main__":
    unittest.main()
