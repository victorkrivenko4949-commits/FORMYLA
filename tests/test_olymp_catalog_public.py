"""Public reading and restricted catalog actions, without production DB setup."""
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask
from flask_login import LoginManager

from routes import olymp_catalog as catalog

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def app(monkeypatch):
    monkeypatch.delenv("OLYMP_CATALOG_USERS", raising=False)
    monkeypatch.setenv("OLYMP_CATALOG_NAV", "1")
    app = Flask(__name__, template_folder=str(ROOT / "templates"))
    app.config.update(TESTING=True, SECRET_KEY="test")
    app.jinja_env.globals["tg_trial_state"] = lambda: {}
    login = LoginManager(app)
    login.user_loader(lambda uid: None)
    catalog.install_olymp_catalog(app)
    for endpoint in re.findall(r"url_for\('([^']+)'", (ROOT / "templates/base.html").read_text("utf8")):
        if endpoint not in app.view_functions:
            app.add_url_rule("/_stub/" + endpoint, endpoint, lambda: "")
    return app


@pytest.mark.parametrize("authenticated", [False, True])
def test_public_reading(app, monkeypatch, authenticated, tmp_path):
    if authenticated:
        viewer = SimpleNamespace(is_authenticated=True, is_admin=False, role="student", id=2, today_quest=lambda: None)
        monkeypatch.setattr(catalog, "current_user", viewer)
        app.login_manager.request_loader(lambda req: viewer)
    client = app.test_client()
    root = "/olymp-catalog/"
    index = client.get(root)
    assert index.status_code == 200 and b'/olymp-catalog/euler"' in index.data
    row = next(t for t in catalog._load("euler") if not catalog._for_review(t))
    task = "euler/" + row["uid"][:12]
    listing = client.get(root + "euler?grade=" + str(row["grade"]))
    assert listing.status_code == 200 and task.encode() in listing.data
    page = client.get(root + task)
    assert page.status_code == 200
    assert b'id="oc-tutor"' not in page.data and b"/export/" not in page.data
    monkeypatch.setattr(catalog, "_FIG_DIR", str(tmp_path))
    (tmp_path / "sample.png").write_bytes(b"sample")
    assert client.get(root + "figures/sample.png").data == b"sample"
    for suffix in ("qa", "gaps", "other", "quarantine", "euler/export/json", task + "/export/md"):
        assert client.get(root + suffix).status_code == 404
    for action in ("prepare", "chat"):
        response = client.post(root + "api/tutor/" + action, json={})
        assert response.status_code == 404 and response.json["error"] == "not_found"


def test_restricted_tools(monkeypatch):
    user = SimpleNamespace(is_authenticated=True, nickname="reader", is_admin=False)
    monkeypatch.setenv("OLYMP_CATALOG_USERS", "editor")
    assert not catalog.is_catalog_user(user)
    user.is_admin = True
    assert catalog.is_catalog_user(user)
    user.is_admin = False
    for allowed in ("editor,reader", "*"):
        monkeypatch.setenv("OLYMP_CATALOG_USERS", allowed)
        assert catalog.is_catalog_user(user)
