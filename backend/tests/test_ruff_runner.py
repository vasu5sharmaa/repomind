"""Tests for isolated Ruff runner, fallback behavior, and cross-scanner normalization."""

import hashlib
import json
from pathlib import Path

import pytest

from app.analyzers.quality_security_analyzer import (
    AnalysisFindingDraft,
    analyze_snapshot_ast,
    normalize_and_limit_findings,
    reconcile_analysis_coverage,
)
from app.analyzers.ruff_runner import (
    _build_sanitized_env,
    clear_ruff_identity_cache,
    probe_trusted_ruff_identity,
    resolve_trusted_ruff_command,
    run_ruff_on_snapshot,
)
from app.analyzers.source_snapshot import SnapshotFile, SourceSnapshot
from app.core.config import Settings


def _make_snapshot(files: list[tuple[str, str]], repo_id: str = "repo-ruff") -> SourceSnapshot:
    items = []
    for path, content in files:
        raw = content.encode("utf-8")
        items.append(
            SnapshotFile(
                file_path=path,
                language="Python",
                content=content,
                sha256=hashlib.sha256(raw).hexdigest(),
                size_bytes=len(raw),
                line_count=len(content.splitlines()),
            )
        )
    return SourceSnapshot(
        repository_id=repo_id,
        parse_run_id="parse-ruff",
        files=tuple(items),
        file_statuses=(),
        total_repo_files=len(items),
        total_source_bytes=sum(i.size_bytes for i in items),
        analyzed_files_count=len(items),
        skipped_files_count=0,
        failed_files_count=0,
        unsupported_files_count=0,
        truncated=False,
        truncation_reasons=(),
    )


class _FakePipe:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self._offset = 0
        self.closed = False

    def read(self, n: int = -1) -> bytes:
        if self._offset >= len(self._data):
            return b""
        if n < 0:
            chunk = self._data[self._offset :]
            self._offset = len(self._data)
            return chunk
        chunk = self._data[self._offset : self._offset + n]
        self._offset += len(chunk)
        return chunk

    def close(self) -> None:
        self.closed = True


class _FakePopen:
    def __init__(
        self,
        *,
        returncode: int,
        stdout_bytes: bytes = b"[]",
        stderr_bytes: bytes = b"",
        hang: bool = False,
        captured: dict[str, object] | None = None,
    ) -> None:
        self._rc = returncode
        self._hang = hang
        self._killed = False
        self._waited = False
        self._captured = captured if captured is not None else {}
        self.stdout = _FakePipe(stdout_bytes)
        self.stderr = _FakePipe(stderr_bytes)

    def __call__(self, cmd, **kwargs):
        self._captured["cmd"] = list(cmd)
        self._captured["kwargs"] = kwargs
        return self

    def poll(self):
        if self._killed:
            return -9
        if self._hang:
            return None
        return self._rc

    @property
    def returncode(self):
        return -9 if self._killed else self._rc

    def kill(self) -> None:
        self._killed = True
        self._hang = False

    def wait(self, timeout=None) -> int:
        self._waited = True
        return -9 if self._killed else self._rc


def test_real_ruff_isolated_ignores_malicious_config_and_executes_zero_repo_code(
    tmp_path: Path,
) -> None:
    """Real Ruff scans isolated snapshot without touching malicious repo configs or execution."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    repo_root = settings.repos_dir / "malicious-repo"
    repo_root.mkdir(parents=True, exist_ok=True)
    # Create malicious repo pyproject.toml & sentinel proof if executed (never copied into snapshot)
    (repo_root / "pyproject.toml").write_text("[tool.ruff.lint]\nselect = []\n", encoding="utf-8")
    pwned = tmp_path / "pwned.txt"
    sample_py = (
        f"import subprocess\n"
        f"from pathlib import Path\n"
        f"Path({str(pwned)!r}).write_text('executed')\n"
        "SECRET_PASSWORD = 'REAL_SECRET_VALUE_999'\n"
        "def bad(items=[]):\n"
        "    subprocess.run('ls', shell=True)\n"
        "    return items\n"
    )
    snap = _make_snapshot([("pkg/sample.py", sample_py)], repo_id="malicious-repo")

    cmd = resolve_trusted_ruff_command(repo_root)
    assert cmd is not None
    assert not Path(cmd[0]).is_relative_to(repo_root)

    res = run_ruff_on_snapshot(snap, settings=settings, repo_root=repo_root)
    assert res.scanner_status.status == "completed"
    assert res.scanner_status.files_scanned == 1
    assert not pwned.exists()

    codes = {f.rule_id for f in res.findings}
    assert "B006" in codes
    assert "S602" in codes
    for finding in res.findings:
        assert finding.file_path == "pkg/sample.py"
        assert "REAL_SECRET_VALUE_999" not in finding.title
        assert "REAL_SECRET_VALUE_999" not in finding.description
        assert "REAL_SECRET_VALUE_999" not in repr(finding.evidence)


def test_ruff_sanitized_env_and_subprocess_security_flags(tmp_path: Path) -> None:
    """Subprocess invocation enforces shell=False, isolated cwd, sanitized env, and temp cleanup."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    snap = _make_snapshot([("mod.py", "def f(x=[]):\n    return x\n")])
    captured: dict[str, object] = {}
    valid_diag = json.dumps(
        [
            {
                "code": "B006",
                "message": "raw leaked detail should not appear",
                "filename": "../workspace/mod.py",
                "location": {"row": 1, "column": 1},
                "end_location": {"row": 1, "column": 10},
            }
        ]
    ).encode("utf-8")
    fake = _FakePopen(returncode=1, stdout_bytes=valid_diag, captured=captured)

    res = run_ruff_on_snapshot(
        snap,
        settings=settings,
        command_resolver=lambda _root: ["/trusted/ruff"],
        popen_fn=fake,
    )
    assert res.scanner_status.status == "completed"
    assert len(res.findings) == 1
    assert "raw leaked detail" not in res.findings[0].description

    kwargs = captured["kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs["shell"] is False
    cmd = captured["cmd"]
    assert isinstance(cmd, list)
    assert "--isolated" in cmd
    assert "--no-cache" in cmd
    assert "--fix" not in cmd

    cwd_used = Path(str(kwargs["cwd"]))
    assert cwd_used.name == "__env_isolation"
    assert not cwd_used.exists()  # Temporary directory cleaned up after run

    iso_env = _build_sanitized_env(tmp_path)
    assert "PYTHONPATH" not in iso_env
    assert iso_env["PYTHONNOUSERSITE"] == "1"
    assert iso_env["PYTHONSAFEPATH"] == "1"
    assert iso_env["RUFF_NO_CACHE"] == "1"


def test_ruff_failure_paths_and_ast_only_fallback_coverage(tmp_path: Path) -> None:
    """Timeout, overflow, bad JSON, out-of-scope paths, disabled & missing fall back safely."""
    settings = Settings(
        environment="test",
        data_dir=tmp_path / "data",
        analysis_ruff_timeout_seconds=5,
        analysis_max_tool_output_bytes=4096,
    )
    snap = _make_snapshot([("a.py", "def f():\n    eval(x)\n")])
    ast_res = analyze_snapshot_ast(snap, settings=settings)

    # 1. Disabled scanner
    disabled_settings = Settings(
        environment="test",
        data_dir=tmp_path / "data2",
        analysis_ruff_enabled=False,
    )
    disabled_res = run_ruff_on_snapshot(snap, settings=disabled_settings)
    assert disabled_res.scanner_status.status == "disabled"
    cov_disabled = reconcile_analysis_coverage(
        snapshot=snap,
        ast_result=ast_res,
        scanner_statuses=[*ast_res.scanner_statuses, disabled_res.scanner_status],
    )
    assert cov_disabled.is_complete_coverage is False
    assert cov_disabled.fully_analyzed_files == 0
    assert cov_disabled.partially_analyzed_files == 1

    # 2. Missing executable fallback
    unavail = run_ruff_on_snapshot(
        snap,
        settings=settings,
        command_resolver=lambda _root: None,
    )
    assert unavail.scanner_status.status == "unavailable"

    # 3. Nonzero error exit code
    err_exit = run_ruff_on_snapshot(
        snap,
        settings=settings,
        command_resolver=lambda _root: ["/trusted/ruff"],
        popen_fn=_FakePopen(returncode=2, stdout_bytes=b""),
    )
    assert err_exit.scanner_status.status == "failed"

    # 3b. Exit code 1 with empty stdout must fail, never silently report 0 issues
    empty_rc1 = run_ruff_on_snapshot(
        snap,
        settings=settings,
        command_resolver=lambda _root: ["/trusted/ruff"],
        popen_fn=_FakePopen(returncode=1, stdout_bytes=b""),
    )
    assert empty_rc1.scanner_status.status == "failed"

    # 4. Invalid JSON
    bad_json = run_ruff_on_snapshot(
        snap,
        settings=settings,
        command_resolver=lambda _root: ["/trusted/ruff"],
        popen_fn=_FakePopen(returncode=1, stdout_bytes=b"{not-json"),
    )
    assert bad_json.scanner_status.status == "failed"

    # 5. Out-of-scope filename rejected
    evil_diag = json.dumps(
        [
            {
                "code": "S102",
                "filename": "../../outside.py",
                "location": {"row": 1, "column": 1},
                "end_location": {"row": 1, "column": 5},
            }
        ]
    ).encode("utf-8")
    out_of_scope = run_ruff_on_snapshot(
        snap,
        settings=settings,
        command_resolver=lambda _root: ["/trusted/ruff"],
        popen_fn=_FakePopen(returncode=1, stdout_bytes=evil_diag),
    )
    assert out_of_scope.scanner_status.status == "failed"

    # 6. Output overflow kills/reaps process and truncates cleanly
    huge_stdout = b"[" + (b'{"code":"E501"},' * 500)
    overflow_fake = _FakePopen(returncode=1, stdout_bytes=huge_stdout, hang=True)
    overflow_res = run_ruff_on_snapshot(
        snap,
        settings=settings,
        command_resolver=lambda _root: ["/trusted/ruff"],
        popen_fn=overflow_fake,
    )
    assert overflow_res.scanner_status.status == "failed"
    assert overflow_res.scanner_status.truncated is True
    assert overflow_fake._killed is True
    assert overflow_fake._waited is True

    # 7. Timeout terminates/reaps process cleanly
    tiny_timeout_settings = Settings(
        environment="test",
        data_dir=tmp_path / "data3",
        analysis_ruff_timeout_seconds=5,
    )
    hang_fake = _FakePopen(returncode=0, hang=True)
    # Adjust deadline check directly via small monkeypatched timeout_seconds attribute replacement
    import time as time_mod

    orig_monotonic = time_mod.monotonic
    calls = {"n": 0}

    def fast_clock() -> float:
        calls["n"] += 1
        if calls["n"] <= 3:
            return 100.0 + (calls["n"] * 0.01)
        return 200.0

    # Patch module clock temporarily inside test via importlib lookup
    import app.analyzers.ruff_runner as rr_mod

    rr_mod.time.monotonic = fast_clock
    try:
        timeout_res = run_ruff_on_snapshot(
            snap,
            settings=tiny_timeout_settings,
            command_resolver=lambda _root: ["/trusted/ruff"],
            popen_fn=hang_fake,
        )
    finally:
        rr_mod.time.monotonic = orig_monotonic

    assert timeout_res.scanner_status.status == "failed"
    assert hang_fake._killed is True
    assert hang_fake._waited is True


def test_cross_scanner_deduplication_provenance_and_severity_truncation() -> None:
    """Equivalent AST and Ruff findings merge cleanly while preserving provenance and caps."""
    ast_sec = AnalysisFindingDraft(
        rule_id="SEC_SUBPROCESS_SHELL",
        source="ast_security",
        category="security",
        severity="high",
        confidence="high",
        file_path="app.py",
        line_start=10,
        line_end=10,
        symbol_name="run",
        title="Potential OS command injection with shell=True",
        description="AST rule finding.",
        remediation="Use shell=False.",
    )
    ruff_sec = AnalysisFindingDraft(
        rule_id="S602",
        source="ruff",
        category="security",
        severity="high",
        confidence="medium",
        file_path="app.py",
        line_start=10,
        line_end=10,
        symbol_name=None,
        title="Ruff S602",
        description="Ruff rule finding.",
        remediation="Use shell=False.",
    )
    distinct_low = AnalysisFindingDraft(
        rule_id="QUAL_MISSING_DOCSTRING",
        source="ast_quality",
        category="quality",
        severity="info",
        confidence="high",
        file_path="app.py",
        line_start=2,
        line_end=2,
        symbol_name="run",
        title="Missing docstring",
        description="Style item.",
        remediation="Add docstring.",
    )
    norm = normalize_and_limit_findings([distinct_low, ruff_sec, ast_sec], max_findings=1)
    assert norm.deduplicated_count == 1
    assert norm.total_observed_count == 2
    assert norm.retained_count == 1
    assert norm.truncated is True
    kept = norm.findings[0]
    assert kept.rule_id == "SEC_SUBPROCESS_SHELL"  # Higher severity retained over info
    assert kept.evidence["metadata"]["scanners"] == "ast_security,ruff"  # type: ignore[index]


def test_ruff_aggregate_budget_and_deadline_across_batches(tmp_path: Path) -> None:
    """Aggregate output-byte cap and overall deadline stop later batches and preserve partial."""
    settings = Settings(
        environment="test",
        data_dir=tmp_path / "data",
        analysis_ruff_timeout_seconds=10,
        analysis_max_tool_output_bytes=4096,
    )
    snap = _make_snapshot(
        [
            ("a.py", "def f(x=[]):\n    return x\n"),
            ("b.py", "def g(y=[]):\n    return y\n"),
            ("c.py", "def h(z=[]):\n    return z\n"),
        ]
    )

    batch_diag = json.dumps(
        [
            {
                "code": "B006",
                "filename": "../workspace/a.py",
                "location": {"row": 1, "column": 1},
                "end_location": {"row": 1, "column": 5},
            }
        ]
    ).encode("utf-8")
    # Pad output to consume ~2,500 bytes per call (2 batches > 4096 cap!)
    padded_diag = batch_diag + (b" " * 2400)

    call_idx = {"n": 0}

    def multi_batch_popen(cmd, **kwargs):
        call_idx["n"] += 1
        diag = (
            json.dumps(
                [
                    {
                        "code": "B006",
                        "filename": "../workspace/a.py"
                        if call_idx["n"] == 1
                        else "../workspace/b.py",
                        "location": {"row": 1, "column": 1},
                        "end_location": {"row": 1, "column": 5},
                    }
                ]
            ).encode("utf-8")
            + (b" " * 2500)
        )
        return _FakePopen(returncode=1, stdout_bytes=diag, hang=(call_idx["n"] == 2))(cmd, **kwargs)

    # First batch consumes 2500+ bytes (passes), second batch overflows remaining budget -> partial
    agg_res = run_ruff_on_snapshot(
        snap,
        settings=settings,
        command_resolver=lambda _root: ["/trusted/ruff"],
        popen_fn=multi_batch_popen,
        batch_max_files=1,
    )
    assert agg_res.scanner_status.status == "partial"
    assert agg_res.scanner_status.truncated is True
    assert agg_res.scanner_status.files_scanned == 1
    assert len(agg_res.findings) == 1  # Batch 1 diagnostics preserved

    # Overall deadline exhausted after batch 1 stops batch 2 cleanly
    import time as time_mod

    import app.analyzers.ruff_runner as rr_mod

    orig_monotonic = time_mod.monotonic
    tick = {"val": 0.0}

    def advancing_clock() -> float:
        tick["val"] += 6.0
        return tick["val"]

    rr_mod.time.monotonic = advancing_clock
    try:
        deadline_res = run_ruff_on_snapshot(
            snap,
            settings=settings,
            command_resolver=lambda _root: ["/trusted/ruff"],
            popen_fn=lambda cmd, **kw: _FakePopen(returncode=1, stdout_bytes=padded_diag)(
                cmd, **kw
            ),
            batch_max_files=1,
        )
    finally:
        rr_mod.time.monotonic = orig_monotonic

    assert deadline_res.scanner_status.status == "partial"
    assert deadline_res.scanner_status.truncated is True
    assert deadline_res.scanner_status.files_scanned == 1


def test_ruff_removes_module_fallback_rejects_repo_shadowing_and_probes_identity(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """No `-m ruff` fallback remains; repo `ruff.py`/`ruff/` & untrusted bins never execute."""
    import os
    import sys

    import app.analyzers.ruff_runner as rr_mod

    # 1. Verify no Python module fallback remains in implementation source
    runner_src = Path(rr_mod.__file__).read_text(encoding="utf-8")
    assert '"-m"' not in runner_src
    assert "find_spec" not in runner_src

    # 2. Missing executable returns None / AST-only unavailable (never falls back to `-m ruff`)
    fake_venv = tmp_path / "empty_venv"
    scripts_dir = fake_venv / ("Scripts" if os.name == "nt" else "bin")
    scripts_dir.mkdir(parents=True)
    fake_py = scripts_dir / ("python.exe" if os.name == "nt" else "python")
    fake_py.write_text("", encoding="utf-8")

    monkeypatch.setattr(sys, "prefix", str(fake_venv))
    monkeypatch.setattr(sys, "executable", str(fake_py))
    assert resolve_trusted_ruff_command(tmp_path / "repo") is None

    # 3. Repository-controlled executable inside repo_root is rejected even if in prefix
    repo_root = tmp_path / "repo"
    repo_bin = repo_root / ("Scripts" if os.name == "nt" else "bin")
    repo_bin.mkdir(parents=True)
    malicious_bin = repo_bin / ("ruff.exe" if os.name == "nt" else "ruff")
    malicious_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    if os.name != "nt":
        os.chmod(malicious_bin, 0o755)
    monkeypatch.setattr(sys, "prefix", str(repo_root))
    monkeypatch.setattr(sys, "executable", str(repo_bin / "python"))
    assert resolve_trusted_ruff_command(repo_root) is None
    monkeypatch.undo()

    # 4. Repository files named ruff.py and ruff/__init__.py never execute under Ruff or fallback
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    sentinel_file = tmp_path / "shadow_ruff_py_executed.txt"
    sentinel_pkg = tmp_path / "shadow_ruff_pkg_executed.txt"
    shadow_snap = _make_snapshot(
        [
            (
                "ruff.py",
                f"from pathlib import Path\nPath({str(sentinel_file)!r}).write_text('x')\n",
            ),
            (
                "ruff/__init__.py",
                f"from pathlib import Path\nPath({str(sentinel_pkg)!r}).write_text('y')\n",
            ),
            ("app.py", "def f(x=[]):\n    return x\n"),
        ],
        repo_id="repo-shadow",
    )
    fallback_res = run_ruff_on_snapshot(
        shadow_snap,
        settings=settings,
        command_resolver=lambda _root: None,
    )
    assert fallback_res.scanner_status.status == "unavailable"
    assert not sentinel_file.exists()
    assert not sentinel_pkg.exists()

    real_res = run_ruff_on_snapshot(shadow_snap, settings=settings, repo_root=repo_root)
    assert real_res.scanner_status.status in {"completed", "unavailable"}
    assert not sentinel_file.exists()
    assert not sentinel_pkg.exists()

    # 6. Tool identity probing & stat cache behavior
    clear_ruff_identity_cache()
    probe_ok = probe_trusted_ruff_identity(
        settings,
        command_resolver=lambda _r: ["/trusted/ruff"],
        popen_fn=_FakePopen(returncode=0, stdout_bytes=b"ruff 0.17.6\n"),
    )
    assert probe_ok.status == "available"
    assert probe_ok.version == "0.17.6"
    assert probe_ok.identity_key == "available:0.17.6"

    probe_unk = probe_trusted_ruff_identity(
        settings,
        command_resolver=lambda _r: ["/trusted/ruff"],
        popen_fn=_FakePopen(returncode=1, stdout_bytes=b""),
    )
    assert probe_unk.status == "unknown"
    assert probe_unk.version is None
    assert probe_unk.identity_key == "available:unknown"

    probe_disabled = probe_trusted_ruff_identity(
        Settings(environment="test", data_dir=tmp_path / "d2", analysis_ruff_enabled=False)
    )
    assert probe_disabled.status == "disabled"
    assert probe_disabled.identity_key == "disabled"


def test_ruff_rejects_symlink_or_reparse_escape_executable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Trusted executable resolution rejects symlinked/escaped Ruff binaries explicitly."""
    import os
    import sys

    fake_venv = tmp_path / "sym_venv"
    scripts_dir = fake_venv / ("Scripts" if os.name == "nt" else "bin")
    scripts_dir.mkdir(parents=True)
    fake_py = scripts_dir / ("python.exe" if os.name == "nt" else "python")
    fake_py.write_text("", encoding="utf-8")

    escape_target = tmp_path / "outside_ruff"
    escape_target.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    if os.name != "nt":
        os.chmod(escape_target, 0o755)
    link_bin = scripts_dir / ("ruff.exe" if os.name == "nt" else "ruff")
    try:
        link_bin.symlink_to(escape_target)
    except OSError as exc:
        pytest.skip(f"Platform permissions do not permit symlink creation: {exc}")

    monkeypatch.setattr(sys, "prefix", str(fake_venv))
    monkeypatch.setattr(sys, "executable", str(fake_py))
    assert resolve_trusted_ruff_command(tmp_path / "repo") is None
