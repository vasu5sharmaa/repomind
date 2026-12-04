"""Lifecycle, staleness, recovery, and rollback tests for ArchitectureAnalysisService."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError

from app.analyzers.ruff_runner import RuffRunResult, RuffToolIdentity
from app.core.config import Settings
from app.core.exceptions import (
    AnalysisConflictError,
    AnalysisExecutionError,
    AnalysisStaleError,
    RepositoryNotFoundError,
    RepositoryNotParsedError,
    RepositorySecurityError,
)
from app.database.session import create_db_engine, create_session_factory, init_db
from app.models.architecture import AnalysisFinding, RepositoryAnalysisRun
from app.models.code_analysis import ParsedFile, RepositoryParseRun
from app.models.repository import Repository, RepositoryFile
from app.schemas.architecture import ScannerExecutionStatusSchema
from app.services.architecture_analysis_service import (
    ANALYZER_VERSION,
    MAX_HISTORICAL_INACTIVE_RUNS,
    ArchitectureAnalysisService,
    recover_interrupted_analysis_runs,
)


def _seed_parsed_repo(
    db,
    repo_root: Path,
    *,
    repo_id: str = "repo-1",
    parse_id: str = "parse-1",
    files: dict[str, str] | None = None,
) -> tuple[Repository, RepositoryParseRun]:
    file_map = files or {"app/main.py": "def run_ok():\n    '''ok'''\n    return 1\n"}
    repo_root.mkdir(parents=True, exist_ok=True)
    repo = Repository(
        id=repo_id,
        url=f"https://github.com/octocat/{repo_id}",
        owner="octocat",
        name=repo_id,
        status="completed",
        local_path=str(repo_root),
        total_files=len(file_map),
    )
    db.add(repo)
    db.flush()

    rf_rows = []
    pf_rows = []
    for rel, content_text in sorted(file_map.items()):
        dest = repo_root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        raw = content_text.encode("utf-8")
        dest.write_bytes(raw)
        rf_rows.append(
            RepositoryFile(
                repository_id=repo_id,
                path=rel,
                name=Path(rel).name,
                extension=Path(rel).suffix,
                language="Python",
                size_bytes=len(raw),
                line_count=len(content_text.splitlines()),
                is_important=(rel.endswith("main.py")),
                sha256=hashlib.sha256(raw).hexdigest(),
            )
        )
        pf_rows.append(
            ParsedFile(
                repository_id=repo_id,
                file_path=rel,
                language="Python",
                parse_status="parsed",
                symbol_count=1,
                import_count=0,
            )
        )
    db.add_all(rf_rows)
    db.add_all(pf_rows)

    parse_run = RepositoryParseRun(
        id=parse_id,
        repository_id=repo_id,
        status="completed",
        parsed_files_count=len(file_map),
    )
    db.add(parse_run)
    db.commit()
    return repo, parse_run


def _fake_clean_ruff(snapshot, *, settings, repo_root=None) -> RuffRunResult:
    if not settings.analysis_ruff_enabled:
        return RuffRunResult(
            findings=(),
            scanner_status=ScannerExecutionStatusSchema(
                scanner="ruff",
                status="disabled",
                files_scanned=0,
                findings_count=0,
            ),
        )
    return RuffRunResult(
        findings=(),
        scanner_status=ScannerExecutionStatusSchema(
            scanner="ruff",
            status="completed",
            version="0.17.6",
            files_scanned=len(snapshot.files),
            findings_count=0,
        ),
    )


def test_preconditions_reuse_force_reanalyze_and_staleness_signals(tmp_path: Path) -> None:
    """Validate M3 prerequisite, reuse, force_reanalyze, config/version/fingerprint drift."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)
    svc = ArchitectureAnalysisService(settings=settings, ruff_runner=_fake_clean_ruff)

    with sf() as db:
        with pytest.raises(RepositoryNotFoundError):
            svc.run_analysis(db, "missing-repo")

        # Repo exists without M3 parse run -> 409 repository_not_parsed (no auto-parse)
        repo_unparsed = Repository(
            id="unparsed",
            url="https://github.com/octocat/unparsed",
            owner="octocat",
            name="unparsed",
            status="completed",
            local_path=str(settings.repos_dir / "unparsed"),
        )
        (settings.repos_dir / "unparsed").mkdir(parents=True, exist_ok=True)
        db.add(repo_unparsed)
        db.commit()
        with pytest.raises(RepositoryNotParsedError):
            svc.run_analysis(db, "unparsed")

        # Seed valid repo and parse run
        repo, parse_run = _seed_parsed_repo(
            db,
            settings.repos_dir / "repo-1",
            files={"app/main.py": "def ok():\n    '''doc'''\n    eval(x)\n"},
        )
        first = svc.run_analysis(db, repo.id)
        assert first.status == "completed"
        assert first.is_active is True
        assert first.is_stale is False
        assert first.scores.health_score is not None

        # Identical settings & state -> reuses existing run cleanly
        reused = svc.run_analysis(db, repo.id, force_reanalyze=False)
        assert reused.analysis_run_id == first.analysis_run_id

        # force_reanalyze creates a new active generation and deactivates prior one
        forced = svc.run_analysis(db, repo.id, force_reanalyze=True)
        assert forced.analysis_run_id != first.analysis_run_id
        old_row = db.get(RepositoryAnalysisRun, first.analysis_run_id)
        assert old_row is not None and old_row.is_active is False

        # Analyzer version mismatch reported as stale on summary
        active_row = db.get(RepositoryAnalysisRun, forced.analysis_run_id)
        assert active_row is not None
        active_row.analyzer_version = "0.0.1-old"
        db.commit()
        stale_summary = svc.get_analysis_summary(db, repo.id)
        assert stale_summary.is_stale is True
        active_row.analyzer_version = ANALYZER_VERSION
        db.commit()

        # Config change triggers stale check cleanly
        changed_cfg_svc = ArchitectureAnalysisService(
            settings=Settings(
                environment="test",
                data_dir=tmp_path / "data",
                analysis_max_findings=250,
            ),
            ruff_runner=_fake_clean_ruff,
        )
        assert changed_cfg_svc.get_analysis_summary(db, repo.id).is_stale is True

        # File modification on disk mismatches ingested SHA-256 -> AnalysisStaleError
        (settings.repos_dir / "repo-1" / "app" / "main.py").write_text("x = 2\n", encoding="utf-8")
        with pytest.raises(AnalysisStaleError):
            svc.run_analysis(db, repo.id, force_reanalyze=True)

        # Previous active run preserved even after forced run hit AnalysisStaleError
        still_active = db.get(RepositoryAnalysisRun, forced.analysis_run_id)
        assert still_active is not None and still_active.is_active is True

    engine.dispose()


def test_concurrency_midrun_state_change_rollback_recovery_and_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enforce 409 lock, mid-run drift abort, SQLite rollback, safe recovery & retention."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)

    with sf() as db:
        _seed_parsed_repo(db, settings.repos_dir / "repo-life", repo_id="repo-life")

        # 1. Active unexpired lease (>300s started_at) must NOT be recovered; 409 lock holds
        locked_run = RepositoryAnalysisRun(
            id="run-inflight",
            repository_id="repo-life",
            parse_run_id="parse-1",
            repo_fingerprint="a" * 64,
            analyzer_version=ANALYZER_VERSION,
            config_fingerprint="b" * 64,
            status="running",
            owner_token="worker-a-token",
            started_at=datetime.now(UTC) - timedelta(seconds=900),
            heartbeat_at=datetime.now(UTC) - timedelta(seconds=5),
            lease_expires_at=datetime.now(UTC) + timedelta(seconds=45),
            is_active=False,
        )
        db.add(locked_run)
        db.commit()

        # Worker B startup must NOT mark a valid leased run failed, even with 900s started_at!
        assert recover_interrupted_analysis_runs(db, settings) == 0
        assert db.get(RepositoryAnalysisRun, "run-inflight").status == "running"  # type: ignore[union-attr]

        svc = ArchitectureAnalysisService(settings=settings, ruff_runner=_fake_clean_ruff)
        with pytest.raises(AnalysisConflictError):
            svc.run_analysis(db, "repo-life")

        # Expired lease -> recovered safely via atomic conditional update
        db.get(RepositoryAnalysisRun, "run-inflight").lease_expires_at = (  # type: ignore[union-attr]
            datetime.now(UTC) - timedelta(seconds=5)
        )
        db.commit()
        assert recover_interrupted_analysis_runs(db, settings) == 1
        assert recover_interrupted_analysis_runs(db, settings) == 0  # Concurrency idempotence
        assert db.get(RepositoryAnalysisRun, "run-inflight").status == "failed"  # type: ignore[union-attr]

        # 2. First good run succeeds cleanly
        run_good = svc.run_analysis(db, "repo-life")
        assert run_good.is_active is True

        # 3. Repository reparse during execution aborts activation and preserves run_good
        def mutate_parse_mid_run(snapshot, *, settings, repo_root=None):
            with sf() as other_db:
                row = other_db.get(RepositoryParseRun, "parse-1")
                assert row is not None
                other_db.delete(row)
                other_db.flush()
                other_db.add(
                    RepositoryParseRun(
                        id="parse-2",
                        repository_id="repo-life",
                        status="completed",
                        parsed_files_count=1,
                    )
                )
                other_db.commit()
            return _fake_clean_ruff(snapshot, settings=settings, repo_root=repo_root)

        mid_svc = ArchitectureAnalysisService(settings=settings, ruff_runner=mutate_parse_mid_run)
        with pytest.raises(AnalysisStaleError):
            mid_svc.run_analysis(db, "repo-life", force_reanalyze=True)

        preserved = db.get(RepositoryAnalysisRun, run_good.analysis_run_id)
        assert preserved is not None and preserved.is_active is True

        # 4. Real SQLite DB commit failure rolls back cleanly without corrupting active run
        orig_commit = db.commit
        commit_calls = {"n": 0}

        def failing_third_commit():
            commit_calls["n"] += 1
            if commit_calls["n"] == 3:
                raise OperationalError("COMMIT", {}, Exception("simulated disk failure"))
            orig_commit()

        monkeypatch.setattr(db, "commit", failing_third_commit)
        with pytest.raises(AnalysisExecutionError):
            svc.run_analysis(db, "repo-life", force_reanalyze=True)
        monkeypatch.undo()

        still_preserved = db.get(RepositoryAnalysisRun, run_good.analysis_run_id)
        assert still_preserved is not None and still_preserved.is_active is True

        # 5. Historical generation cleanup retains bounded inactive runs + active run
        for _ in range(MAX_HISTORICAL_INACTIVE_RUNS + 3):
            svc.run_analysis(db, "repo-life", force_reanalyze=True)

        inactive_rows = db.scalars(
            select(RepositoryAnalysisRun).where(
                RepositoryAnalysisRun.repository_id == "repo-life",
                RepositoryAnalysisRun.is_active.is_(False),
                RepositoryAnalysisRun.status.in_(("completed", "failed")),
            )
        ).all()
        assert len(inactive_rows) <= MAX_HISTORICAL_INACTIVE_RUNS
        active_rows = db.scalars(
            select(RepositoryAnalysisRun).where(
                RepositoryAnalysisRun.repository_id == "repo-life",
                RepositoryAnalysisRun.is_active.is_(True),
            )
        ).all()
        assert len(active_rows) == 1

        # 6. AST-only fallback (include_ruff=False) marks partial coverage & nullable score
        ast_only = svc.run_analysis(db, "repo-life", force_reanalyze=True, include_ruff=False)
        assert ast_only.coverage.is_complete_coverage is False
        assert ast_only.coverage.partially_analyzed_files == 1
        assert ast_only.scores.health_score is None

        # Cross-repository parse run rejection guard directly verified
        assert json.loads(db.get(RepositoryAnalysisRun, ast_only.analysis_run_id).coverage_json)
        with pytest.raises(RepositorySecurityError):
            # Force corrupted parse_run repository mismatch check
            bad_pr = RepositoryParseRun(
                id="bad-pr",
                repository_id="wrong-repo",
                status="completed",
            )
            svc._get_completed_parse_run = lambda *_a, **_kw: bad_pr  # type: ignore[method-assign]
            svc.run_analysis(db, "repo-life", force_reanalyze=True)

    # Suppress unused Finding import warning
    assert AnalysisFinding.__tablename__ == "analysis_findings"
    engine.dispose()


def test_lease_heartbeat_renewal_fencing_and_failure_isolation(tmp_path: Path) -> None:
    """Verify independent heartbeat renewal, Worker B non-interference, and fenced fencing."""
    import threading
    import time

    settings = Settings(
        environment="test",
        data_dir=tmp_path / "data",
        analysis_lease_seconds=12,
        analysis_heartbeat_interval_seconds=2,
    )
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)

    with sf() as db:
        _seed_parsed_repo(db, settings.repos_dir / "repo-hb", repo_id="repo-hb")

        # Baseline active run to ensure ownership/heartbeat failures preserve prior active run
        base_svc = ArchitectureAnalysisService(settings=settings, ruff_runner=_fake_clean_ruff)
        baseline = base_svc.run_analysis(db, "repo-hb")
        assert baseline.is_active is True

        # 1. Worker A pauses >1 heartbeat interval (backdated started_at > 300s via now_fn)
        # Heartbeat renews via independent session; Worker B recovery does NOT interrupt it!
        clock_state = {"offset_start": True}
        base_t = datetime.now(UTC)

        def deterministic_clock() -> datetime:
            # First call simulates an older started_at if needed, lease advances steadily
            return datetime.now(UTC)

        observed = {"initial_hb": None, "renewed_hb": None, "worker_b_recovered": -1}

        def slow_ruff_checking_hb(snapshot, *, settings, repo_root=None, **_kw):
            with sf() as other_db:
                row = other_db.scalar(
                    select(RepositoryAnalysisRun).where(
                        RepositoryAnalysisRun.repository_id == "repo-hb",
                        RepositoryAnalysisRun.status == "running",
                    )
                )
                assert row is not None
                row.started_at = base_t - timedelta(seconds=600)
                other_db.commit()
                observed["initial_hb"] = row.heartbeat_at

            time.sleep(2.3)

            with sf() as worker_b_db:
                observed["worker_b_recovered"] = recover_interrupted_analysis_runs(
                    worker_b_db,
                    settings,
                )
                row_after = worker_b_db.scalar(
                    select(RepositoryAnalysisRun).where(
                        RepositoryAnalysisRun.repository_id == "repo-hb",
                        RepositoryAnalysisRun.status == "running",
                    )
                )
                assert row_after is not None
                observed["renewed_hb"] = row_after.heartbeat_at
            return _fake_clean_ruff(snapshot, settings=settings, repo_root=repo_root)

        assert clock_state["offset_start"]
        hb_svc = ArchitectureAnalysisService(
            settings=settings,
            ruff_runner=slow_ruff_checking_hb,
            now_fn=deterministic_clock,
        )
        hb_ok = hb_svc.run_analysis(db, "repo-hb", force_reanalyze=True)
        assert hb_ok.is_active is True
        assert observed["worker_b_recovered"] == 0
        assert (
            observed["renewed_hb"] is not None
            and observed["initial_hb"] is not None
            and observed["renewed_hb"] > observed["initial_hb"]
        )

        # 2. Stale owner heartbeat + abort when another worker recovers expired lease mid-run
        def expire_and_recover_during_ruff(
            snapshot, *, settings, repo_root=None, should_abort=None, **_kw
        ):
            with sf() as other_db:
                row = other_db.scalar(
                    select(RepositoryAnalysisRun).where(
                        RepositoryAnalysisRun.repository_id == "repo-hb",
                        RepositoryAnalysisRun.status == "running",
                    )
                )
                assert row is not None
                row.status = "failed"
                row.lease_expires_at = None
                row.error_code = "analysis_lease_expired"
                row.error_message = "Recovered by peer worker."
                other_db.commit()
            # Wait briefly for heartbeat loop to detect ownership loss & trigger abort_event
            deadline = time.monotonic() + 4.0
            while should_abort is not None and not should_abort() and time.monotonic() < deadline:
                time.sleep(0.05)
            return _fake_clean_ruff(snapshot, settings=settings, repo_root=repo_root)

        lost_svc = ArchitectureAnalysisService(
            settings=settings,
            ruff_runner=expire_and_recover_during_ruff,
        )
        with pytest.raises(AnalysisConflictError):
            lost_svc.run_analysis(db, "repo-hb", force_reanalyze=True)

        # Peer recovery error state MUST NOT be overwritten by lost worker's error handler
        recovered_row = db.scalars(
            select(RepositoryAnalysisRun)
            .where(
                RepositoryAnalysisRun.repository_id == "repo-hb",
                RepositoryAnalysisRun.status == "failed",
            )
            .order_by(RepositoryAnalysisRun.created_at.desc())
        ).first()
        assert recovered_row is not None
        assert recovered_row.error_code == "analysis_lease_expired"
        assert db.get(RepositoryAnalysisRun, hb_ok.analysis_run_id).is_active is True  # type: ignore[union-attr]

        # 3. Stale owner Stage 11 activation fencing even before heartbeat notices
        long_hb_settings = Settings(
            environment="test",
            data_dir=tmp_path / "data",
            analysis_lease_seconds=60,
            analysis_heartbeat_interval_seconds=50,
        )

        def steal_owner_before_activation(
            *,
            repository,
            snapshot,
            settings,
            expected_repo_root=None,
        ):
            with sf() as other_db:
                row = other_db.scalar(
                    select(RepositoryAnalysisRun).where(
                        RepositoryAnalysisRun.repository_id == "repo-hb",
                        RepositoryAnalysisRun.status == "running",
                    )
                )
                assert row is not None
                row.owner_token = "stolen-by-other-worker"
                other_db.commit()
            return expected_repo_root

        fence_svc = ArchitectureAnalysisService(
            settings=long_hb_settings,
            ruff_runner=_fake_clean_ruff,
            snapshot_verifier=steal_owner_before_activation,
        )
        with pytest.raises(AnalysisConflictError):
            fence_svc.run_analysis(db, "repo-hb", force_reanalyze=True)
        assert db.get(RepositoryAnalysisRun, hb_ok.analysis_run_id).is_active is True  # type: ignore[union-attr]
        stolen_row = db.scalar(
            select(RepositoryAnalysisRun).where(
                RepositoryAnalysisRun.repository_id == "repo-hb",
                RepositoryAnalysisRun.owner_token == "stolen-by-other-worker",
            )
        )
        assert stolen_row is not None and stolen_row.status == "running"
        stolen_row.status = "failed"
        stolen_row.lease_expires_at = None
        db.commit()

        # 4. Heartbeat DB failure aborts remaining work conservatively via SQLite trigger
        db.execute(
            text(
                """
                CREATE TRIGGER trg_fail_hb_update_global
                BEFORE UPDATE ON repository_analysis_runs
                WHEN NEW.heartbeat_at IS NOT OLD.heartbeat_at AND OLD.status = 'running'
                BEGIN
                    SELECT RAISE(ABORT, 'simulated_heartbeat_failure');
                END;
                """
            )
        )
        db.commit()
        hb_trigger_hit = threading.Event()
        try:
            def wait_for_hb_abort(
                snapshot, *, settings, repo_root=None, should_abort=None, **_kw
            ):
                deadline = time.monotonic() + 4.0
                while time.monotonic() < deadline:
                    if should_abort is not None and should_abort():
                        hb_trigger_hit.set()
                        break
                    time.sleep(0.05)
                return _fake_clean_ruff(snapshot, settings=settings, repo_root=repo_root)

            hb_fail_svc = ArchitectureAnalysisService(
                settings=settings,
                ruff_runner=wait_for_hb_abort,
            )
            with pytest.raises(AnalysisExecutionError):
                hb_fail_svc.run_analysis(db, "repo-hb", force_reanalyze=True)
            assert hb_trigger_hit.is_set()
        finally:
            db.execute(text("DROP TRIGGER IF EXISTS trg_fail_hb_update_global"))
            db.commit()

    engine.dispose()


def test_real_sqlite_trigger_rollback_and_post_snapshot_source_verification(
    tmp_path: Path,
) -> None:
    """Verify real SQLite engine trigger abort rolls back activation + disk drift blocks commit."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)

    with sf() as db:
        repo_root = settings.repos_dir / "repo-real-rb"
        _seed_parsed_repo(
            db,
            repo_root,
            repo_id="repo-real-rb",
            files={"app/main.py": "def f():\n    '''doc'''\n    eval(x)\n"},
        )
        svc = ArchitectureAnalysisService(settings=settings, ruff_runner=_fake_clean_ruff)
        active_1 = svc.run_analysis(db, "repo-real-rb")
        orig_findings = db.scalars(
            select(AnalysisFinding).where(
                AnalysisFinding.analysis_run_id == active_1.analysis_run_id
            )
        ).all()
        assert len(orig_findings) >= 1

        # 1. Real SQLite trigger raises ABORT inside Stage 11 activation transaction (no mock!)
        db.execute(
            text(
                """
                CREATE TRIGGER trg_abort_finding_insert
                BEFORE INSERT ON analysis_findings
                BEGIN
                    SELECT RAISE(ABORT, 'sensitive_trigger_detail_must_not_leak');
                END;
                """
            )
        )
        db.commit()

        try:
            with pytest.raises(AnalysisExecutionError) as exc_info:
                svc.run_analysis(db, "repo-real-rb", force_reanalyze=True)
            assert "sensitive_trigger_detail" not in str(exc_info.value)

            # Previous active generation and findings are untouched; zero leaked partial findings
            preserved = db.get(RepositoryAnalysisRun, active_1.analysis_run_id)
            assert preserved is not None and preserved.is_active is True
            after_orig = db.scalars(
                select(AnalysisFinding).where(
                    AnalysisFinding.analysis_run_id == active_1.analysis_run_id
                )
            ).all()
            assert [f.id for f in after_orig] == [f.id for f in orig_findings]
            all_findings = db.scalars(
                select(AnalysisFinding).where(AnalysisFinding.repository_id == "repo-real-rb")
            ).all()
            assert len(all_findings) == len(orig_findings)

            failed_runs = db.scalars(
                select(RepositoryAnalysisRun).where(
                    RepositoryAnalysisRun.repository_id == "repo-real-rb",
                    RepositoryAnalysisRun.status == "failed",
                )
            ).all()
            assert len(failed_runs) == 1
            assert failed_runs[0].is_active is False
            assert failed_runs[0].error_code == "analysis_execution_failed"
            assert "sensitive_trigger_detail" not in (failed_runs[0].error_message or "")
        finally:
            db.execute(text("DROP TRIGGER IF EXISTS trg_abort_finding_insert"))
            db.commit()

        # Session stays healthy & usable after rollback
        recovered_ok = svc.run_analysis(db, "repo-real-rb", force_reanalyze=True)
        assert recovered_ok.is_active is True

        # 2. Source file modified on disk AFTER Stage 4 snapshot -> Stage 10 raises stale
        def mutate_disk_after_snapshot(snapshot, *, settings, repo_root=None, **_kw):
            (repo_root / "app" / "main.py").write_text("eval(y)\n", encoding="utf-8")
            return _fake_clean_ruff(snapshot, settings=settings, repo_root=repo_root)

        disk_svc = ArchitectureAnalysisService(
            settings=settings,
            ruff_runner=mutate_disk_after_snapshot,
        )
        with pytest.raises(AnalysisStaleError):
            disk_svc.run_analysis(db, "repo-real-rb", force_reanalyze=True)
        assert db.get(RepositoryAnalysisRun, recovered_ok.analysis_run_id).is_active is True  # type: ignore[union-attr]

        # Restore file & verify local_path change during analysis also raises AnalysisStaleError
        orig_src = "def f():\n    '''doc'''\n    eval(x)\n"
        (repo_root / "app" / "main.py").write_text(orig_src, encoding="utf-8")
        other_root = settings.repos_dir / "repo-moved"
        (other_root / "app").mkdir(parents=True, exist_ok=True)
        (other_root / "app" / "main.py").write_text(orig_src, encoding="utf-8")

        def move_repo_path_mid_run(snapshot, *, settings, repo_root=None, **_kw):
            with sf() as other_db:
                row = other_db.get(Repository, "repo-real-rb")
                assert row is not None
                row.local_path = str(other_root)
                other_db.commit()
            return _fake_clean_ruff(snapshot, settings=settings, repo_root=repo_root)

        move_svc = ArchitectureAnalysisService(
            settings=settings,
            ruff_runner=move_repo_path_mid_run,
        )
        with pytest.raises(AnalysisStaleError):
            move_svc.run_analysis(db, "repo-real-rb", force_reanalyze=True)
        assert db.get(RepositoryAnalysisRun, recovered_ok.analysis_run_id).is_active is True  # type: ignore[union-attr]

    engine.dispose()


def test_ruff_tool_identity_version_availability_and_ast_only_reuse(tmp_path: Path) -> None:
    """Detect Ruff version/availability/unknown staleness while keeping AST-only fresh."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)

    ident_state: list[RuffToolIdentity] = [
        RuffToolIdentity(
            available=True,
            status="available",
            version="0.17.6",
            executable_path="/venv/bin/ruff",
            identity_key="available:0.17.6",
        )
    ]

    def current_probe(_settings, *, repo_root=None) -> RuffToolIdentity:
        return ident_state[0]

    with sf() as db:
        repo_root = settings.repos_dir / "repo-tool"
        _seed_parsed_repo(db, repo_root, repo_id="repo-tool")

        svc = ArchitectureAnalysisService(
            settings=settings,
            ruff_runner=_fake_clean_ruff,
            tool_probe=current_probe,
        )
        run1 = svc.run_analysis(db, "repo-tool", include_ruff=True)
        assert svc.get_analysis_summary(db, "repo-tool").is_stale is False

        # Ruff version upgrade -> stale
        ident_state[0] = RuffToolIdentity(
            available=True,
            status="available",
            version="0.18.0",
            executable_path="/venv/bin/ruff",
            identity_key="available:0.18.0",
        )
        assert svc.get_analysis_summary(db, "repo-tool").is_stale is True

        # Re-analyze with new version -> fresh; removing Ruff -> stale
        run2 = svc.run_analysis(db, "repo-tool", force_reanalyze=True, include_ruff=True)
        assert run2.analysis_run_id != run1.analysis_run_id
        assert svc.get_analysis_summary(db, "repo-tool").is_stale is False

        ident_state[0] = RuffToolIdentity(
            available=False,
            status="unavailable",
            version=None,
            executable_path=None,
            identity_key="unavailable",
        )
        assert svc.get_analysis_summary(db, "repo-tool").is_stale is True

        # Run while Ruff unavailable, then install Ruff -> stale
        svc.run_analysis(db, "repo-tool", force_reanalyze=True, include_ruff=True)
        assert svc.get_analysis_summary(db, "repo-tool").is_stale is False
        ident_state[0] = RuffToolIdentity(
            available=True,
            status="available",
            version="0.18.0",
            executable_path="/venv/bin/ruff",
            identity_key="available:0.18.0",
        )
        assert svc.get_analysis_summary(db, "repo-tool").is_stale is True

        # Unknown tool identity must NEVER silently claim freshness
        ident_state[0] = RuffToolIdentity(
            available=True,
            status="unknown",
            version=None,
            executable_path="/venv/bin/ruff",
            identity_key="available:unknown",
        )
        svc.run_analysis(db, "repo-tool", force_reanalyze=True, include_ruff=True)
        unk_summary = svc.get_analysis_summary(db, "repo-tool")
        assert unk_summary.is_stale is True
        assert unk_summary.tool_versions["ruff_status"] == "unknown"

        # AST-only run (include_ruff=False) stays fresh on GET even as host Ruff changes
        ident_state[0] = RuffToolIdentity(
            available=True,
            status="available",
            version="0.17.6",
            executable_path="/venv/bin/ruff",
            identity_key="available:0.17.6",
        )
        ast_only = svc.run_analysis(db, "repo-tool", force_reanalyze=True, include_ruff=False)
        assert ast_only.is_stale is False
        assert svc.run_analysis(db, "repo-tool", include_ruff=False).analysis_run_id == (
            ast_only.analysis_run_id
        )
        ident_state[0] = RuffToolIdentity(
            available=True,
            status="available",
            version="0.19.0",
            executable_path="/venv/bin/ruff",
            identity_key="available:0.19.0",
        )
        assert svc.get_analysis_summary(db, "repo-tool").is_stale is False
        assert svc.list_analysis_findings(db, "repo-tool").is_stale is False

    engine.dispose()


def test_concurrent_reparse_during_source_verification_aborts_activation(tmp_path: Path) -> None:
    """Reparse committing during Stage 10 disk verification fails inside Stage 11 atomically."""
    from app.analyzers.source_snapshot import verify_snapshot_unchanged

    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_database_url)
    init_db(engine)
    sf = create_session_factory(engine)

    with sf() as db:
        repo_root = settings.repos_dir / "repo-reparse-race"
        _seed_parsed_repo(
            db,
            repo_root,
            repo_id="repo-reparse-race",
            parse_id="parse-1",
            files={"app/main.py": "def bad():\n    '''doc'''\n    eval(x)\n"},
        )
        base_svc = ArchitectureAnalysisService(settings=settings, ruff_runner=_fake_clean_ruff)
        baseline = base_svc.run_analysis(db, "repo-reparse-race")
        baseline_findings = db.scalars(
            select(AnalysisFinding).where(
                AnalysisFinding.analysis_run_id == baseline.analysis_run_id
            )
        ).all()
        assert baseline.is_active is True
        assert len(baseline_findings) >= 1

        def verify_then_concurrent_reparse(
            *,
            repository,
            snapshot,
            settings,
            expected_repo_root=None,
        ):
            verified = verify_snapshot_unchanged(
                repository=repository,
                snapshot=snapshot,
                settings=settings,
                expected_repo_root=expected_repo_root,
            )
            # Simulate concurrent M3 reparse committing AFTER snapshot disk verification
            # and BEFORE Stage 11 atomic write transaction activates this run.
            with sf() as other_db:
                old_pr = other_db.get(RepositoryParseRun, "parse-1")
                assert old_pr is not None
                other_db.delete(old_pr)
                other_db.flush()
                other_db.add(
                    RepositoryParseRun(
                        id="parse-2",
                        repository_id="repo-reparse-race",
                        status="completed",
                        parsed_files_count=1,
                    )
                )
                other_db.commit()
            return verified

        race_svc = ArchitectureAnalysisService(
            settings=settings,
            ruff_runner=_fake_clean_ruff,
            snapshot_verifier=verify_then_concurrent_reparse,
        )
        with pytest.raises(AnalysisStaleError):
            race_svc.run_analysis(db, "repo-reparse-race", force_reanalyze=True)

        # Prior active generation & its findings remain intact; zero partial findings persisted
        db.expire_all()
        preserved = db.get(RepositoryAnalysisRun, baseline.analysis_run_id)
        assert preserved is not None and preserved.is_active is True
        remaining_findings = db.scalars(
            select(AnalysisFinding).where(AnalysisFinding.repository_id == "repo-reparse-race")
        ).all()
        assert [f.id for f in remaining_findings] == [f.id for f in baseline_findings]

        failed = db.scalars(
            select(RepositoryAnalysisRun).where(
                RepositoryAnalysisRun.repository_id == "repo-reparse-race",
                RepositoryAnalysisRun.status == "failed",
            )
        ).all()
        assert len(failed) == 1
        assert failed[0].is_active is False
        assert failed[0].error_code == "analysis_stale"

    engine.dispose()
