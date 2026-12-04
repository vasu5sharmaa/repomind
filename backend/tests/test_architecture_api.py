"""End-to-end API route tests for Milestone 6 architecture and static analysis endpoints."""

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.models.code_analysis import CodeDependency, CodeSymbol, ParsedFile, RepositoryParseRun
from app.models.repository import Repository, RepositoryFile


def _seed_api_repo(
    client: TestClient,
    settings: Settings,
    *,
    repo_id: str,
    parse_id: str,
    files: dict[str, str],
) -> None:
    repo_root = settings.repos_dir / repo_id
    repo_root.mkdir(parents=True, exist_ok=True)
    sf = client.app.state.session_factory  # type: ignore[union-attr]
    with sf() as db:
        db.add(
            Repository(
                id=repo_id,
                url=f"https://github.com/octocat/{repo_id}",
                owner="octocat",
                name=repo_id,
                status="completed",
                local_path=str(repo_root),
                total_files=len(files),
            )
        )
        db.flush()
        for rel, content in sorted(files.items()):
            dest = repo_root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            raw = content.encode("utf-8")
            dest.write_bytes(raw)
            db.add(
                RepositoryFile(
                    repository_id=repo_id,
                    path=rel,
                    name=Path(rel).name,
                    extension=Path(rel).suffix,
                    language="Python",
                    size_bytes=len(raw),
                    line_count=len(content.splitlines()),
                    is_important=True,
                    sha256=hashlib.sha256(raw).hexdigest(),
                )
            )
            db.add(
                ParsedFile(
                    repository_id=repo_id,
                    file_path=rel,
                    language="Python",
                    parse_status="parsed",
                    symbol_count=1,
                    import_count=0,
                )
            )
        db.add(
            RepositoryParseRun(
                id=parse_id,
                repository_id=repo_id,
                status="completed",
                parsed_files_count=len(files),
            )
        )
        db.add(
            CodeSymbol(
                repository_id=repo_id,
                file_path=sorted(files)[0],
                kind="function",
                name="handler",
                qualified_name="handler",
                start_line=1,
                end_line=5,
            )
        )
        db.add(
            CodeDependency(
                repository_id=repo_id,
                source_file=sorted(files)[0],
                target_file=None,
                target_module="subprocess",
                category="stdlib",
                resolution_status="resolved",
                line_number=1,
            )
        )
        db.commit()


def test_m6_api_end_to_end_real_ruff_isolation_staleness_and_filters(tmp_path: Path) -> None:
    """Exercise all 4 M6 routes end-to-end with real isolated Ruff, staleness, and isolation."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    app = create_app(settings=settings)
    pwned = tmp_path / "never_executed.txt"
    sample_src = (
        "import subprocess\n"
        f"# pathlib trigger would never execute: {pwned}\n"
        "DB_PASSWORD = 'SUPER_SECRET_PASSWORD_12345'\n"
        "\n"
        "def handler(items=[]):\n"
        "    subprocess.run('echo hi', shell=True)\n"
        "    return items\n"
    )

    with TestClient(app) as client:
        _seed_api_repo(
            client,
            settings,
            repo_id="repo-a",
            parse_id="parse-a",
            files={"pkg/handler.py": sample_src},
        )
        _seed_api_repo(
            client,
            settings,
            repo_id="repo-b",
            parse_id="parse-b",
            files={"other/mod.py": "def other():\n    '''ok'''\n    return 1\n"},
        )

        # 1. GET summary before M6 run -> 409 repository_not_analyzed (no auto-analysis on GET)
        summary_before = client.get("/api/repositories/repo-a/analysis/summary")
        assert summary_before.status_code == 409
        assert summary_before.json()["error_code"] == "repository_not_analyzed"

        # 2. GET architecture graph BEFORE M6 analysis works cleanly from M3 data
        graph_before = client.get("/api/repositories/repo-a/architecture/graph?view=file")
        assert graph_before.status_code == 200
        gb = graph_before.json()
        assert gb["analysis_run_id"] is None
        assert gb["nodes"][0]["data"]["finding_counts"] is None
        overlay_scanner = next(
            s for s in gb["coverage"]["scanner_statuses"] if s["scanner"] == "m6_findings_overlay"
        )
        assert overlay_scanner["status"] == "unavailable"

        # Invalid symbol query without focus_path returns 422
        bad_sym = client.get("/api/repositories/repo-a/architecture/graph?view=symbol")
        assert bad_sym.status_code == 422

        # 3. Run full M6 analysis (real isolated Ruff + AST + Health Scorer)
        run_resp = client.post("/api/repositories/repo-a/analysis/run", json={"include_ruff": True})
        assert run_resp.status_code == 200
        run_data = run_resp.json()
        assert not pwned.exists()
        assert run_data["status"] == "completed"
        assert run_data["is_stale"] is False
        assert run_data["scores"]["health_score"] is not None
        assert run_data["severity_counts"]["total"] >= 3

        # 4. Graph AFTER M6 analysis overlays active finding counts cleanly
        graph_after = client.get("/api/repositories/repo-a/architecture/graph?view=file")
        assert graph_after.status_code == 200
        ga = graph_after.json()
        assert ga["analysis_run_id"] == run_data["analysis_run_id"]
        assert ga["nodes"][0]["data"]["finding_counts"]["total"] >= 3

        # 5. Summary & filtered findings endpoints
        summary_ok = client.get("/api/repositories/repo-a/analysis/summary")
        assert summary_ok.status_code == 200
        assert summary_ok.json()["is_stale"] is False

        findings_sec = client.get(
            "/api/repositories/repo-a/analysis/findings?category=security&file_path=pkg&limit=10"
        )
        assert findings_sec.status_code == 200
        f_data = findings_sec.json()
        assert f_data["total"] >= 2
        assert all(item["category"] == "security" for item in f_data["items"])
        # Secret literal must never appear in response payload
        assert "SUPER_SECRET_PASSWORD_12345" not in findings_sec.text

        # Escaped wildcard character check (% inside file_path must match zero files safely)
        wildcard_resp = client.get("/api/repositories/repo-a/analysis/findings?file_path=%25")
        assert wildcard_resp.status_code == 200
        assert wildcard_resp.json()["total"] == 0

        # Invalid filters return 422 / 400
        assert (
            client.get("/api/repositories/repo-a/analysis/findings?severity=bogus").status_code
            == 422
        )
        assert (
            client.get("/api/repositories/repo-a/analysis/findings?file_path=../bad").status_code
            == 400
        )

        # Cross-repository isolation: repo-b unanalyzed -> 409; never exposes repo-a findings
        assert (
            client.get("/api/repositories/repo-b/analysis/findings").json()["error_code"]
            == "repository_not_analyzed"
        )

        # 6. Drift repo file -> summary marks is_stale=True AND graph omits stale finding counts
        with app.state.session_factory() as db:
            rf = db.query(RepositoryFile).filter_by(repository_id="repo-a").one()
            rf.sha256 = "f" * 64
            db.commit()

        summary_stale = client.get("/api/repositories/repo-a/analysis/summary")
        assert summary_stale.status_code == 200
        assert summary_stale.json()["is_stale"] is True

        graph_stale = client.get("/api/repositories/repo-a/architecture/graph?view=file")
        assert graph_stale.status_code == 200
        assert graph_stale.json()["analysis_run_id"] is None
        assert graph_stale.json()["nodes"][0]["data"]["finding_counts"] is None


def test_app_boot_with_m6_routes_does_zero_subprocesses_network_or_ml_imports(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """App startup with mounted M6 routes remains 100% free of subprocesses/HTTP/ML."""
    def forbid(*_args, **_kwargs):
        raise AssertionError("Startup must never run subprocesses, HTTP calls, or tool checks.")

    monkeypatch.setattr(subprocess, "run", forbid)
    monkeypatch.setattr(subprocess, "Popen", forbid)
    monkeypatch.setattr(shutil, "which", forbid)
    monkeypatch.setattr(httpx, "get", forbid)
    monkeypatch.setattr(httpx.Client, "request", forbid)

    before_ml = {m for m in ("torch", "faiss", "sentence_transformers") if m in sys.modules}
    app = create_app(settings=Settings(environment="test", data_dir=tmp_path / "data"))
    assert "/api/repositories/{repository_id}/analysis/run" in app.openapi()["paths"]
    after_ml = {m for m in ("torch", "faiss", "sentence_transformers") if m in sys.modules}
    assert after_ml == before_ml
