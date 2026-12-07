"""Written grading policy and the OpenAI wire contract, without paid API calls."""
import asyncio
import copy
import json

import httpx
import pytest

from codzo.config import PROJECT_ROOT
from codzo.platform.written_grading import (
    GRADING_INSTRUCTIONS, MAX_WRITTEN_CHARS, RUBRIC_CRITERIA, RUBRIC_VERSION,
    WrittenGrader, WrittenGradingError, WrittenGradingUnavailable, configured,
    grading_config, output_schema, validate_grade,
)
from codzo.problems import ProblemStore, TestCase as ProblemTestCase

ANSWER = "Maintain a hash map of values to indices. Return the complement's earlier index and the current index. Time O(n): each value is processed once with expected O(1) lookup. Auxiliary space O(n): store at most n entries. Handle duplicates by looking up before insertion."


@pytest.fixture
def grade():
    return {"criteria": [{"id": c["id"], "points": c["max_score"],
                          "evidence": "Maintain a hash map of values to indices.",
                          "feedback": "The described operations support this criterion."} for c in RUBRIC_CRITERIA],
            "algorithm_present": True, "fundamental_error": False,
            "time_complexity_stated": True, "time_complexity_supported": True,
            "space_complexity_stated": True, "space_complexity_supported": True,
            "meets_time_expectation": True, "meets_space_expectation": True,
            "instruction_manipulation_detected": False, "confidence": "high",
            "summary": "Specific algorithm, justified bounds and duplicate handling are provided.",
            "limitations": []}


def assess(grade):
    return validate_grade(grade, ANSWER, model="test-grading-model")


def test_application_owned_rubric_and_total(grade):
    result = assess(grade)
    assert result["score"] == result["raw_score"] == 100
    assert sum(c["score"] for c in result["criteria"]) == 100
    assert result["rubric_version"] == RUBRIC_VERSION
    assert result["review_required"] is True
    assert result["kind"] == "written" and "tests" not in result
    assert "candidate" not in result


@pytest.mark.parametrize("field,value,cap", [
    ("algorithm_present", False, 10), ("fundamental_error", True, 25),
    ("meets_time_expectation", False, 70), ("meets_space_expectation", False, 85),
])
def test_deterministic_strict_caps(grade, field, value, cap):
    grade[field] = value
    result = assess(grade)
    assert result["score"] == cap
    assert result["caps_applied"] and result["flags"]
    assert result["raw_score"] >= result["score"]


def test_missing_or_unjustified_complexity_never_receives_credit(grade):
    grade["time_complexity_stated"] = False
    grade["space_complexity_supported"] = False
    result = assess(grade)
    assert result["score"] == 75
    assert [c["score"] for c in result["criteria"] if "complexity" in c["id"]] == [0, 0]
    assert len(result["adjustments"]) == 2


def test_strictest_cap_wins_and_low_confidence_is_visible(grade):
    grade.update(algorithm_present=False, fundamental_error=True,
                 meets_time_expectation=False, confidence="low",
                 instruction_manipulation_detected=True)
    result = assess(grade)
    assert result["score"] == 10
    assert "low_confidence" in result["flags"]
    assert "instruction_manipulation_detected" in result["flags"]


@pytest.mark.parametrize("mutation", [
    lambda g: g["criteria"][0].update(points=True),
    lambda g: g["criteria"][0].update(points=39.5),
    lambda g: g["criteria"][0].update(points=-1),
    lambda g: g["criteria"][1].update(points=40),
    lambda g: g["criteria"][0].update(id="algorithm"),
    lambda g: g["criteria"].pop(),
    lambda g: g.update(score=100),
    lambda g: g.update(confidence="certain"),
    lambda g: g.update(algorithm_present="true"),
    lambda g: g.update(limitations=["x" * 1001]),
])
def test_rejects_unsupported_or_malformed_provider_scores(grade, mutation):
    mutation(grade)
    with pytest.raises(WrittenGradingError):
        assess(grade)


@pytest.mark.parametrize("evidence", ["This fabricated quotation does not exist.", "", "   ", "...", "O(n)ish claims never written"])
def test_unverifiable_evidence_removes_only_that_credit_and_flags_review(grade, evidence):
    grade["criteria"][0].update(evidence=evidence)
    result = assess(grade)
    correctness = next(c for c in result["criteria"] if c["id"] == "correctness")
    assert correctness["score"] == 0 and correctness["evidence_verified"] is False
    assert result["score"] == 60 and result["raw_score"] == 60
    assert "unverified_evidence" in result["flags"] and result["unverified_evidence"] == ["correctness"]
    assert any("Correctness" in note for note in result["adjustments"])
    assert result["review_required"] is True


INDENTED = ("FUNCTION findOrder(numCourses, prerequisites):\n\n    Create an indegree array of size numCourses\n"
            "    FOR each [a, b] in prerequisites:\n        Add a to graph[b]\n        indegree[a] = indegree[a] + 1\n\n"
            "    WHILE queue is not empty:\n        course = Remove front element from queue\n    RETURN “result”")


@pytest.mark.parametrize("evidence", [
    # Real model behaviour: indentation stripped from multi-line quotes.
    "FOR each [a, b] in prerequisites:\nAdd a to graph[b]\nindegree[a] = indegree[a] + 1",
    # Several in-order lines with others skipped, and an elided quote.
    "Create an indegree array of size numCourses\nWHILE queue is not empty:",
    "FOR each [a, b] in prerequisites: ... RETURN \"result\"",
    # Collapsed whitespace, straight quotes and different letter case.
    "for each [a, b]   in prerequisites: add a to graph[b]",
])
def test_formatting_differences_in_genuine_evidence_are_accepted(grade, evidence):
    for item in grade["criteria"]:
        item["evidence"] = evidence
    result = validate_grade(grade, INDENTED, model="test-grading-model")
    assert result["score"] == 100 and "unverified_evidence" not in result["flags"]


@pytest.mark.parametrize("evidence", [
    "WHILE queue is not empty:\nFOR each [a, b] in prerequisites:",  # lines out of order
    "FOR each [a, b] in prerequisites: add b to graph[a]",           # subtly altered
])
def test_reordered_or_altered_evidence_is_not_accepted(grade, evidence):
    grade["criteria"][0]["evidence"] = evidence
    result = validate_grade(grade, INDENTED, model="test-grading-model")
    assert result["criteria"][0]["score"] == 0 and "unverified_evidence" in result["flags"]


def test_rejects_duplicate_json_keys_and_nonfinite_numbers(grade):
    with pytest.raises(WrittenGradingError):
        validate_grade('{"summary":"a","summary":"b"}', ANSWER, model="test")
    payload = json.dumps(grade).replace('"points": 40', '"points": NaN')
    with pytest.raises(WrittenGradingError):
        validate_grade(payload, ANSWER, model="test")


def test_zero_credit_requires_no_evidence(grade):
    for item in grade["criteria"]:
        item.update(points=0, evidence="")
    assert assess(grade)["score"] == 0


def test_configuration_never_contains_secret(monkeypatch):
    monkeypatch.delenv("CODZO_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("CODZO_WRITTEN_MODEL", raising=False)
    assert not configured()
    monkeypatch.setenv("OPENAI_API_KEY", "private-test-key")
    assert not configured()
    monkeypatch.setenv("CODZO_WRITTEN_MODEL", "test-model")
    assert configured()
    assert "private-test-key" not in json.dumps(grading_config())
    assert sum(c["max_score"] for c in grading_config()["criteria"]) == 100


def test_json_schema_is_strict_with_all_fields_required():
    schema = output_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])
    criterion = schema["$defs"]["CriterionOutput"]
    assert criterion["additionalProperties"] is False
    assert set(criterion["required"]) == set(criterion["properties"])
    assert "total_score" not in schema["properties"]
    assert "never recommend hiring or rejecting" in GRADING_INSTRUCTIONS


def provider_reply(grade):
    return {"id": "response-for-audit", "status": "completed",
            "output": [{"type": "reasoning", "summary": []}, {"type": "message", "content": [
                {"type": "output_text", "text": json.dumps(grade)}]}]}


def run_grade(monkeypatch, handler, *, answer=ANSWER, policy=None):
    monkeypatch.setenv("CODZO_OPENAI_API_KEY", "test-secret-key")
    monkeypatch.setenv("CODZO_WRITTEN_MODEL", "current-test-model")
    problem = copy.deepcopy(ProblemStore(PROJECT_ROOT / "problems").get("two-sum"))
    problem.hidden = [ProblemTestCase("private-case-name", hidden=True,
                     input_text="UNIQUE_PRIVATE_INPUT", expected_value="UNIQUE_PRIVATE_EXPECTED")]
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await WrittenGrader(client).grade(problem, answer, "Expected O(n) average time using a lookup map.", policy=policy)
    return asyncio.run(go())


def test_real_responses_wire_shape_privacy_and_frozen_policy(monkeypatch, grade):
    def handler(request):
        assert str(request.url) == "https://api.openai.com/v1/responses"
        assert request.headers["Authorization"] == "Bearer test-secret-key"
        payload = json.loads(request.content)
        assert payload["model"] == "frozen-assessment-model"
        assert payload["store"] is False
        assert payload["text"]["format"]["type"] == "json_schema"
        assert payload["text"]["format"]["strict"] is True
        assert "tools" not in payload
        context = json.loads(payload["input"][0]["content"][0]["text"])
        assert context["candidate_answer"] == ANSWER
        assert context["problem"]["title"] == "Two Sum"
        assert "UNIQUE_PRIVATE" not in request.content.decode()
        assert "private-case-name" not in request.content.decode()
        assert "roll_number" not in context and "name" not in context
        assert "class Solution" not in request.content.decode()  # no reference source
        return httpx.Response(200, json=provider_reply(grade), headers={"x-request-id": "audit-request"})
    result = run_grade(monkeypatch, handler, policy={"provider": "openai", "model": "frozen-assessment-model", "rubric_version": RUBRIC_VERSION})
    assert result["score"] == 100
    assert result["model"] == "frozen-assessment-model"
    assert result["provider_request_id"] == "audit-request"
    assert result["provider_response_id"] == "response-for-audit"
    assert "test-secret-key" not in json.dumps(result)


@pytest.mark.parametrize("problem_id", ["net-balances", "rotate-image"])
def test_public_contract_includes_struct_fields_and_mutated_output(monkeypatch, grade, problem_id):
    monkeypatch.setenv("CODZO_OPENAI_API_KEY", "test-secret-key")
    monkeypatch.setenv("CODZO_WRITTEN_MODEL", "test-model")
    problem = ProblemStore(PROJECT_ROOT / "problems").get(problem_id)
    def handler(request):
        payload = json.loads(request.content)
        context = json.loads(payload["input"][0]["content"][0]["text"])
        contract = context["problem"]["function"]
        if problem_id == "net-balances":
            assert contract["structs"]["Transaction"] == [
                {"name": "sender", "type": "string"},
                {"name": "receiver", "type": "string"},
                {"name": "amount", "type": "int"}]
        else:
            assert contract["returns"] == "void"
            assert contract["output_param"] == "matrix"
        assert context["problem"]["comparison"]["type"] == problem.comparator.type
        return httpx.Response(200, json=provider_reply(grade))
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await WrittenGrader(client).grade(problem, ANSWER)
    assert asyncio.run(go())["score"] == 100


@pytest.mark.parametrize("status,retryable", [(400, False), (401, False), (403, False), (408, True), (429, True), (500, True), (503, True)])
def test_provider_errors_are_not_zero_marks_and_do_not_leak_body(monkeypatch, status, retryable):
    def handler(_):
        return httpx.Response(status, text="sensitive-provider-body")
    with pytest.raises(WrittenGradingError) as caught:
        run_grade(monkeypatch, handler)
    assert caught.value.retryable is retryable
    assert "sensitive-provider-body" not in str(caught.value)
    assert f"HTTP {status}" in caught.value.diagnostic


def test_rate_limits_carry_wait_time_and_admin_diagnostic(monkeypatch):
    def handler(_):
        return httpx.Response(429, json={"error": {"message": "Rate limit reached for requests", "code": "rate_limit_exceeded"}},
                              headers={"retry-after": "7", "x-ratelimit-reset-tokens": "1m30s", "x-request-id": "req-77"})
    with pytest.raises(WrittenGradingError) as caught:
        run_grade(monkeypatch, handler)
    error = caught.value
    assert error.retryable and error.rate_limited and error.retry_after == 90
    assert "rate_limit_exceeded" in error.diagnostic and "req-77" in error.diagnostic
    assert "Rate limit reached" not in str(error)


def test_quota_exhaustion_requires_administrator_not_retries(monkeypatch):
    def handler(_):
        return httpx.Response(429, json={"error": {"message": "You exceeded your current quota", "code": "insufficient_quota"}})
    with pytest.raises(WrittenGradingUnavailable) as caught:
        run_grade(monkeypatch, handler)
    assert caught.value.retryable is False and "insufficient_quota" in caught.value.diagnostic


def test_incomplete_response_explains_output_token_limit(monkeypatch):
    reply = {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": []}
    with pytest.raises(WrittenGradingError) as caught:
        run_grade(monkeypatch, lambda _: httpx.Response(200, json=reply))
    assert caught.value.retryable and "CODZO_WRITTEN_MAX_OUTPUT_TOKENS" in caught.value.diagnostic


@pytest.mark.parametrize("model,env,expected", [
    ("gpt-4o", {}, 0.0), ("gpt-4.1-mini", {}, 0.0), ("o4-mini", {}, None), ("gpt-5-mini", {}, None),
    ("gpt-6-luna", {}, None),
    ("gpt-4o", {"CODZO_WRITTEN_TEMPERATURE": "none"}, None), ("gpt-4o", {"CODZO_WRITTEN_TEMPERATURE": "0.2"}, 0.2),
    ("gpt-4o", {"CODZO_WRITTEN_REASONING_EFFORT": "low"}, None),
])
def test_deterministic_temperature_only_where_supported(monkeypatch, grade, model, env, expected):
    from codzo.platform.written_grading import sampling_temperature
    for name in ("CODZO_WRITTEN_TEMPERATURE", "CODZO_WRITTEN_REASONING_EFFORT"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert sampling_temperature(model) == expected
    def handler(request):
        payload = json.loads(request.content)
        assert payload.get("temperature") == expected
        return httpx.Response(200, json=provider_reply(grade))
    assert run_grade(monkeypatch, handler, policy={"provider": "openai", "model": model, "rubric_version": RUBRIC_VERSION})["score"] == 100


def test_commentary_message_before_the_final_answer_is_ignored(monkeypatch, grade):
    reply = provider_reply(grade)
    reply["output"].insert(0, {"type": "message", "phase": "commentary", "role": "assistant", "content": [
        {"type": "output_text", "text": "We need to output the JSON schema. Classify each criterion."}]})
    reply["output"][-1]["phase"] = "final_answer"
    assert run_grade(monkeypatch, lambda _: httpx.Response(200, json=reply))["score"] == 100


@pytest.mark.parametrize("body", [
    {"status": "incomplete", "output": []},
    {"status": "completed", "output": []},
    {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": "not JSON"}]}]},
    {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": "{}"}, {"type": "output_text", "text": "{}"}]}]},
    {"status": "completed", "output": "malformed"},
])
def test_incomplete_ambiguous_and_malformed_response_requires_retry(monkeypatch, body):
    with pytest.raises(WrittenGradingError):
        run_grade(monkeypatch, lambda _: httpx.Response(200, json=body))


def test_refusal_requires_manual_review_not_a_numeric_grade(monkeypatch):
    reply = {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "Cannot assess"}]}]}
    with pytest.raises(WrittenGradingError) as caught:
        run_grade(monkeypatch, lambda _: httpx.Response(200, json=reply))
    assert caught.value.retryable is False


def test_timeout_is_retryable(monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout("private network error", request=request)
    with pytest.raises(WrittenGradingError) as caught:
        run_grade(monkeypatch, handler)
    assert caught.value.retryable is True


def test_no_key_never_calls_network(monkeypatch):
    monkeypatch.delenv("CODZO_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("CODZO_WRITTEN_MODEL", "test-model")
    problem = ProblemStore(PROJECT_ROOT / "problems").get("two-sum")
    with pytest.raises(WrittenGradingUnavailable):
        asyncio.run(WrittenGrader().grade(problem, ANSWER))


def test_oversized_answers_and_unsupported_policies_do_not_call_provider(monkeypatch, grade):
    def never(_):
        pytest.fail("Invalid input must not make an API call")
    with pytest.raises(WrittenGradingError):
        run_grade(monkeypatch, never, answer="x" * (MAX_WRITTEN_CHARS + 1))
    with pytest.raises(WrittenGradingUnavailable):
        run_grade(monkeypatch, never, policy={"rubric_version": "unsupported-version"})
