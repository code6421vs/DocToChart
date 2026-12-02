import asyncio
import json
import math
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Literal
from uuid import uuid4

from skills.processing.extraction import Extraction, source_blocks, validated_tables
from skills.processing.grouping import GROUPED_KINDS, chart_groups, prepare_points
from fastapi import File, Form, HTTPException, UploadFile
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent
SKILLS = ROOT / "skills"
JOBS = ROOT / "jobs"
locks = defaultdict(asyncio.Lock)

def load_harness(path):
    document = path.read_text(encoding="utf-8-sig")
    settings = re.search(r"(?ms)^```json[^\S\n]*\n(.*?)^\x60\x60\x60[^\S\n]*$", document)
    if not settings:
        raise ValueError(f"{path.name} 缺少 JSON 流程設定區塊")
    try:
        policy = json.loads(settings.group(1))
        for action in ("transform", "goals", "select_goal", "chart"):
            states = policy["allowed_states"][action]
            if not isinstance(states, list) or not states or any(
                    state not in {"review", "goals", "styles", "charted"} for state in states):
                raise ValueError(f"無效的操作狀態：{action}")
        for step in ("extension", "model"):
            seconds = policy["timeouts_seconds"][step]
            if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
                raise ValueError(f"無效的逾時秒數：{step}")
        for kind, styles in policy["charts"].items():
            if (kind not in {"trend", "comparison", "relationship", "composition", "distribution"}
                    or not isinstance(styles, list) or not styles
                    or any(style not in {"line", "column", "bar", "scatter", "pie", "histogram"} for style in styles)):
                raise ValueError(f"無效的圖表設定：{kind}")
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise ValueError(f"{path.name} 流程設定錯誤：{error}") from error
    instruction = document[settings.end():].strip()
    if not instruction:
        raise ValueError(f"{path.name} 缺少 Agent 指令")
    return policy, instruction


POLICY, AGENT_INSTRUCTION = load_harness(ROOT / "HARNESS.md")
CHARTS = POLICY["charts"]
ANALYSIS_INSTRUCTION, _, EXTRACTION_INSTRUCTION = AGENT_INSTRUCTION.partition("\n## 資料擷取\n")

def extensions():
    items = {}
    for skill, pattern, kind in (
        ("reading", "*/*/manifest.json", "reader"),
        ("processing", "*/manifest.json", "script"),
    ):
        root = SKILLS / skill
        if not (root / "SKILL.md").is_file():
            continue
        for manifest in sorted(root.glob(pattern)):
            try:
                item = json.loads(manifest.read_text(encoding="utf-8-sig"))
                folder = manifest.parent.resolve()
                entry = (folder / item["entry"]).resolve()
                family = manifest.relative_to(root).parts[0] if kind == "reader" else "processing"
                if item["kind"] != kind or not re.fullmatch(r"[a-z][a-z0-9-]*", item["id"]):
                    continue
                if not isinstance(item["version"], str) or not item.get("enabled", True):
                    continue
                if kind == "reader":
                    if family not in {"file", "network", "database"}:
                        continue
                    if family == "network" and item.get("input") != "url":
                        continue
                    if not isinstance(item["suffixes"], list) or not all(
                            isinstance(suffix, str) and suffix.startswith(".") for suffix in item["suffixes"]):
                        continue
                elif any(parameter_type not in {"string", "integer", "number", "boolean"}
                         for parameter_type in item.get("parameters", {}).values()):
                    continue
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                continue
            if (item["id"] not in items and folder.is_relative_to(root.resolve())
                    and entry.is_relative_to(folder) and entry.is_file()):
                items[item["id"]] = ({**item, "family": family}, entry)
    return items


def save(folder, job):
    temporary = folder / "state.tmp"
    temporary.write_text(json.dumps(job, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    temporary.replace(folder / "state.json")

def load(job_id):
    if not re.fullmatch("[0-9a-f]{32}", job_id):
        raise HTTPException(404, "找不到工作")
    folder = JOBS / job_id
    path = folder / "state.json"
    if not path.exists():
        raise HTTPException(404, "找不到工作")
    return folder, json.loads(path.read_text(encoding="utf-8"))

def require(job, action):
    if job["state"] not in POLICY["allowed_states"][action]:
        raise HTTPException(409, "操作與目前工作狀態不符")

async def run_extension(folder, entry, payload):
    request = folder / "request.json"
    output = folder / "output.json"
    output.unlink(missing_ok=True)
    request.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    environment = {key: value for key, value in os.environ.items()
                   if key.upper() not in {"GOOGLE_API_KEY", "GEMINI_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS"}}
    with (folder / "worker.log").open("wb") as log:
        process = await asyncio.create_subprocess_exec(
            sys.executable, str(ROOT / "worker.py"), str(entry), str(request), str(output),
            cwd=entry.parent, env=environment, stdout=log, stderr=log)
        try:
            await asyncio.wait_for(process.wait(), POLICY["timeouts_seconds"]["extension"])
        except (TimeoutError, asyncio.CancelledError):
            if process.returncode is None:
                process.kill()
                await process.wait()
            raise
    if process.returncode or not output.exists() or output.stat().st_size > 32_000_000:
        raise HTTPException(422, "套件執行失敗或結果過大，詳見工作目錄 worker.log")
    return json.loads(output.read_text(encoding="utf-8"))

def check_document(document):
    try:
        for table in document["tables"]:
            columns = table["columns"]
            if (not isinstance(columns, list) or not columns
                    or not all(isinstance(column, str) and column.strip() for column in columns)
                    or len(set(columns)) != len(columns)
                    or not isinstance(table["source"], str) or not table["source"]):
                raise ValueError()
            for row in table["rows"]:
                if len(row) != len(columns) or any(
                        value is not None and type(value) not in (str, int, float, bool) for value in row):
                    raise ValueError()
        return document
    except (KeyError, TypeError, ValueError):
        raise HTTPException(422, "套件輸出的文件資料格式不符")

def list_extensions():
    return [item for item, _ in extensions().values()]

def get_job(job_id: str):
    return load(job_id)[1]

async def upload(file: UploadFile | None = File(None), url: str | None = Form(None),
                 reader: str | None = None, family: Literal["file", "database"] | None = None):
    if (file is None) == (url is None):
        raise HTTPException(422, "請提供一個檔案或一個網址")
    if url is not None:
        return await import_network(url, reader or "https")
    suffix = Path(file.filename or "").suffix.lower()
    choices = [(item, entry) for item, entry in extensions().values()
               if item["kind"] == "reader" and suffix in item["suffixes"]
               and (family is None or item["family"] == family)]
    if reader:
        choices = [choice for choice in choices if choice[0]["id"] == reader]
    if len(choices) != 1:
        raise HTTPException(409, {"message": "找不到可用 Skill 或需指定 Skill",
                                  "readers": [item["id"] for item, _ in choices]})
    data = await file.read(32_000_001)
    if len(data) > 32_000_000:
        raise HTTPException(413, "文件超過 32 MB")
    item, entry = choices[0]
    job_id = uuid4().hex
    folder = JOBS / job_id
    folder.mkdir(parents=True)
    source = folder / ("source" + suffix)
    source.write_bytes(data)
    return await read_source(folder, job_id, item, entry, {"path": str(source)})


async def import_network(url, reader):
    selected = extensions().get(reader)
    if not selected or selected[0]["family"] != "network" or selected[0].get("input") != "url":
        raise HTTPException(422, "找不到可用的網路讀取 Skill")
    if not url.startswith("https://") or len(url) > 2048:
        raise HTTPException(422, "請輸入公開 HTTPS 網址")
    item, entry = selected
    job_id = uuid4().hex
    folder = JOBS / job_id
    folder.mkdir(parents=True)
    return await read_source(folder, job_id, item, entry, {"url": url})


async def read_source(folder, job_id, item, entry, payload):
    try:
        document = check_document(await run_extension(folder, entry, payload))
    except TimeoutError:
        raise HTTPException(504, "讀取逾時")
    job = {"id": job_id, "state": "review", "version": 1, "document": document,
           "reader": item["id"], "source_family": item["family"],
           "history": [{"id": item["id"], "version": item["version"]}]}
    await populate_candidates(job)
    save(folder, job)
    return job


class Transform(BaseModel):
    script: str
    parameters: dict

async def transform(job_id: str, request: Transform):
    async with locks[job_id]:
        folder, job = load(job_id)
        require(job, "transform")
        extension = extensions().get(request.script)
        if extension is None or extension[0]["kind"] != "script":
            raise HTTPException(404, "找不到後處理腳本")
        item, entry = extension
        schema = item.get("parameters", {})
        types = {"string": str, "integer": int, "number": (int, float), "boolean": bool}
        if schema.keys() != request.parameters.keys() or any(
                type(request.parameters[name]) not in (expected if isinstance(expected, tuple) else (expected,))
                for name, kind in schema.items() for expected in [types[kind]]):
            raise HTTPException(422, "腳本參數格式不符")
        try:
            updated = check_document(await run_extension(folder, entry, {
                "document": job["document"], "parameters": request.parameters}))
        except TimeoutError:
            raise HTTPException(504, "腳本逾時")
        (folder / f"document-{job['version']}.json").write_text(
            json.dumps(job["document"], ensure_ascii=False), encoding="utf-8")
        job["history"].append({"id": item["id"], "version": item["version"],
                               "parameters": request.parameters, "input_version": job["version"]})
        job.update(document=updated, version=job["version"] + 1, state="review")
        for key in ("goals", "goal", "chart", "prepared_points", "goal_source", "goal_fallback_reason"):
            job.pop(key, None)
        save(folder, job)
        return job

class Goal(BaseModel):
    title: str
    table: int
    kind: Literal["trend", "comparison", "relationship", "composition", "distribution"]
    x: int
    y: int
    aggregation: Literal["sum", "mean", "count", "min", "max"] = "sum"
    second_group: int = -1

class Suggestions(BaseModel):
    goals: list[Goal]

def numeric(value):
    return type(value) in (int, float) and math.isfinite(value)

def grouped_inputs(document, goal):
    if goal.kind not in CHARTS or min(goal.table, goal.x, goal.y) < 0:
        return {}, False
    tables = document["tables"]
    if goal.table >= len(tables):
        return {}, False
    table = tables[goal.table]
    keys = [goal.x]
    if goal.second_group != -1:
        if goal.kind != "comparison" or goal.second_group < 0:
            return {}, False
        keys.append(goal.second_group)
    indexes = [*keys, goal.y]
    if len(set(indexes)) != len(indexes) or max(indexes) >= len(table["columns"]):
        return {}, False
    pairs = ((tuple(row[index] for index in keys), row[goal.y])
             for row in table["rows"] if numeric(row[goal.y]))
    already_grouped = bool(table.get("aggregation"))
    return chart_groups(pairs, goal.kind, goal.aggregation, already_grouped), already_grouped


def valid_goal(document, goal):
    if goal.kind in GROUPED_KINDS:
        groups, _ = grouped_inputs(document, goal)
        return bool(groups)
    return bool(values(document, goal))


def values(document, goal):
    if goal.kind in GROUPED_KINDS:
        groups, already_grouped = grouped_inputs(document, goal)
        return prepare_points(groups, goal.kind, goal.aggregation, already_grouped)
    if goal.second_group != -1 or goal.aggregation != "sum":
        return []
    if goal.kind not in CHARTS or min(goal.table, goal.x, goal.y) < 0:
        return []
    try:
        table = document["tables"][goal.table]
        if max(goal.x, goal.y) >= len(table["columns"]):
            return []
    except IndexError:
        return []
    pairs = [(row[goal.x], row[goal.y]) for row in table["rows"] if numeric(row[goal.y])]
    if goal.kind == "distribution":
        if goal.x != goal.y:
            return []
        sample = [y for _, y in pairs]
        if len(sample) < 2:
            return []
        low, high = min(sample), max(sample)
        width = (high - low) / 8
        if not width:
            return [[str(low), len(sample)]]
        counts = [0] * 8
        for value in sample:
            counts[min(7, int((value - low) / width))] += 1
        return [[f"{low+i*width:.4g}–{low+(i+1)*width:.4g}", count] for i, count in enumerate(counts)]
    if goal.x == goal.y:
        return []
    if goal.kind == "relationship":
        return [[x, y] for x, y in pairs if numeric(x)]
    return []

async def structured_agent(job, name, instruction, schema, payload):
    from google.adk.agents import Agent
    from google.adk.runners import InMemoryRunner
    from google.genai import types

    agent = Agent(name=name, model=os.getenv("GEMINI_MODEL", "gemini-3.1-pro-preview"),
                  instruction=instruction, output_schema=schema)
    async with InMemoryRunner(agent=agent, app_name="documents") as runner:
        session = await runner.session_service.create_session(app_name="documents", user_id=job["id"])
        async for event in runner.run_async(user_id=job["id"], session_id=session.id,
                new_message=types.Content(role="user", parts=[types.Part(text=json.dumps(payload, ensure_ascii=False))])):
            if event.is_final_response() and event.content:
                response = "".join(part.text or "" for part in event.content.parts if not part.thought)
                if response:
                    return schema.model_validate_json(response)
    raise ValueError("Empty Agent response")


async def suggest(job):
    summary = [{"table": i, "columns": table["columns"],
                "samples": [[value[:160] if isinstance(value, str) else value for value in row]
                            for row in table["rows"][:8]], "source": table["source"],
                "aggregation": table.get("aggregation")}
               for i, table in enumerate(job["document"]["tables"][:50])]
    result = await structured_agent(job, "document_analyst", ANALYSIS_INSTRUCTION, Suggestions, summary)
    return result.goals

async def extract_candidates(job, blocks):
    return await structured_agent(job, "document_extractor", EXTRACTION_INSTRUCTION, Extraction, blocks)


def has_model_credentials():
    return bool(os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
                or os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").lower() == "true")


async def populate_candidates(job):
    job["candidates"] = []
    blocks = source_blocks(job["document"])
    if not blocks:
        job["extraction_status"] = "empty"
        return
    if not has_model_credentials():
        job["extraction_status"] = "missing_credentials"
        return
    if sum(len(block["text"]) for block in blocks) > 80_000:
        job["extraction_status"] = "too_large"
        return
    try:
        result = await asyncio.wait_for(extract_candidates(job, blocks), POLICY["timeouts_seconds"]["model"])
        job["candidates"] = validated_tables(result, blocks)
    except Exception as error:
        print(f"Extraction failed: {type(error).__name__}", file=sys.stderr)
        job["extraction_status"] = "model_error"
        return
    job["extraction_status"] = "ready" if job["candidates"] else "empty"


def local_goals(document):
    candidates = []
    for table_index, table in enumerate(document["tables"]):
        columns = table["columns"]
        for y, metric in enumerate(columns):
            if not any(numeric(row[y]) for row in table["rows"]):
                continue
            for x, dimension in enumerate(columns):
                if x == y:
                    continue
                if any(isinstance(row[x], str) for row in table["rows"]):
                    choices = [("trend", f"{metric}隨{dimension}的趨勢"),
                               ("comparison", f"依{dimension}比較{metric}")]
                elif any(numeric(row[x]) for row in table["rows"]):
                    choices = [("relationship", f"{dimension}與{metric}的關係")] if x < y else []
                else:
                    choices = []
                for kind, title in choices:
                    goal = Goal(title=title, table=table_index, kind=kind, x=x, y=y)
                    if valid_goal(document, goal):
                        candidates.append(goal)
                        if len(candidates) == 12:
                            return candidates
            goal = Goal(title=f"{metric}分布", table=table_index, kind="distribution", x=y, y=y)
            if valid_goal(document, goal):
                candidates.append(goal)
                if len(candidates) == 12:
                    return candidates
    return candidates


async def goals(job_id: str):
    async with locks[job_id]:
        folder, job = load(job_id)
        require(job, "goals")
        if not job["document"]["tables"]:
            raise HTTPException(422, "請先擷取並確認候選資料，或匯入含表格的文件")
        proposed = []
        reason = "missing_credentials"
        try:
            if has_model_credentials():
                proposed = await asyncio.wait_for(suggest(job), POLICY["timeouts_seconds"]["model"])
                reason = "no_valid_goals"
        except Exception as error:
            reason = "model_error"
            detail = f" ({error.name})" if isinstance(error, ModuleNotFoundError) else ""
            print(f"Agent call failed: {type(error).__name__}{detail}", file=sys.stderr)
        valid = [goal for goal in proposed if valid_goal(job["document"], goal)]
        job["goal_source"] = "gemini" if valid else "local"
        job["goal_fallback_reason"] = None if valid else reason
        if not valid:
            valid = local_goals(job["document"])
        job["goals"] = [goal.model_dump() for goal in valid]
        job.pop("goal", None)
        job.pop("chart", None)
        job.pop("prepared_points", None)
        job["state"] = "goals"
        save(folder, job)
        return job

class Selection(BaseModel):
    index: int

async def confirm_extraction(job_id: str, request: Selection):
    async with locks[job_id]:
        folder, job = load(job_id)
        require(job, "goals")
        candidates = job.get("candidates", [])
        if not 0 <= request.index < len(candidates):
            raise HTTPException(422, "找不到所選的候選資料表")
        candidate = candidates.pop(request.index)
        candidate["source"] += "／" + "、".join(candidate["origin"][:5])
        job["document"]["tables"].append(candidate)
        job["version"] += 1
        job["state"] = "review"
        for key in ("goals", "goal", "chart", "prepared_points", "goal_source", "goal_fallback_reason"):
            job.pop(key, None)
        save(folder, job)
        return job


async def select_goal(job_id: str, request: Selection):
    async with locks[job_id]:
        folder, job = load(job_id)
        require(job, "select_goal")
        if not 0 <= request.index < len(job["goals"]):
            raise HTTPException(422, "分析目標不存在")
        selected = job["goals"][request.index]
        points = values(job["document"], Goal.model_validate(selected))
        if not points:
            raise HTTPException(422, "所選目標沒有可繪製的資料")
        job.update(goal=selected, prepared_points=points, state="styles")
        job.pop("chart", None)
        save(folder, job)
        return {"styles": CHARTS[job["goal"]["kind"]]}

class Style(BaseModel):
    style: str

async def chart(job_id: str, request: Style):
    async with locks[job_id]:
        folder, job = load(job_id)
        require(job, "chart")
        goal = Goal.model_validate(job["goal"])
        if request.style not in CHARTS[goal.kind]:
            raise HTTPException(422, "此目標不適用該圖表")
        table = job["document"]["tables"][goal.table]
        result = {"title": goal.title, "style": request.style, "points": job["prepared_points"] if "prepared_points" in job else values(job["document"], goal),
                  "source": table["source"], "x": table["columns"][goal.x], "y": table["columns"][goal.y],
                  "kind": goal.kind}
        if goal.second_group >= 0:
            result["x"] += "／" + table["columns"][goal.second_group]
        job.update(chart=result, state="charted")
        save(folder, job)
        return result
