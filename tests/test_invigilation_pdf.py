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
from test_rounds import bank, rounds_assessment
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


def test_the_number_of_queries_does_not_grow_with_candidates(written):
    platform, _ = written
    value = written_assessment(written, sets=TWO_PROBLEMS)

    def student(roll):
        client, _, _ = join(platform, value, roll=roll)
        complete_code(platform, submit(client, code=SOLUTION).json()["id"], 100)
        write(client, problem_id="valid-parentheses", response=APPROACH)
        client.post(PREFIX + "/candidate/finalize")

    def statements():
        count = 0

        def counted(*_):
            nonlocal count
            count += 1
        event.listen(platform.db.engine, "before_cursor_execute", counted)
        try:
            download(platform, value["id"])
        finally:
            event.remove(platform.db.engine, "before_cursor_execute", counted)
        return count

    student("Q001")
    grade_all(platform)
    one = statements()
    for i in range(2, 8):
        student(f"Q{i:03}")
    grade_all(platform)
    assert statements() == one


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
        people.append({"key": f"c{n + 1}", "name": f"Student {n:04}", "roll_number": f"23BCS{n:05}", "email": f"s{n}@example.edu",
                       "phone": "+91 90000 00000", "set_name": "Set A", "status": "Completed", "started": True, "score": 70,
                       "max_score": 100, "percentage": 70, "coding_score": 70, "coding_max": 100, "answer_mode": "mixed",
                       "provisional": False, "rank": 1, "items": items})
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
