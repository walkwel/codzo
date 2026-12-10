"""A problem's latest code and its latest written approach are both evaluated.

The problem counts the higher of the two toward the total; the results file shows the marks
earned by code and by written approaches in their own columns.
"""
from __future__ import annotations

import asyncio
import csv
import io

from sqlalchemy import create_engine, event, inspect, select, text

from codzo.platform.database import Database, ResponseChoice, Submission
from codzo.platform.router import counted_ids
from codzo.platform.worker import EvaluationWorkers
from codzo.platform.written_grading import WrittenGradingError
from test_platform import PREFIX, join, platform, submit  # noqa: F401  (fixture)
from test_results_export import MARKS, results
from test_written_platform import complete_code, report, write, written, written_assessment  # noqa: F401  (fixture)

TWO_PROBLEMS = [{"name": "Set A", "problems": [{"problem_id": "two-sum", "points": 60},
                                               {"problem_id": "valid-parentheses", "points": 40}]}]


def grade_all(platform) -> int:
    """Grade every written approach waiting in the queue (the grader double gives 62)."""
    workers, graded = EvaluationWorkers(platform.app), 0
    while (job := workers.claim("written")) is not None:
        asyncio.run(workers.evaluate(job))
        graded += 1
    return graded


def exists(platform, submission_id) -> bool:
    with platform.db.sessions() as db:
        return db.get(Submission, submission_id) is not None


def choice_of(platform, candidate_id, problem_id="two-sum"):
    with platform.db.sessions() as db:
        return db.scalar(select(ResponseChoice).where(ResponseChoice.candidate_id == candidate_id, ResponseChoice.problem_id == problem_id))


def test_each_kind_alone_counts_as_before_and_both_count_the_higher(written):
    platform, grader = written
    value = written_assessment(written, sets=TWO_PROBLEMS)
    coder, coder_attempt, _ = join(platform, value, roll="A001", name="Asha Verma")
    complete_code(platform, submit(coder, "request-a1").json()["id"], 100)
    complete_code(platform, submit(coder, "request-a2", problem_id="valid-parentheses").json()["id"], 50)
    coder.post(PREFIX + "/candidate/finalize")
    writer, writer_attempt, _ = join(platform, value, roll="A002", name="Meera Nair")
    write(writer, "request-m1")
    write(writer, "request-m2", problem_id="valid-parentheses")
    writer.post(PREFIX + "/candidate/finalize")
    both, both_attempt, _ = join(platform, value, roll="A003", name="Ravi Kumar")
    complete_code(platform, submit(both, "request-r1").json()["id"], 100)
    write(both, "request-r2")
    write(both, "request-r3", problem_id="valid-parentheses")
    both.post(PREFIX + "/candidate/finalize")
    join(platform, value, roll="A004", name="Karan Singh")  # nothing submitted
    assert grade_all(platform) == len(grader.calls) == 4  # one grading per written approach

    _, rows = results(platform, value["id"])
    assert [rows["A001"][c] for c in MARKS] == ["", "", "", "80", "0", "80"]       # code only, as before
    assert [rows["A002"][c] for c in MARKS] == ["", "", "", "0", "62", "62"]       # written only, as before
    # Both: code 60 (two-sum 100%); written 37.2 + 24.8; total max(60, 37.2) + max(0, 24.8).
    assert [rows["A003"][c] for c in MARKS] == ["", "", "", "60", "62", "84.8"]
    assert [rows["A004"][c] for c in MARKS] == ["", "", "", "0", "0", "0"]

    data = report(platform, both_attempt["id"])["candidate"]
    assert data["problem_scores"] == {"two-sum": 100, "valid-parentheses": 62}
    assert data["code_problem_scores"] == {"two-sum": 100}
    assert data["written_problem_scores"] == {"two-sum": 62, "valid-parentheses": 62}
    assert (data["code_score"], data["written_score"], data["coding_score"], data["score"]) == (60, 62, 84.8, 84.8)
    assert data["answer_mode"] == "mixed" and data["percentage"] == 84.8
    assert report(platform, coder_attempt["id"])["candidate"]["answer_mode"] == "code"
    assert report(platform, writer_attempt["id"])["candidate"]["answer_mode"] == "written"

    # The admin report: one solution per problem, each with its code and its written approach.
    solutions = {s["problem_id"]: s for s in report(platform, both_attempt["id"])["solutions"]}
    two_sum = solutions["two-sum"]
    assert (two_sum["score"], two_sum["earned"]) == (100, 60)
    assert (two_sum["code"]["score"], two_sum["code"]["earned"], two_sum["code"]["state"]) == (100, 60, "scored")
    assert (two_sum["written"]["score"], two_sum["written"]["earned"], two_sum["written"]["state"]) == (62, 37.2, "review")
    assert solutions["valid-parentheses"]["code"] is None and solutions["valid-parentheses"]["written"]["earned"] == 24.8
    submissions = report(platform, both_attempt["id"])["submissions"]
    assert {s["kind"] for s in submissions if s["is_selected"]} == {"code", "written"} and len(submissions) == 3

    # Filters: a student with both kinds is "mixed" and matches code and written; the detailed file agrees.
    def listed(query):
        return {r["roll_number"] for r in platform.admin.get(PREFIX + f"/admin/candidates?assessment_id={value['id']}&{query}").json()}
    assert listed("response_type=code") == {"A001", "A003"}
    assert listed("response_type=written") == {"A002", "A003"}
    assert listed("response_type=mixed") == {"A003"}
    assert listed("response_type=none") == {"A004"}
    detailed = platform.admin.get(PREFIX + f"/admin/reports.csv?assessment_id={value['id']}")
    record = next(r for r in csv.DictReader(io.StringIO(detailed.text.lstrip("﻿"))) if r["roll_number"] == "A003")
    assert (float(record["code_score"]), float(record["written_score"]), float(record["score"])) == (60, 62, 84.8)
    assert record["answer_mode"] == "mixed"


def test_each_kind_replaces_only_itself_in_either_order_and_is_evaluated_once(written):
    platform, grader = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    first_written = write(candidate, "request-w1", response="First idea: sort, then two pointers.").json()
    first_code = submit(candidate, "request-c1").json()
    complete_code(platform, first_code["id"], 40)
    latest_written = write(candidate, "request-w2", response="Hash map of seen values: O(n) time and O(n) space.").json()
    latest_code = submit(candidate, "request-c2").json()
    complete_code(platform, latest_code["id"], 70)
    assert not exists(platform, first_written["id"]) and not exists(platform, first_code["id"])
    assert exists(platform, latest_written["id"]) and exists(platform, latest_code["id"])
    choice = choice_of(platform, attempt["id"])
    assert (choice.kind, choice.submission_id) == ("code", latest_code["id"])  # the latest of either kind, as before
    assert counted_ids(choice) == {"code": latest_code["id"], "written": latest_written["id"]}
    # A written approach never queues code again: nothing is waiting in the sandbox.
    assert EvaluationWorkers(platform.app).claim("code") is None

    candidate.post(PREFIX + "/candidate/finalize")
    assert grade_all(platform) == 1  # only the latest written approach is graded
    assert [call[1] for call in grader.calls] == ["Hash map of seen values: O(n) time and O(n) space."]
    data = report(platform, attempt["id"])["candidate"]
    assert (data["code_score"], data["written_score"], data["score"]) == (70, 62, 70)


def test_pending_or_failed_code_keeps_the_total_provisional_and_can_be_run_again(written):
    platform, _ = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    code = submit(candidate).json()  # still waiting for the sandbox
    selected = write(candidate).json()
    candidate.post(PREFIX + "/candidate/finalize")
    grade_all(platform)
    data = report(platform, attempt["id"])["candidate"]
    assert data["code_pending"] == 1 and data["score_provisional"] and data["score"] == 62  # the written marks, for now
    with platform.db.sessions.begin() as db:
        db.get(Submission, code["id"]).status = "failed"  # the sandbox was down
    data = report(platform, attempt["id"])["candidate"]
    assert data["code_failed"] == 1 and data["grade_status"] == "needs_attention"
    # The administrator runs the code again although a written approach came after it.
    retried = platform.admin.post(PREFIX + f"/admin/submissions/{code['id']}/retry")
    assert retried.status_code == 200, retried.text
    complete_code(platform, code["id"], 90)
    reviewed = platform.admin.put(PREFIX + f"/admin/submissions/{selected['id']}/written-review",
                                  json={"score": 70, "reason": "Reviewed the written approach"})
    assert reviewed.status_code == 200, reviewed.text
    data = report(platform, attempt["id"])["candidate"]
    assert (data["code_score"], data["written_score"], data["score"]) == (90, 70, 90)
    assert data["grade_status"] == "complete" and not data["score_provisional"]


def test_the_written_approach_is_reviewed_and_retried_after_later_code(written):
    platform, grader = written
    value = written_assessment(written)
    candidate, attempt, _ = join(platform, value)
    selected = write(candidate).json()
    complete_code(platform, submit(candidate).json()["id"], 20)  # the latest submission is code
    candidate.post(PREFIX + "/candidate/finalize")
    assert grade_all(platform) == 1  # graded, not discarded, though code came later
    reviewed = platform.admin.put(PREFIX + f"/admin/submissions/{selected['id']}/written-review",
                                  json={"score": 75, "reason": "Clear and correct approach"})
    assert reviewed.status_code == 200, reviewed.text
    data = report(platform, attempt["id"])["candidate"]
    assert (data["code_score"], data["written_score"], data["score"]) == (20, 75, 75)

    failing, failing_attempt, _ = join(platform, value, roll="RETRY001")
    job = write(failing).json()
    submit(failing)
    failing.post(PREFIX + "/candidate/finalize")
    grader.error = WrittenGradingError("invalid model permission", retryable=False)
    grade_all(platform)
    assert report(platform, failing_attempt["id"])["candidate"]["written_failed"] == 1
    grader.error = None
    retried = platform.admin.post(PREFIX + f"/admin/submissions/{job['id']}/retry")
    assert retried.status_code == 200, retried.text
    assert grade_all(platform) == 1
    assert report(platform, failing_attempt["id"])["candidate"]["written_score"] == 62
    bulk = platform.admin.post(PREFIX + f"/admin/assessments/{value['id']}/written/retry-failed")
    assert bulk.status_code == 200 and bulk.json()["requeued"] == 0  # nothing failed any more


def test_a_grade_for_a_replaced_written_approach_is_discarded(written):
    platform, _ = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    write(candidate)
    candidate.post(PREFIX + "/candidate/finalize")
    workers = EvaluationWorkers(platform.app)
    job = workers.claim("written")
    with platform.db.sessions.begin() as db:  # a newer written approach took its place meanwhile
        choice = db.scalar(select(ResponseChoice).where(ResponseChoice.candidate_id == attempt["id"]))
        choice.written_submission_id = "f" * 32
    asyncio.run(workers.evaluate(job))
    with platform.db.sessions() as db:
        row = db.get(Submission, job.id)
        assert row.status == "superseded" and row.result is None


def test_a_written_grade_an_older_worker_discarded_during_the_deploy_is_graded_again(written):
    platform, _ = written
    candidate, attempt, _ = join(platform, written_assessment(written))
    selected = write(candidate).json()
    complete_code(platform, submit(candidate).json()["id"], 30)
    candidate.post(PREFIX + "/candidate/finalize")
    with platform.db.sessions.begin() as db:  # what a worker from before this change did: later code "replaced" it
        row = db.get(Submission, selected["id"])
        row.status, row.lease_owner, row.lease_until = "superseded", None, None
    assert grade_all(platform) == 1
    data = report(platform, attempt["id"])["candidate"]
    assert (data["code_score"], data["written_score"], data["score"]) == (30, 62, 62)


def test_attempts_from_before_both_answers_were_kept_score_exactly_as_before(written):
    platform, _ = written
    value = written_assessment(written)

    def old_style(candidate_id):
        """Rows saved before this change name one answer in kind/submission_id only."""
        with platform.db.sessions.begin() as db:
            for choice in db.scalars(select(ResponseChoice).where(ResponseChoice.candidate_id == candidate_id)):
                choice.code_submission_id = choice.written_submission_id = None

    fields = ("score", "coding_score", "code_score", "written_score", "answer_mode", "problem_scores", "grade_status")
    coder, coder_attempt, _ = join(platform, value, roll="OLD001")
    complete_code(platform, submit(coder).json()["id"], 80)
    coder.post(PREFIX + "/candidate/finalize")
    writer, writer_attempt, _ = join(platform, value, roll="OLD002")
    write(writer)
    writer.post(PREFIX + "/candidate/finalize")
    grade_all(platform)
    for attempt in (coder_attempt, writer_attempt):
        before = {k: report(platform, attempt["id"])["candidate"][k] for k in fields}
        old_style(attempt["id"])
        assert {k: report(platform, attempt["id"])["candidate"][k] for k in fields} == before
    assert report(platform, coder_attempt["id"])["candidate"]["code_score"] == 80
    assert report(platform, writer_attempt["id"])["candidate"]["written_score"] == 62

    # An attempt still running when the change arrives: code submitted now keeps its written approach.
    running, running_attempt, _ = join(platform, value, roll="OLD003")
    kept = write(running).json()
    old_style(running_attempt["id"])
    code = submit(running).json()
    assert exists(platform, kept["id"])
    assert counted_ids(choice_of(platform, running_attempt["id"])) == {"code": code["id"], "written": kept["id"]}


def test_an_existing_database_gains_the_answer_columns(tmp_path):
    url = f"sqlite:///{(tmp_path / 'existing.db').as_posix()}"
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE platform_response_choices (id VARCHAR(32) PRIMARY KEY, candidate_id VARCHAR(32), "
                                "problem_id VARCHAR(100), kind VARCHAR(12), submission_id VARCHAR(32), UNIQUE (candidate_id, problem_id))"))
        connection.execute(text("INSERT INTO platform_response_choices VALUES ('r1', 'c1', 'two-sum', 'written', 's1')"))
    engine.dispose()
    database = Database(url)
    database.initialize()
    database.initialize()  # idempotent
    with database.engine.connect() as connection:
        columns = {c["name"] for c in inspect(connection).get_columns("platform_response_choices")}
    assert {"code_submission_id", "written_submission_id"} <= columns
    with database.sessions() as db:
        choice = db.get(ResponseChoice, "r1")
        assert counted_ids(choice) == {"code": None, "written": "s1"}  # the saved answer still counts
    database.close()


def test_reports_and_downloads_run_the_same_number_of_queries_for_one_or_many_students(written):
    platform, _ = written
    value = written_assessment(written, sets=TWO_PROBLEMS)

    def student(roll):
        client, _, _ = join(platform, value, roll=roll)
        complete_code(platform, submit(client).json()["id"], 100)
        write(client, problem_id="valid-parentheses")
        client.post(PREFIX + "/candidate/finalize")

    def statements(path):
        count = 0

        def counted(*_):
            nonlocal count
            count += 1

        event.listen(platform.db.engine, "before_cursor_execute", counted)
        try:
            assert platform.admin.get(PREFIX + path).status_code == 200
        finally:
            event.remove(platform.db.engine, "before_cursor_execute", counted)
        return count

    paths = (f"/admin/candidates?assessment_id={value['id']}", f"/admin/reports.csv?assessment_id={value['id']}&layout=results",
             f"/admin/reports.csv?assessment_id={value['id']}")
    student("Q001")
    grade_all(platform)
    one = [statements(path) for path in paths]
    for i in range(2, 8):
        student(f"Q{i:03}")
    grade_all(platform)
    assert [statements(path) for path in paths] == one
