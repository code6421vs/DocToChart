from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI

import workflow

load_dotenv(Path(__file__).resolve().with_name(".env"), override=False)

app = FastAPI()
app.add_api_route("/extensions", workflow.list_extensions, methods=["GET"])
app.add_api_route("/jobs/{job_id}", workflow.get_job, methods=["GET"])
app.add_api_route("/jobs", workflow.upload, methods=["POST"])
app.add_api_route("/jobs/{job_id}/transform", workflow.transform, methods=["POST"])
app.add_api_route("/jobs/{job_id}/goals", workflow.goals, methods=["POST"])
app.add_api_route("/jobs/{job_id}/goal", workflow.select_goal, methods=["POST"])
app.add_api_route("/jobs/{job_id}/chart", workflow.chart, methods=["POST"])
app.add_api_route("/jobs/{job_id}/confirm-extraction", workflow.confirm_extraction, methods=["POST"])
