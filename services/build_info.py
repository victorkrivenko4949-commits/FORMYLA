"""Identify the code actually checked out on the server at worker startup."""
import os
from pathlib import Path
import re
import subprocess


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

    # Containers built without the checkout can still supply a release revision.
    sha = os.environ.get('RENDER_GIT_COMMIT')
    if sha:
        return sha, 'render_env', os.environ.get('RENDER_GIT_BRANCH') or 'unknown'
    return 'unknown', 'unknown', 'unknown'
