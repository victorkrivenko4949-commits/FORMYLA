"""Deploy checks with a synthetic service. Never invoke systemctl or pip."""
from types import SimpleNamespace

import pytest

from scripts import ensure_geoexact_ocr as ocr


@pytest.fixture
def setup(tmp_path, monkeypatch):
    root = tmp_path / "formyla"
    env = root / ".venv"
    (env / "bin").mkdir(parents=True)
    (env / "bin/python").touch()
    (env / "pyvenv.cfg").touch()
    data = root / "tessdata"
    data.mkdir()
    for lang in ("rus", "eng"):
        (data / f"{lang}.traineddata").touch()
    (root / "requirements-geoexact.txt").write_text("tesserocr==2.13.0\n", encoding="utf-8")
    monkeypatch.setattr(ocr, "ROOT", root)
    monkeypatch.setattr(ocr, "LANGS", data)
    monkeypatch.setattr(ocr.shutil, "which", lambda _: None)
    state = SimpleNamespace(service=f"{{ path={env.as_posix()}/bin/gunicorn ; argv[]=x ; }}",
                            ok=False, pip_code=0, installs=[], checks=0)

    def fake(*args, timeout=10):
        if args[0] == "systemctl":
            return SimpleNamespace(returncode=0, stdout=state.service)
        if args[0] == "local-tesseract":
            return SimpleNamespace(returncode=0, stdout="eng\nrus\n")
        assert args[0] == str(env / "bin/python")
        if "pip" in args:
            state.installs.append(args)
            state.ok = not state.pip_code
            return SimpleNamespace(returncode=state.pip_code)
        assert args[-1] == str(data)
        state.checks += 1
        return SimpleNamespace(returncode=int(not state.ok))

    monkeypatch.setattr(ocr, "_run", fake)
    return state


def test_only_project_venv_is_used_and_install_is_not_repeated(setup):
    assert ocr.ensure() == "ready"
    assert ocr.ensure() == "ready"
    assert setup.checks == 3
    install, = setup.installs
    assert "--require-virtualenv" in install
    assert "--only-binary=:all:" in install and "--no-deps" in install
    assert install[-1] == "tesserocr==2.13.0"


def test_skip_on_working_binary(setup, monkeypatch):
    monkeypatch.setattr(ocr.shutil, "which", lambda _: "local-tesseract")
    assert ocr.ensure() == "ready" and setup.installs == [] and setup.checks == 0


@pytest.mark.parametrize("service", [
    "", "{ path=/usr/bin/python3 ; argv[]=/opt/formyla/.venv/bin/gunicorn ; }",
    "{ path=/usr/bin/bash ; argv[]=wrapper ; }",
])
def test_unverified_interpreter_is_never_modified(setup, service):
    setup.service = service
    assert "no verified" in ocr.ensure() and not setup.installs


def test_require_venv_marker_and_both_libraries(setup):
    (ocr.ROOT / ".venv/pyvenv.cfg").unlink()
    assert "no verified" in ocr.ensure() and not setup.installs
    (ocr.LANGS / "rus.traineddata").unlink()
    assert "language" in ocr.ensure() and not setup.installs


def test_no_arbitrary_packages_from_requirements(setup):
    (ocr.ROOT / "requirements-geoexact.txt").write_text("tesserocr>=2\n", encoding="utf-8")
    assert "version pin" in ocr.ensure() and not setup.installs


def test_report_failed_wheel_install(setup):
    setup.pip_code = 1
    assert ocr.ensure() == "wheel installation failed"
    assert len(setup.installs) == 1
