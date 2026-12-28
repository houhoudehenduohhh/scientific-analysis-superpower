"""Console policy on the production Runtime and Git launch paths."""

import hashlib
import os
from pathlib import Path
import subprocess


def test_background_process_flags(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "skills/subagent-driven-development/scripts"))
    import runtime_harness
    import sdd_unit_git

    launches = []
    content = b"\0binary\r\n"

    def record(argv, **options):
        launches.append(options.get("creationflags", 0))
        if "ls-tree" in argv:
            stdout = "100644 blob " + "1" * 40 + "\tentry.py"
        else:
            stdout = content
        return subprocess.CompletedProcess(argv, 0, stdout, b"")

    monkeypatch.setattr(subprocess, "run", record)
    assert runtime_harness.execute_step(["example"], tmp_path, 1, {}, {}, None, None) == (0, None)
    sdd_unit_git.git(tmp_path, "status")
    runtime_harness.verify_completed_code(
        {"path": str(tmp_path / "entry.py"), "sha256": hashlib.sha256(content).hexdigest()},
        tmp_path, "HEAD")
    expected = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    assert launches == [expected] * 4  # Runtime, git status, ls-tree, cat-file
