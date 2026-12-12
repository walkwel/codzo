"""The results download: name, roll number, email and the marks of each part, in plain columns."""
from __future__ import annotations

import asyncio
import csv
import io

import pytest

from codzo.platform.router import DETAILED_FIELDS
from codzo.platform.worker import EvaluationWorkers
from test_platform import PREFIX, join, platform, submit  # noqa: F401  (fixture)
from test_rounds import answer, bank, paper, question, rounds_assessment, start
from test_written_platform import complete_code, write, written, written_assessment  # noqa: F401  (fixture)

COLUMNS = ["Name", "Roll number", "Email", "Aptitude marks", "Technical aptitude marks", "Aptitude + technical total",
           "Coding marks", "Written approach marks", "Total marks", "Avg seconds per aptitude question",
           "Avg seconds per technical question", "Coding time (minutes)", "IP address"]
MARKS = COLUMNS[3:9]
TIMES = COLUMNS[9:]


def results(platform, assessment_id, query=""):
    response = platform.admin.get(PREFIX + f"/admin/reports.csv?assessment_id={assessment_id}&layout=results{query}")
    assert response.status_code == 200, response.text
    assert response.headers["content-disposition"] == "attachment; filename=walkwel-assessment-results.csv"
    rows = list(csv.reader(io.StringIO(response.text.lstrip("﻿"))))
    return rows[0], {row[1]: dict(zip(COLUMNS, row)) for row in rows[1:]}


def technical_assessment(platform, sql_category):
    """Two aptitude questions, two technical ones (built-in and custom category), marks 1 each, -0.25 per wrong answer."""
    questions = bank(platform, 2)  # Quantitative aptitude, Logical reasoning
    questions.append(question(platform, category="Technical aptitude", prompt="Which structure is first in, first out?",
                              options=["Stack", "Queue", "Tree", "Graph"], correct_index=1))
    questions.append(question(platform, category=sql_category, prompt="Which SQL statement removes rows?",
                              options=["DROP", "DELETE", "REMOVE", "ERASE"], correct_index=1))
    return rounds_assessment(platform, questions=questions)


def choose(client, sheet, prompt, text):
    item = next(q for q in sheet if q["prompt"] == prompt)
    assert answer(client, item, [o["text"] for o in item["options"]].index(text)).status_code == 200


@pytest.mark.parametrize("sql_category", ["Technical - DBMS", " dBmS "])
def test_marks_split_into_aptitude_technical_and_coding(platform, sql_category):
    value = technical_assessment(platform, sql_category)
    client, attempt, _ = join(platform, value, roll="21CS001", name="Asha Verma", email="asha@example.edu")
    start(client)
    sheet = paper(client)["questions"]
    choose(client, sheet, "What is 2 + 2?", "4")                               # aptitude +1
    choose(client, sheet, "Next in series 2, 4, 8, ?", "10")                   # aptitude -0.25
    choose(client, sheet, "Which structure is first in, first out?", "Queue")  # technical +1
    choose(client, sheet, "Which SQL statement removes rows?", "DROP")          # technical (custom category) -0.25
    client.post(PREFIX + "/candidate/rounds/aptitude/submit")
    begun = client.post(PREFIX + "/candidate/rounds/coding/begin").json()
    code = submit(client, problem_id=begun["set"]["problems"][0]["id"]).json()
    complete_code(platform, code["id"], 40)
    client.post(PREFIX + "/candidate/finalize")
    join(platform, value, roll="21CS002", name="Ravi Kumar", email="ravi@example.edu")  # joined, never started

    header, rows = results(platform, value["id"])
    # Written approaches are not allowed here: that column stays blank.
    assert header == ["Name", "Roll number", "Email", "Aptitude marks (out of 2)", "Technical aptitude marks (out of 2)",
                      "Aptitude + technical total (out of 4)", "Coding marks (out of 100)", "Written approach marks",
                      "Total marks (out of 104)", *TIMES]
    assert {c: rows["21CS001"][c] for c in COLUMNS[:9]} == {
        "Name": "Asha Verma", "Roll number": "21CS001", "Email": "asha@example.edu", "Aptitude marks": "0.75",
        "Technical aptitude marks": "0.75", "Aptitude + technical total": "1.5", "Coding marks": "40",
        "Written approach marks": "", "Total marks": "41.5"}
    # Not started: zeros, out of the same marks as everyone else; no time and no coding time.
    assert [rows["21CS002"][c] for c in MARKS] == ["0", "0", "0", "0", "", "0"]
    assert [rows["21CS002"][c] for c in TIMES[:3]] == ["", "", ""]
    # The parts add up to the scores the reports page shows.
    shown = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()["candidate"]
    assert (shown["aptitude_score"], shown["coding_score"], shown["score"]) == (1.5, 40, 41.5)

    # A question taken out of the paper (answer key correction) leaves both the score and the maximum.
    review = platform.admin.get(PREFIX + f"/admin/candidates/{attempt['id']}").json()["aptitude"]
    dbms = next(q for q in review["questions"] if q["prompt"] == "Which SQL statement removes rows?")
    excluded = platform.admin.put(PREFIX + f"/admin/assessments/{value['id']}/aptitude-key/{dbms['id']}",
                                  json={"action": "exclude", "reason": "Printed incorrectly"})
    assert excluded.status_code == 200, excluded.text
    header, rows = results(platform, value["id"])
    assert header[4:6] == ["Technical aptitude marks (out of 1)", "Aptitude + technical total (out of 3)"]
    assert rows["21CS001"]["Technical aptitude marks"] == "1" and rows["21CS001"]["Aptitude + technical total"] == "1.75"


def test_code_and_written_marks_have_their_own_columns_and_missing_rounds_stay_blank(written):
    platform, _ = written
    value = written_assessment(written)  # coding only, two-sum for 100 points; written answers allowed
    coder, _, _ = join(platform, value, roll="22IT001", name="=HYPERLINK(\"http://x\")", email="coder@example.edu")
    complete_code(platform, submit(coder).json()["id"], 85)
    coder.post(PREFIX + "/candidate/finalize")
    writer, _, _ = join(platform, value, roll="22IT002", name="Meera Nair", email="meera@example.edu")
    write(writer)
    writer.post(PREFIX + "/candidate/finalize")
    both, _, _ = join(platform, value, roll="22IT003", name="Ravi Kumar", email="ravi@example.edu")
    complete_code(platform, submit(both, "ravi-code").json()["id"], 40)
    write(both, "ravi-written")
    both.post(PREFIX + "/candidate/finalize")
    workers = EvaluationWorkers(platform.app)
    for _ in range(2):
        asyncio.run(workers.evaluate(workers.claim("written")))  # the grader double gives 62

    header, rows = results(platform, value["id"])
    assert header == ["Name", "Roll number", "Email", "Aptitude marks", "Technical aptitude marks", "Aptitude + technical total",
                      "Coding marks (out of 100)", "Written approach marks (out of 100)", "Total marks (out of 100)", *TIMES]
    assert [rows["22IT001"][c] for c in MARKS] == ["", "", "", "85", "0", "85"]  # code only: written 0
    assert [rows["22IT002"][c] for c in MARKS] == ["", "", "", "0", "62", "62"]  # written only: coding 0
    assert [rows["22IT003"][c] for c in MARKS] == ["", "", "", "40", "62", "62"]  # both: the total counts the higher
    # No aptitude round: no aptitude times. Coding time is a number of minutes; the address is the test client's.
    assert [rows["22IT001"][c] for c in TIMES[:2]] == ["", ""]
    assert float(rows["22IT001"]["Coding time (minutes)"]) >= 0 and rows["22IT001"]["IP address"] == "testclient"
    assert rows["22IT001"]["Name"] == "'=HYPERLINK(\"http://x\")"  # never a spreadsheet formula

    # The page's filters and sort apply, as for the detailed file.
    _, only = results(platform, value["id"], "&search=meera")
    assert list(only) == ["22IT002"]
    response = platform.admin.get(PREFIX + f"/admin/reports.csv?assessment_id={value['id']}&layout=results&sort=score_desc")
    assert [row[1] for row in csv.reader(io.StringIO(response.text.lstrip("﻿")))][1:] == ["22IT001", "22IT002", "22IT003"]


def test_a_set_without_technical_questions_has_no_out_of_zero(platform):
    value = rounds_assessment(platform, questions=bank(platform, 2))  # no technical category
    join(platform, value, roll="23EC001")
    header, rows = results(platform, value["id"])
    assert header[3:6] == ["Aptitude marks (out of 2)", "Technical aptitude marks", "Aptitude + technical total (out of 2)"]
    assert rows["23EC001"]["Technical aptitude marks"] == "0"


def test_the_detailed_file_is_still_the_default(platform):
    value = rounds_assessment(platform, questions=bank(platform, 2))
    join(platform, value)
    response = platform.admin.get(PREFIX + f"/admin/reports.csv?assessment_id={value['id']}")
    assert response.status_code == 200
    assert response.headers["content-disposition"] == "attachment; filename=walkwel-assessment-results-detailed.csv"
    assert next(csv.reader(io.StringIO(response.text.lstrip("﻿")))) == DETAILED_FIELDS
    explicit = platform.admin.get(PREFIX + f"/admin/reports.csv?assessment_id={value['id']}&layout=detailed")
    assert explicit.text == response.text
    assert platform.admin.get(PREFIX + f"/admin/reports.csv?layout=summary").status_code == 422
