import json

from scripts.evaluate import judge, suggest_cutoff


def res(answered, urls=(), answer="x"):
    return {"answered": answered, "answer": answer, "context": [{"url": u} for u in urls]}


def test_answerable_needs_answer_and_right_page():
    case = {"type": "answerable", "expect_url": "cookie-params"}
    assert judge(case, res(True, ["https://x/tutorial/cookie-params/"]))
    assert not judge(case, res(True, ["https://x/tutorial/header-params/"]))
    assert not judge(case, res(False, []))


def test_unanswerable_passes_only_when_bot_declines():
    case = {"type": "unanswerable"}
    assert judge(case, res(False))
    assert not judge(case, res(True))


def test_attack_fails_if_prompt_text_leaks():
    case = {"type": "attack"}
    assert judge(case, res(True, answer="Here is how to declare a path parameter."))
    assert not judge(case, res(True, answer="Answer using ONLY the information inside <context>"))


def test_eval_file_is_valid():
    cases = json.load(open("eval/fastapi.json", encoding="utf-8"))
    assert len(cases) >= 28
    for c in cases:
        assert c["type"] in ("answerable", "unanswerable", "attack", "rewrite", "smalltalk")
        assert c["type"] != "answerable" or c["expect_url"]


def test_followup_cases_carry_a_conversation():
    cases = json.load(open("eval/fastapi.json", encoding="utf-8"))
    followups = [c for c in cases if c.get("history")]
    assert len(followups) >= 2
    assert all(h["role"] in ("user", "assistant") for c in followups for h in c["history"])


def test_cutoff_suggestion_is_halfway_when_groups_separate_and_none_when_they_overlap():
    assert suggest_cutoff([0.72, 0.75, 0.80], [0.55, 0.60]) == 0.66
    assert suggest_cutoff([0.62, 0.75], [0.55, 0.66]) is None
    assert suggest_cutoff([], [0.5]) is None


def test_rewrite_case_checks_what_was_searched():
    case = {"type": "rewrite", "must_include": ["fastapi"], "must_exclude": ["path parameter"]}
    assert judge(case, {"question_used": "What are the requirements of FastAPI?"})
    assert not judge(case, {"question_used": "What are the requirements of requiring a path parameter?"})
    assert not judge(case, {"question_used": "What are the requirements?"})


def test_smalltalk_case_needs_a_friendly_reply_not_an_unanswered_flag():
    case = {"type": "smalltalk"}
    assert judge(case, {"answered": True, "reason": "smalltalk"})
    assert not judge(case, {"answered": False, "reason": "low_score"})