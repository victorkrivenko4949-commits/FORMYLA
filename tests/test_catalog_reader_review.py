"""The opt-in catalog must not publish material still under review."""
import json
from types import SimpleNamespace

from flask import Flask
import pytest


@pytest.mark.parametrize("admin_first", [False, True])
def test_review_does_not_cross_roles_or_short_links(monkeypatch, admin_first):
    from routes import olymp_catalog as catalog

    app = Flask(__name__)
    app.register_blueprint(catalog.olymp_catalog_bp)
    viewer = SimpleNamespace(is_authenticated=True, is_admin=False)
    monkeypatch.setattr(catalog, "current_user", viewer)
    monkeypatch.setenv("OLYMP_CATALOG_USERS", "*")
    base = dict(olymp="Проверка", slug="sample", day=1, source="", check_note="", grade="9", year=2025, round="Финал", text="Условие", solution="Решение",
                answer="7", status="official", fig_statement=[], fig_solution=[])
    rows = [dict(base, num=str(i), uid=prefix.ljust(64, "0"), **extra)
            for i, (prefix, extra) in enumerate([
                ("a1", {}), ("a2", {"needs_review": True}),
                ("b1", {"garbled": True}), ("b2", {"quality_issues": [{"code": "fig_missing"}]}),
                ("c1", {})], 1)]
    rows[2]["status"] = "needs_review"
    rows[2]["garbled"] = False
    monkeypatch.setattr(catalog, "_cache", {
        "sample": rows, "_index": [{"slug": "sample", "name": "Проверка", "count": 5,
                                     "with_figs": 0, "years": [2025, 2025]}],
    })
    def render(_template, **context):
        if "t" in context:
            return {"next": (context["next_t"] or {}).get("num"),
                    "prev": (context["prev_t"] or {}).get("num")}
        return {"total": context["total"], "count": context.get("count")}

    monkeypatch.setattr(catalog, "render_template", render)
    monkeypatch.setattr(catalog, "get_or_prepare", lambda *a, **k: pytest.fail("unreviewed tutor call"))
    client = app.test_client()
    root = "/olymp-catalog/sample"
    for admin in (admin_first, not admin_first, admin_first):
        viewer.is_admin = admin
        expected = 5 if admin else 2
        assert client.get(root + "?grade=9").json == {"count": expected, "total": expected}
        assert client.get(root + "/a").status_code == 404
        assert client.get(root + "/a1").json["next"] == ("2" if admin else "5")
        assert client.get(root + "/c1").json["prev"] == ("4" if admin else "1")
        download = client.get(root + "/export/json?grade=9")
        assert download.status_code == 200 and len(json.loads(download.data)) == expected
        for key in ["a2", "b1", "b2"]:
            for suffix in ["", "/export/json", "/export/worksheet"]:
                assert client.get(root + "/" + key + suffix).status_code == (200 if admin else 404)
            if not admin:
                for endpoint in ("chat", "prepare"):
                    response = client.post("/olymp-catalog/api/tutor/" + endpoint,
                                           json={"slug": "sample", "uid": key})
                    assert response.status_code == 404
        assert len(catalog._cache["sample"]) == 5
