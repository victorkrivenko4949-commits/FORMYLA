"""Check photo-only submission without live OCR, grading or file storage."""

_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="


def test_submit_ai_photo_only_ok(auth_client, daily_set_with_items, monkeypatch):
    from daily_tasks.models import DailyTaskItem
    from daily_tasks import routes
    from services import ai_tutor_review, solution_ocr

    item = DailyTaskItem.query.filter_by(daily_set_id=daily_set_with_items.id).first()
    assert item is not None
    transcript = "Вычислим произведение 6 * 7 = 42"
    reviews = []
    saved = []

    def review(**kwargs):
        reviews.append(kwargs["user_solution"])
        return dict(is_correct=True, score=1.0, confidence=1.0, category="correct",
                    feedback="Решение принято")

    monkeypatch.setattr(solution_ocr, "_ocr_deepseek_vision", lambda *args: transcript)
    monkeypatch.setattr(ai_tutor_review, "review_attempt", review)
    monkeypatch.setattr(routes, "_save_solution_photos", lambda uid, photos: saved.extend(photos))
    resp = auth_client.post(
        f"/daily_tasks/{item.id}/submit_ai?source=set",
        json={"user_answer": "42", "user_solution": "", "solution_images_b64": [_PNG]},
    )
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["status"] == "success"
    assert len(reviews) == 1 and "6 * 7 = 42" in reviews[0]
    assert saved == [_PNG]
    assert item.user_answer == "42"
