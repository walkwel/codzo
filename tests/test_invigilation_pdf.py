"""The invigilation PDF (Reports & insights): every candidate's code and written approach, with
contact details and marks, for one assessment, filtered and sorted as on the page."""
from __future__ import annotations

import io
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import event, select

from codzo.platform import invigilation_pdf
from codzo.platform.database import Candidate, ResponseChoice, Submission
from test_both_answers import TWO_PROBLEMS, grade_all
from test_platform import PREFIX, join, platform, submit  # noqa: F401  (fixture)
from test_question_times import option, save
from test_rounds import bank, paper, question, rounds_assessment, shift, start
from test_written_platform import complete_code, write, written, written_assessment  # noqa: F401  (fixture)

# Set to a folder to keep each generated PDF there (for looking at the layout).
SAMPLES = os.environ.get("WALKWEL_PDF_SAMPLES")

SOLUTION = '''def two_sum(nums, target):
    """Indices of the two numbers adding up to target."""
    seen = {}
    for index, value in enumerate(nums):
        if target - value in seen:
            return [seen[target - value], index]
        seen[value] = index
    return []
'''
# The same code: different spacing, other comments, an extra blank line.
SOLUTION_REFORMATTED = '''def two_sum(nums,target):
    # copied, then tidied
    seen={}

    for index,value in enumerate(nums):
        if target-value in seen:   # found it
            return [seen[target-value],index]
        seen[value]=index
    return []
'''
OTHER_SOLUTION = '''def two_sum(nums, target):
    for i in range(len(nums)):
        for j in range(i + 1, len(nums)):
            if nums[i] + nums[j] == target:
                return [i, j]
    return []
'''
APPROACH = ("Keep a hash map from each value to its index. Walk the array once; for every value, check whether "
            "target minus the value is already in the map. If it is, return both indices; otherwise store the value. "
            "This takes O(n) time and O(n) extra space, and handles duplicates because the map is filled after the check.")


def download(platform, assessment_id, query="", name=None):
    response = platform.admin.get(PREFIX + f"/admin/reports.pdf?assessment_id={assessment_id}{query}")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="walkwel-invigilation-') and disposition.endswith('.pdf"')
    assert response.content.startswith(b"%PDF")
    if SAMPLES and name:
        Path(SAMPLES).mkdir(parents=True, exist_ok=True)
        Path(SAMPLES, f"{name}.pdf").write_bytes(response.content)
    return PdfReader(io.BytesIO(response.content))


def text(reader) -> str:
    return "\n".join(page.extract_text() for page in reader.pages)


def flat(text_) -> str:
    """Extracted text without spacing (the code's pieces may come out with or without spaces)."""
    return "".join(text_.split())


def bookmarks(reader) -> list:
    """[(title, page index, level)] in order."""
    found = []

    def walk(items, level):
        for item in items:
            if isinstance(item, list):
                walk(item, level + 1)
            else:
                found.append((item.title, reader.get_destination_page_number(item), level))
    walk(reader.outline, 0)
    return found


def candidate_pages(reader) -> dict[str, str]:
    """Roll number -> the text of that candidate's pages."""
    marks = [(title, page) for title, page, level in bookmarks(reader) if level == 1]
    pages = {}
    for index, (title, first) in enumerate(marks):
        last = marks[index + 1][1] if index + 1 < len(marks) else len(reader.pages)
        pages[title.split(" · ")[0]] = "\n".join(reader.pages[p].extract_text() for p in range(first, last))
    return pages


def test_only_administrators_download_one_assessment_at_a_time(written):
    platform, _ = written
    value = written_assessment(written)
    candidate, _, _ = join(platform, value)
    assert candidate.get(PREFIX + f"/admin/reports.pdf?assessment_id={value['id']}").status_code in {401, 403}
    assert TestClient(platform.app).get(PREFIX + f"/admin/reports.pdf?assessment_id={value['id']}").status_code == 401
    missing = platform.admin.get(PREFIX + "/admin/reports.pdf")
    assert missing.status_code == 422 and missing.json()["detail"] == "Choose an assessment first"
    assert platform.admin.get(PREFIX + "/admin/reports.pdf?assessment_id=nope").status_code == 404
    # One PDF at a time per process: another request is told to try again, not queued.
    assert invigilation_pdf._building.acquire(blocking=False)
    try:
        busy = platform.admin.get(PREFIX + f"/admin/reports.pdf?assessment_id={value['id']}")
        assert busy.status_code == 429 and "already being prepared" in busy.json()["detail"]
    finally:
        invigilation_pdf._building.release()
    download(platform, value["id"])


def test_every_candidate_with_contact_details_answers_and_marks(written):
    platform, _ = written
    value = written_assessment(written, sets=TWO_PROBLEMS)
    coder, _, _ = join(platform, value, roll="A001", name="Asha Verma", email="asha@example.edu", phone="+91 90000 00001")
    complete_code(platform, submit(coder, "request-a1", code=SOLUTION).json()["id"], 100)
    complete_code(platform, submit(coder, "request-a2", problem_id="valid-parentheses",
                                   code="def is_valid(s):\n    return s == ''\n").json()["id"], 50)
    coder.post(PREFIX + "/candidate/finalize")
    writer, _, _ = join(platform, value, roll="A002", name="Meera Nair", email="meera@example.edu", phone="+91 90000 00002")
    write(writer, "request-m1", response=APPROACH)
    write(writer, "request-m2", problem_id="valid-parentheses", response="Use a stack of opening brackets.")
    writer.post(PREFIX + "/candidate/finalize")
    both, _, _ = join(platform, value, roll="A003", name="Ravi Kumar", email="ravi@example.edu", phone="+91 90000 00003")
    complete_code(platform, submit(both, "request-r1", code=OTHER_SOLUTION).json()["id"], 100)
    write(both, "request-r2", response="Two loops over every pair: O(n^2) time, O(1) space.")
    both.post(PREFIX + "/candidate/finalize")
    _, karan, _ = join(platform, value, roll="A004", name="Karan Singh", email="karan@example.edu")  # joined, never started
    with platform.db.sessions.begin() as db:  # older attempts have no phone number
        db.get(Candidate, karan["id"]).phone = ""
    pending, _, _ = join(platform, value, roll="A005", name="Neha Gupta", email="neha@example.edu")
    submit(pending, "request-n1")  # still being evaluated
    failed, _, _ = join(platform, value, roll="A006", name="Om Nayak", email="om@example.edu")
    failed_id = submit(failed, "request-o1").json()["id"]
    with platform.db.sessions.begin() as db:
        db.get(Submission, failed_id).status = "failed"
    waiting, _, _ = join(platform, value, roll="A007", name="Pooja Rao", email="pooja@example.edu")
    write(waiting, "request-p1", response=APPROACH + " Waiting.")  # not finished: waits for the finish
    grade_all(platform)
    # An administrator's review sets the marks of Meera's first written approach.
    with platform.db.sessions() as db:
        reviewed_id = db.scalar(select(Submission.id).where(Submission.idempotency_key == "request-m1"))
    review = platform.admin.put(PREFIX + f"/admin/submissions/{reviewed_id}/written-review",
                                json={"score": 90, "reason": "Clear and complete reasoning."})
    assert review.status_code == 200, review.text

    reader = download(platform, value["id"], "&sort=score_desc", name="every-case")
    marks = bookmarks(reader)
    assert [m[0] for m in marks[:3]] == ["Summary", "Index", "Candidates"]
    assert [m[2] for m in marks[:3]] == [0, 0, 0]
    # One bookmark per candidate, highest score first (as the page sorts).
    rolls = [title.split(" · ")[0] for title, _, level in marks if level == 1]
    assert rolls[:3] == ["A001", "A002", "A003"] and sorted(rolls) == [f"A00{i}" for i in range(1, 8)]
    everything = text(reader)
    assert "Showing 7 of 7 candidates" in everything and "Worth a closer look" in everything

    pages = candidate_pages(reader)
    asha = pages["A001"]
    for expected in ("Asha Verma", "asha@example.edu", "+91 90000 00001", "Problem 1", "Problem 2", "Accepted", "Wrong answer",
                     "Python", "Coding marks 80 / 100", "80 / 100"):
        assert expected in asha, expected
    assert "seen[target-value],index" in flat(asha)  # the code itself
    # A coding-only assessment: the coding round and the overall figures, no aptitude round.
    assert "DSA (CODING) ROUND" in asha and "OVERALL" in asha and "APTITUDE ROUND" not in asha
    assert flat("per problem") in flat(asha) and flat("Total time") in flat(asha)
    meera = pages["A002"]
    assert "Reviewed" in meera and "90 / 100" not in meera  # 90 % of 60 marks
    assert "54 / 60" in meera and "AI graded · review needed" in meera  # the second approach is not reviewed yet
    assert flat("Keep a hash map from each value to its index") in flat(meera)
    assert "AI summary" in meera and "Partially justified approach" in meera
    assert "Reviewer's note: Clear and complete reasoning." in meera and meera.count("Reviewer's note") == 1
    ravi = pages["A003"]
    assert flat("the higher of code and written") in flat(ravi) and "nums[i]+nums[j]==target" in flat(ravi)
    assert "No answer submitted for this problem." in ravi
    karan = pages["A004"]
    assert "In progress" in karan and "Phone —" in karan and karan.count("No answer submitted for this problem.") == 2
    assert "Being evaluated" in pages["A005"] and "Marks may change" in pages["A005"]
    assert "marks to follow (out of 60)" in pages["A005"]  # not a zero while the code is evaluated
    assert "Evaluation failed" in pages["A006"]
    assert "Waiting for the finish" in pages["A007"]
    # Hidden test details never appear; the index lists everyone with the page they start on.
    assert "Hidden test" not in everything
    index_page = reader.pages[marks[1][1]].extract_text()
    for roll, page in ((t.split(" · ")[0], p) for t, p, level in marks if level == 1):
        assert roll in index_page and str(page + 1) in index_page


def test_the_same_code_or_written_approach_is_marked_on_each_candidate(written):
    platform, _ = written
    value = written_assessment(written)
    starter = platform.admin.get(PREFIX + "/admin/problems/two-sum").json()["starter_code"]["python"]
    answers = {"S001": SOLUTION, "S002": SOLUTION_REFORMATTED, "S003": OTHER_SOLUTION, "S004": starter, "S005": starter,
               "S006": "def two_sum(n, t):\n    return [0, 1]\n", "S007": "def two_sum(n, t):\n    return [0, 1]\n"}
    for roll, code in answers.items():
        client, _, _ = join(platform, value, roll=roll, name=f"Student {roll}")
        complete_code(platform, submit(client, f"request-{roll}", code=code).json()["id"], 100)
        if roll in {"S001", "S003"}:
            write(client, f"written-{roll}", response=APPROACH if roll == "S001" else APPROACH.upper())  # same apart from capitals
        if roll == "S002":
            write(client, f"written-{roll}", response="A short answer.")
        client.post(PREFIX + "/candidate/finalize")

    reader = download(platform, value["id"], name="same-answers")
    pages = candidate_pages(reader)
    assert "Same code as S002 Student S002" in pages["S001"] and "Same code as S001 Student S001" in pages["S002"]
    for roll in ("S003", "S004", "S005", "S006", "S007"):  # different, the starter code, or too short to tell
        assert "Same code as" not in pages[roll], roll
    assert "Same written approach as S003" in pages["S001"] and "Same written approach as S001" in pages["S003"]
    assert "Same written approach" not in pages["S002"]
    summary = reader.pages[0].extract_text()
    assert "1 group with the same code" in summary and "1 group with the same written approach" in summary


def test_work_saved_but_never_submitted_is_printed_and_not_marked(written):
    platform, _ = written
    value = written_assessment(written)

    def save_draft(client, code, language="python"):
        response = client.put(PREFIX + "/candidate/problems/two-sum/draft", json={"language": language, "code": code})
        assert response.status_code == 200, response.text

    ran, _, _ = join(platform, value, roll="U001", name="Only Ran")
    run_id = submit(ran, "sample-run-0001", mode="run", code=SOLUTION).json()["id"]
    with platform.db.sessions.begin() as db:
        row = db.get(Submission, run_id)
        row.status, row.result = "completed", {"verdict": "WRONG_ANSWER", "passed": 2, "total": 3, "score": 0}
    save_draft(ran, SOLUTION)
    ran.post(PREFIX + "/candidate/finalize")
    typed, _, _ = join(platform, value, roll="U002", name="Never Ran")
    save_draft(typed, OTHER_SOLUTION)
    save_draft(typed, "Brute force over every pair of indices.", language="written")
    changed, _, _ = join(platform, value, roll="U003", name="Ran Then Changed")
    submit(changed, "sample-run-0001", mode="run", code=OTHER_SOLUTION)
    save_draft(changed, SOLUTION_REFORMATTED)
    submitted, _, _ = join(platform, value, roll="U004", name="Submitted")
    complete_code(platform, submit(submitted, "request-0001", code=SOLUTION).json()["id"], 100)
    save_draft(submitted, OTHER_SOLUTION)  # changed after submitting: not printed

    pages = candidate_pages(download(platform, value["id"], name="saved-work"))
    only_ran = pages["U001"]
    assert "No answer submitted for this problem." in only_ran
    assert "LATEST SAVED CODE" in only_ran and flat("Not submitted · not marked") in flat(only_ran)
    assert flat("Examples 2 / 3 passed") in flat(only_ran) and "seen[target-value],index" in flat(only_ran)
    assert "CODE AT LAST RUN" not in only_ran  # the same code, printed once
    assert "Counts 0 / 100" in only_ran and "Same code as" not in only_ran
    never_ran = pages["U002"]
    assert flat("Not run") in flat(never_ran) and "nums[i]+nums[j]==target" in flat(never_ran)
    assert "SAVED WRITTEN APPROACH" in never_ran and flat("Brute force over every pair of indices.") in flat(never_ran)
    then_changed = pages["U003"]
    assert flat("Edited after the last run") in flat(then_changed) and "CODE AT LAST RUN" in then_changed
    assert "seen[target-value],index" in flat(then_changed) and "nums[i]+nums[j]==target" in flat(then_changed)
    assert flat("Run still being evaluated") in flat(then_changed)
    done = pages["U004"]
    assert "SAVED CODE" not in done and "Not submitted" not in done and "nums[i]+nums[j]==target" not in flat(done)


def test_odd_text_long_code_and_filters_never_break_the_file(written):
    platform, _ = written
    value = written_assessment(written)
    odd, _, _ = join(platform, value, roll="X001", name="<b>Asha</b> & Co 🎉", email="asha@example.edu")
    long_line = "x = '" + "a" * 600 + "'\n"
    code = "def two_sum(nums, target):\n\tif nums < 0 and target > 1 & 2:\n\t\treturn [0, 1]\x07\n" + long_line + "pass\n" * 500
    complete_code(platform, submit(odd, "request-x1", code=code).json()["id"], 0)
    write(odd, "written-x1", response="Use a map → O(n) ≤ O(n²); नमस्ते <i>not markup</i> & done.\n\n  Indented line.")
    odd.post(PREFIX + "/candidate/finalize")
    plain, _, _ = join(platform, value, roll="X002", name="Ravi Kumar", email="ravi@example.edu")
    plain.post(PREFIX + "/candidate/finalize")

    reader = download(platform, value["id"], name="odd-input")
    page = candidate_pages(reader)["X001"]
    assert "<b>Asha</b> & Co" in page and "<i>not markup</i> & done." in page and "→ O(n) ≤ O(n²)" in page
    assert "more lines not shown" in page  # 504 lines: the first 400 are printed
    assert "ifnums<0andtarget>1&2:" in flat(page)

    # The page's filters and sort apply; a filter that matches nobody gives a one-page file.
    only = download(platform, value["id"], "&search=ravi")
    assert [t for t, _, level in bookmarks(only) if level == 1] == ["X002 · Ravi Kumar"]
    assert "search “ravi”" in only.pages[0].extract_text()
    nobody = download(platform, value["id"], "&search=nobody-at-all")
    assert len(nobody.pages) == 1 and "No candidates match these filters." in nobody.pages[0].extract_text()


def test_an_assessment_without_a_coding_round_and_older_attempts(written):
    platform, _ = written
    aptitude_only = rounds_assessment(platform, questions=bank(platform, 2), coding=False)
    join(platform, aptitude_only, roll="Y001", name="Asha Verma")
    reader = download(platform, aptitude_only["id"], name="no-coding")
    page = candidate_pages(reader)["Y001"]
    assert "This assessment has no coding round" in page and "Not started" in page  # joined, rules not yet accepted
    # Only the rounds the assessment has: the aptitude round and the overall figures.
    assert "APTITUDE ROUND" in page and "OVERALL" in page and "DSA" not in page

    # Attempts saved before both answers were kept still show their latest code.
    value = written_assessment(written)
    client, attempt, _ = join(platform, value, roll="Y002", name="Old Attempt")
    complete_code(platform, submit(client, "request-y1", code=SOLUTION).json()["id"], 100)
    client.post(PREFIX + "/candidate/finalize")
    with platform.db.sessions.begin() as db:
        for choice in db.scalars(select(ResponseChoice).where(ResponseChoice.candidate_id == attempt["id"])):
            db.delete(choice)
    page = candidate_pages(download(platform, value["id"]))["Y002"]
    assert "Accepted" in page and "seen[target-value],index" in flat(page)


def count_statements(platform, assessment_id) -> int:
    """How many SQL statements one download of the PDF runs."""
    count = 0

    def counted(*_):
        nonlocal count
        count += 1
    event.listen(platform.db.engine, "before_cursor_execute", counted)
    try:
        download(platform, assessment_id)
    finally:
        event.remove(platform.db.engine, "before_cursor_execute", counted)
    return count


def test_the_number_of_queries_does_not_grow_with_candidates(written):
    platform, _ = written
    value = written_assessment(written, sets=TWO_PROBLEMS)

    def student(roll):
        client, _, _ = join(platform, value, roll=roll)
        complete_code(platform, submit(client, code=SOLUTION).json()["id"], 100)
        write(client, problem_id="valid-parentheses", response=APPROACH)
        client.post(PREFIX + "/candidate/finalize")

    student("Q001")
    grade_all(platform)
    one = count_statements(platform, value["id"])
    for i in range(2, 8):
        student(f"Q{i:03}")
    grade_all(platform)
    assert count_statements(platform, value["id"]) == one


# ---------------------------------------------------------------- marks and times of each round

@pytest.mark.parametrize("seconds, shown", [
    (None, "—"), (0, "0.0 s"), (-5, "0.0 s"), (8.44, "8.4 s"), (9.97, "10 s"), (41, "41 s"), (59.6, "1 min"),
    (320, "5 min 20 s"), (600, "10 min"), (1575, "26 min"), (3600, "1 h 00 min"), (3840, "1 h 04 min")])
def test_times_read_at_a_glance(seconds, shown):
    assert invigilation_pdf.duration(seconds) == shown


def both_rounds_assessment(platform):
    """Aptitude (four general questions and one technical) then coding, without lockdown so the clock can be moved."""
    technical = question(platform, category="Technical aptitude", prompt="Which structure is first in, first out?",
                         options=["Stack", "Queue", "Tree", "Graph"], correct_index=1)
    return rounds_assessment(platform, questions=[*bank(platform, 4), technical], proctoring={"lockdown": False})


def take_both_rounds(platform, value, roll, name):
    """Sign in, spend ten minutes on the aptitude round (30 s on each general question, 90 s on the technical one,
    two answered correctly) and twenty on a coding problem that is solved, then finish."""
    client, attempt, _ = join(platform, value, roll=roll, name=name)
    assert start(client).status_code == 200
    shift(platform, attempt["id"], 10 * 60)
    for q in paper(client)["questions"]:
        body = {"seconds": 90 if q["section"] == "Technical aptitude" else 30, "away": 0, "visits": 1}
        correct = {"What is 2 + 2?": "4", "Which structure is first in, first out?": "Queue"}.get(q["prompt"])
        if correct:
            body["option"] = option(q, correct)
        save(client, q, **body)
    assert client.post(PREFIX + "/candidate/rounds/aptitude/submit").status_code == 200
    problem = client.post(PREFIX + "/candidate/rounds/coding/begin").json()["set"]["problems"][0]["id"]
    shift(platform, attempt["id"], 20 * 60)
    complete_code(platform, submit(client, f"request-{roll}", problem_id=problem, code=SOLUTION).json()["id"], 100)
    assert client.post(PREFIX + "/candidate/finalize").json()["status"] == "completed"
    return attempt


def test_each_round_shows_its_marks_and_average_time(written):
    platform, _ = written
    value = both_rounds_assessment(platform)
    take_both_rounds(platform, value, "R001", "Round Runner")
    join(platform, value, roll="R002", name="Not Started")  # signed in, nothing begun

    pages = candidate_pages(download(platform, value["id"], name="both-rounds"))
    page = flat(pages["R001"])
    for expected in (
            # Aptitude round: both kinds of question together, then each on its own.
            "APTITUDE ROUND", "2 / 5", "Average time 42 s per question", "Round time 10 min · 5 questions",
            "General 1 / 4 · average 30 s", "Technical 1 / 1 · average 1 min 30 s",
            # DSA (coding) round: one problem, so its average is the round time.
            "DSA (CODING) ROUND", "100 / 100", "Average time 20 min per problem", "Round time 20 min · 1 problem",
            # Overall: all the time over the five questions and the problem (1,800 s / 6 = 5 min).
            "OVERALL", "102 / 105", "Average time 5 min", "per question or problem", "Total time 30 min · 6 in all"):
        assert flat(expected) in page, expected
    # Nothing begun: the marks are what is possible, and no time is made up.
    waiting = flat(pages["R002"])
    for expected in ("0 / 5", "0 / 100", "0 / 105", "Average time — per question", "Average time — per problem",
                     "Average time — per question or problem", "Round time —", "Total time —"):
        assert flat(expected) in waiting, expected
    assert "in all" not in waiting


def test_the_number_of_queries_does_not_grow_with_candidates_in_both_rounds(written):
    platform, _ = written
    value = both_rounds_assessment(platform)
    take_both_rounds(platform, value, "Q001", "First")
    one = count_statements(platform, value["id"])
    for i in range(2, 5):
        take_both_rounds(platform, value, f"Q{i:03}", f"Student {i}")
    assert count_statements(platform, value["id"]) == one


def synthetic(count: int) -> dict:
    """What collect() returns for ``count`` candidates with two problems: 40 lines of code and a
    written approach each (building the file is the costly part, so it is measured without a database)."""
    code = "\n".join(f"    value_{i} = nums[{i}] + target  # step {i}" for i in range(38))
    problems = {pid: {"id": pid, "title": title, "starter": {}, "order": order}
                for order, (pid, title) in enumerate((("two-sum", "Two Sum"), ("valid-parentheses", "Valid Parentheses")))}
    people = []
    for n in range(count):
        items = []
        for number, pid in enumerate(problems, 1):
            answer = {"kind": "code", "language": "python", "text": f"def solve_{n}(nums, target):\n{code}\n    return {n}\n",
                      "status": "completed", "state": "scored", "verdict": "WRONG_ANSWER", "passed": 7, "total": 10,
                      "percent": 70, "earned": 35, "submitted_at": 1_765_000_000, "summary": "", "reviewed": False, "same_as": []}
            written_answer = {**answer, "kind": "written", "language": "written", "text": APPROACH + f" ({n})", "state": "review",
                              "summary": "Sound approach.", "verdict": "WRITTEN_EVALUATED"}
            items.append({"number": number, "problem_id": pid, "title": problems[pid]["title"], "points": 50, "percent": 70,
                          "earned": 35, "code": answer, "written": written_answer})
        rounds = {"aptitude": {"score": 30, "max": 50, "avg_seconds": 41.2, "seconds": 1700, "count": 40,
                               "parts": [("General", 20, 30, 38.5), ("Technical", 10, 20, 46.1)]},
                  "coding": {"score": 70, "max": 100, "seconds": 1500, "count": 2, "avg_seconds": 750},
                  "overall": {"score": 100, "max": 150, "seconds": 3200, "count": 42, "avg_seconds": 76.2}}
        people.append({"key": f"c{n + 1}", "name": f"Student {n:04}", "roll_number": f"23BCS{n:05}", "email": f"s{n}@example.edu",
                       "phone": "+91 90000 00000", "set_name": "Set A", "status": "Completed", "started": True, "score": 70,
                       "max_score": 100, "percentage": 70, "coding_score": 70, "coding_max": 100, "answer_mode": "mixed",
                       "provisional": False, "rank": 1, "rounds": rounds, "items": items})
    return {"title": "Load check", "coding": True, "allow_written": True, "problems": problems, "people": people,
            "everyone": count, "filters": []}


@pytest.mark.parametrize("count", [int(os.environ.get("WALKWEL_PDF_LOAD", "150"))])
def test_size_and_time_for_a_large_assessment(count):
    started = time.perf_counter()
    pdf = invigilation_pdf.build_pdf(synthetic(count), time.time())
    seconds = time.perf_counter() - started
    reader = PdfReader(io.BytesIO(pdf))
    print(f"\n{count} candidates: {len(reader.pages)} pages, {len(pdf) / 1e6:.1f} MB, {seconds:.1f} s")
    assert len([1 for _, _, level in bookmarks(reader) if level == 1]) == count
    assert len(pdf) < count * 40_000 and seconds < count * 0.2
