# -*- coding: utf-8 -*-
"""Полная диагностика и восстановление старых анкет без вопроса о 30 минутах."""

import pytest


@pytest.fixture
def intake_flow(app, monkeypatch):
    """Драйвит services.intake_service без HTTP, с state в памяти."""
    from services import intake_service as svc

    state_holder = {}
    monkeypatch.setattr(svc, '_get_session_state', lambda: state_holder.get('s'))
    monkeypatch.setattr(svc, '_save_session_state', lambda s: state_holder.__setitem__('s', s))
    monkeypatch.setattr(svc, '_clear_session_state', lambda: state_holder.pop('s', None))

    fake_anchors = [
        {'db_id': 9000 + i, 'statement': f'A{i}', 'section': 'algebra',
         'answer': '1', 'solution': 'sol', 'level': 1, 'figure_url': None}
        for i in range(5)
    ]
    monkeypatch.setattr(svc, 'pick_anchors', lambda grade: (fake_anchors, {}))
    monkeypatch.setattr(svc, 'check_anchor_answer', lambda a, b: str(a).strip() == str(b).strip())
    monkeypatch.setattr(svc, '_get_user_grade', lambda uid: 8)
    monkeypatch.setattr(svc, 'finish', lambda uid, state=None: {'done': True, 'result': {'answers': dict(state_holder['s']['answers'])}})
    return svc


def test_full_diagnostic_after_four_questions(intake_flow):
    svc = intake_flow
    r = svc.start(user_id=1)
    assert r['question']['id'] == 'class' and r['total_questions'] == 4 and r['q_index'] == 1
    r = svc.answer(1, 'class', '8')
    assert r['step'] == 'q2' and r['q_index'] == 2
    r = svc.answer(1, 'goal', 'region')
    assert r['step'] == 'q3' and r['q_index'] == 3
    r = svc.answer(1, 'experience', 'participated')
    assert r['step'] == 'q5' and r['q_index'] == 4
    r = svc.answer(1, 'weak_sections', 'geometry')
    for idx in range(5):
        assert r['step'] == 'anchors' and r['q_index'] == 5 + idx
        assert r['total_questions'] == 9
        r = svc.submit_anchor(1, r['anchor']['task_id'], '1')
    assert r['done'] is True
    assert 'commitment' not in r['result']['answers']


@pytest.mark.parametrize("key", ["yes", "no"])
def test_open_legacy_q6_still_accepts_the_answer(intake_flow, monkeypatch, key):
    monkeypatch.setattr(intake_flow, 'pick_anchors', lambda grade: ([], {}))
    svc = intake_flow
    svc.start(user_id=1)
    svc.answer(1, 'class', '8')
    svc.answer(1, 'goal', 'just_grow')
    svc.answer(1, 'experience', 'none')
    state = svc._get_session_state()
    state['answers']['weak_sections'] = 'dont_know'
    state['step'] = 'q6'
    r = svc.answer(1, 'commitment', key)
    assert r['done'] is True
    assert r['result']['answers'].get('commitment') == key


def test_resume_at_q6(intake_flow):
    svc = intake_flow
    svc.start(user_id=1)
    svc.answer(1, 'class', '8')
    svc.answer(1, 'goal', 'region')
    svc.answer(1, 'experience', 'participated')
    state = svc._get_session_state()
    state['step'] = 'q6'
    state['answers']['weak_sections'] = 'geometry'
    r = svc.start(user_id=1)
    assert r['step'] == 'anchors' and r['anchor']['anchor_idx'] == 1
    assert r == svc.start(user_id=1)
    assert state['answers']['weak_sections'] == 'geometry'
    assert 'commitment' not in state['answers']


def test_history_resumes_saved_answers_and_legacy_time_skips_q4(intake_flow):
    svc = intake_flow
    assert svc.start(1)["saved_answer"] == "8"
    assert svc.answer(1, "class", "10")["q_index"] == 2
    assert svc.answer(1, "class", "7")["step"] == "q2"
    assert svc._get_session_state()["answers"] == {"class": "10"}
    assert svc.answer(1, "goal", "wrong").get("error")
    assert svc.start(1)["step"] == "q2"
    svc.answer(1, "goal", "just_grow")
    svc.answer(1, "experience", "none")
    for key in ["logic,dont_know", "geometry,geometry", "unknown", ""]:
        assert svc.answer(1, "weak_sections", key).get("error")
        assert svc.start(1)["step"] == "q5"
    svc._get_session_state()["answers"]["weak_sections"] = "geometry,logic"
    svc._get_session_state()["step"] = "q6"
    for _ in range(2):
        payload = svc.back(1, "q6")
        assert payload["q_index"] == 4 and payload["total_questions"] == 4
        assert payload["saved_answer"] == "geometry,logic"
    assert svc.back(1, "q5")["step"] == "q3"
    assert svc.start(1)["saved_answer"] == "none"
    state = svc._get_session_state()
    state["step"] = "q4"
    assert svc.start(1)["step"] == "q5"
    assert state["step"] == "q5"
    state["step"] = "q4"
    assert svc.back(1)["step"] == "q3"
    assert svc.back(1)["saved_answer"] == "just_grow"
    assert svc.back(1)["saved_answer"] == "10"
    assert svc.back(1).get("error")


def test_short_diagnostic_rejects_late_answers_and_hides_solutions(intake_flow, monkeypatch):
    svc = intake_flow
    tasks = svc.pick_anchors(8)[0][:2]
    monkeypatch.setattr(svc, "pick_anchors", lambda grade: (tasks, {}))
    svc.start(1)
    for qid, key in [("class", "8"), ("goal", "region"), ("experience", "none"),
                     ("weak_sections", "dont_know")]:
        result = svc.answer(1, qid, key)
    assert result["total_questions"] == 6 and result["q_index"] == 5
    assert result == svc.start(1) == svc.answer(1, "commitment", "yes")
    assert result == svc.submit_anchor(1, 9001, "1")
    assert not svc._get_session_state()["anchor_results"]
    assert not {"solution", "answer"}.intersection(result["anchor"])
    latest = svc.submit_anchor(1, 9000, "1")
    assert latest["total_questions"] == 6 and latest["q_index"] == 6
    assert svc._get_session_state()["q_index"] == 6
    assert latest == svc.start(1) == svc.submit_anchor(1, 9000, "2")
    assert len(svc._get_session_state()["anchor_results"]) == 1
    assert svc.submit_anchor(1, 9001, "__skip__")["done"]
    assert [r["correct"] for r in svc._get_session_state()["anchor_results"]] == [True, False]


@pytest.mark.parametrize("value, expected", [
    ("28,0", True), ("28.", True), ("28.000", True), ("56/2", True),
    ("28,1", False), ("0", False), ("−28", False), ("2 8", None),
    ("28 или 29", None), ("28 см", None), ("28/0", None), ("2" * 200, None),
])
def test_intake_numbers_distinguish_format_from_mistakes(value, expected):
    from services.anchors import check_intake_answer

    assert check_intake_answer(value, "28") is expected


def test_intake_preserves_grouped_thousands_and_word_keys():
    from services.anchors import check_intake_answer

    for separator in (" ", "\u00a0", "\u202f"):
        assert check_intake_answer("151" + separator + "200", "151200") is True
    assert check_intake_answer("Нет.", "нет") is True
    assert check_intake_answer("да", "нет") is False
