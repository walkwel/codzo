"""Real sandbox execution through imported/frozen platform questions and durable jobs."""
import asyncio

import httpx
import pytest

from codzo.config import Settings
from codzo.languages import LANGUAGES
from codzo.platform.worker import EvaluationWorkers
from codzo.platform_import import problem_template
from test_platform import PREFIX, assessment, join, platform, submit


def sandbox_available():
    settings = Settings.from_env()
    headers = {"Authorization": f"Bearer {settings.sandbox_token}"} if settings.sandbox_token else {}
    try:
        return httpx.get(settings.sandbox_url + "/version", headers=headers, timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


pytestmark = [pytest.mark.sandbox, pytest.mark.skipif(not sandbox_available(), reason="go-judge sandbox is unavailable")]

SOLUTIONS = {
    "c": "int sumPositive(int* nums, int numsSize) { int total=0; for(int i=0;i<numsSize;i++) if(nums[i]>0) total+=nums[i]; return total; }",
    "cpp": "class Solution { public: int sumPositive(vector<int>& nums) { int total=0; for(int x:nums) if(x>0) total+=x; return total; } };",
    "java": "class Solution { public int sumPositive(int[] nums) { int total=0; for(int x:nums) if(x>0) total+=x; return total; } }",
    "python": "class Solution:\n    def sumPositive(self, nums: List[int]) -> int:\n        return sum(x for x in nums if x > 0)\n",
}


@pytest.mark.parametrize("language", list(LANGUAGES))
def test_imported_assessment_executes_and_scores_through_durable_worker(platform, language):
    pack = problem_template()
    imported = platform.admin.post(PREFIX + "/admin/problems/import", json=pack)
    assert imported.status_code == 201, imported.text
    value = assessment(platform, sets=[{"name": "Set A", "problems": [{"problem_id": pack["id"], "points": 100}]}])
    candidate, _, _ = join(platform, value)
    job = submit(candidate, problem_id=pack["id"], language=language, code=SOLUTIONS[language]).json()
    workers = EvaluationWorkers(platform.app)
    row = workers.claim()
    assert row.id == job["id"]
    platform.admin.portal.call(workers.evaluate, row)
    completed = candidate.get(PREFIX + f"/candidate/submissions/{job['id']}").json()
    assert completed["status"] == "completed", completed
    assert completed["result"]["verdict"] == "ACCEPTED", completed["result"]
    assert completed["result"]["passed"] == completed["result"]["total"] == 6
    assert candidate.get(PREFIX + "/candidate/attempt").json()["score"] == 100
    assert all(t["input"] is None and t["expected"] is None for t in completed["result"]["tests"] if t["hidden"])


def test_installed_custom_checker_survives_published_snapshot(platform):
    problem = platform.app.state.store.get("course-schedule-ii")
    value = assessment(platform, sets=[{"name": "Set A", "problems": [{"problem_id": problem.id, "points": 100}]}])
    candidate, _, _ = join(platform, value)
    code = (problem.directory / "solutions" / "accepted.py").read_text(encoding="utf-8")
    job = submit(candidate, problem_id=problem.id, code=code).json()
    workers = EvaluationWorkers(platform.app)
    row = workers.claim()
    platform.admin.portal.call(workers.evaluate, row)
    completed = candidate.get(PREFIX + f"/candidate/submissions/{job['id']}").json()
    assert completed["status"] == "completed", completed
    assert completed["result"]["verdict"] == "ACCEPTED", completed
    assert candidate.get(PREFIX + "/candidate/attempt").json()["score"] == 100
