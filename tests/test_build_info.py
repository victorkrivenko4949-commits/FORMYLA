from subprocess import CalledProcessError, CompletedProcess

from services import build_info


def test_selectel_checkout_wins_over_stale_env(tmp_path, monkeypatch):
    (tmp_path / '.git').mkdir()
    monkeypatch.setenv('RENDER_GIT_COMMIT', 'a' * 40)
    monkeypatch.setenv('RENDER_GIT_BRANCH', 'old')

    def fake(cmd, **kwargs):
        assert cmd[:3] == ['git', '-C', str(tmp_path)]
        return CompletedProcess(cmd, 0, 'main\n' if '--abbrev-ref' in cmd else 'b' * 40 + '\n')

    monkeypatch.setattr(build_info.subprocess, 'run', fake)
    assert build_info.commit_info(tmp_path) == ('b' * 40, 'git_local', 'main')


def test_deploy_without_repo_cannot_inherit_parent_sha(tmp_path, monkeypatch):
    monkeypatch.setenv('RENDER_GIT_COMMIT', 'c' * 40)
    monkeypatch.delenv('RENDER_GIT_BRANCH', raising=False)
    monkeypatch.setattr(build_info.subprocess, 'run', lambda *a, **k: 1 / 0)
    assert build_info.commit_info(tmp_path) == ('c' * 40, 'render_env', 'unknown')
    monkeypatch.delenv('RENDER_GIT_COMMIT')
    assert build_info.commit_info(tmp_path) == ('unknown',) * 3


def test_branch_failure_does_not_replace_known_commit(tmp_path, monkeypatch):
    (tmp_path / '.git').touch()
    monkeypatch.setenv('RENDER_GIT_COMMIT', 'a' * 40)

    def fake(cmd, **kwargs):
        if '--abbrev-ref' in cmd:
            raise CalledProcessError(1, cmd)
        return CompletedProcess(cmd, 0, 'b' * 40)

    monkeypatch.setattr(build_info.subprocess, 'run', fake)
    assert build_info.commit_info(tmp_path) == ('b' * 40, 'git_local', 'unknown')


def test_application_can_identify_root_owned_deployment(tmp_path, monkeypatch):
    folder = tmp_path / '.git'
    (folder / 'refs/heads').mkdir(parents=True)
    (folder / 'HEAD').write_text('ref: refs/heads/master\n', encoding='ascii')
    monkeypatch.setenv('RENDER_GIT_COMMIT', 'a' * 40)

    def unavailable(*a, **k):
        raise CalledProcessError(128, 'git')

    monkeypatch.setattr(build_info.subprocess, 'run', unavailable)
    (folder / 'packed-refs').write_text('b' * 40 + ' refs/heads/master\n')
    assert build_info.commit_info(tmp_path) == ('b' * 40, 'git_head', 'master')
    (folder / 'refs/heads/master').write_text('c' * 40 + '\n')
    assert build_info.commit_info(tmp_path) == ('c' * 40, 'git_head', 'master')
    (folder / 'HEAD').write_text('ref: refs/heads/../../../outside')
    assert build_info.commit_info(tmp_path)[1] == 'render_env'
