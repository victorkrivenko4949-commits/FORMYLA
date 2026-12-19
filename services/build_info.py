"""Identify the code actually checked out on the server at worker startup."""
import os
from pathlib import Path
import re
import subprocess


def _checkout_head(root):
    """Read only revision metadata when the worker and checkout have different owners."""
    git_dir = root / '.git'
    try:
        head = (git_dir / 'HEAD').read_text('utf-8').strip()
        branch = 'HEAD'
        if head.startswith('ref: refs/heads/'):
            ref = head[5:]
            branch = ref[len('refs/heads/'):]
            if not re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_./-]*', branch) or '..' in branch:
                return None
            target = (git_dir / ref).resolve()
            if not target.is_relative_to(git_dir.resolve()):
                return None
            if target.is_file():
                head = target.read_text('ascii').strip()
            else:
                with (git_dir / 'packed-refs').open(encoding='utf-8') as fp:
                    head = next((line.split(' ', 1)[0] for line in fp
                                 if line.rstrip().endswith(' ' + ref)), '')
        if re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', head):
            return head, 'git_head', branch
    except (OSError, UnicodeError, RuntimeError):
        pass
    return None


def commit_info(root: Path):
    # A Selectel checkout can retain RENDER_GIT_COMMIT from an earlier deployment.
    # Do not let git walk up to an unrelated repository in a parent directory.
    if (root / '.git').exists():
        try:
            def git(*args):
                return subprocess.run(
                    ['git', '-C', str(root), *args], capture_output=True,
                    text=True, timeout=3, check=True,
                ).stdout.strip()

            sha = git('rev-parse', '--verify', 'HEAD')
            if re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', sha):
                try:
                    branch = git('rev-parse', '--abbrev-ref', 'HEAD')
                except (OSError, subprocess.SubprocessError):
                    branch = 'unknown'
                return sha, 'git_local', branch or 'unknown'
        except (OSError, subprocess.SubprocessError):
            pass

        checkout = _checkout_head(root)
        if checkout:
            return checkout

    # Containers built without the checkout can still supply a release revision.
    sha = os.environ.get('RENDER_GIT_COMMIT')
    if sha:
        return sha, 'render_env', os.environ.get('RENDER_GIT_BRANCH') or 'unknown'
    return 'unknown', 'unknown', 'unknown'
