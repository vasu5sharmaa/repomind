"""Tests for deterministic Python AST quality & security rules and redaction."""

import hashlib
from pathlib import Path

from app.analyzers.quality_security_analyzer import (
    AST_RULE_CATALOG,
    analyze_snapshot_ast,
    normalize_and_limit_findings,
)
from app.analyzers.source_snapshot import SnapshotFile, SourceSnapshot
from app.core.config import Settings


def _make_snapshot(files: list[tuple[str, str]], repo_id: str = "repo-ast") -> SourceSnapshot:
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
        parse_run_id="parse-ast",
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


def test_ast_quality_rules_trigger_with_documented_thresholds(tmp_path: Path) -> None:
    """All AST quality heuristics fire accurately with non-alarmist severity."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    branches = "\n".join(f"    if x == {i}: return {i}" for i in range(13))
    long_lines = "\n".join("    val += 1" for _ in range(62))
    source = (
        "class PublicNoDoc:\n"
        "    pass\n\n"
        "def complex_and_bad(a, b, c, d, e, f, g, items=[]):\n"
        f"{branches}\n"
        "    if a:\n"
        "        for i in b:\n"
        "            while c:\n"
        "                if d:\n"
        "                    try:\n"
        "                        x = i\n"
        "                    except:\n"
        "                        x = 0\n"
        f"{long_lines}\n"
        "    return 0\n"
    )
    snap = _make_snapshot([("quality_sample.py", source)])
    res = analyze_snapshot_ast(snap, settings=settings)

    rule_ids = {f.rule_id for f in res.findings}
    assert {
        "QUAL_COMPLEXITY",
        "QUAL_FUNC_LENGTH",
        "QUAL_NESTING_DEPTH",
        "QUAL_PARAM_COUNT",
        "QUAL_BROAD_EXCEPT",
        "QUAL_MUTABLE_DEFAULT",
        "QUAL_MISSING_DOCSTRING",
    }.issubset(rule_ids)
    assert all(f.severity != "critical" for f in res.findings)
    assert res.scanner_statuses[0].status == "completed"


def test_ast_security_rules_alias_resolution_and_false_positive_guards(
    tmp_path: Path,
) -> None:
    """AST security resolves aliases, guards user-defined lookalikes, and redacts secrets."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    # Pure static strings; never executed
    risky_code = (
        "import pickle as pk\n"
        "import subprocess as sp\n"
        "import yaml as yml\n"
        "import hashlib\n"
        "import requests as req\n"
        "\n"
        "API_KEY = 'LIVE_SECRET_DO_NOT_ECHO_XYZ'\n"
        "\n"
        "def run_risky(user_input, conn):\n"
        "    '''Docstring present.'''\n"
        "    x = eval(user_input)\n"
        "    obj = pk.loads(user_input)\n"
        "    sp.run(user_input, shell=True)\n"
        "    qry = f'SELECT * FROM users WHERE name = {user_input}'\n"
        "    conn.cursor().execute(qry)\n"
        "    req.get('https://example.com', verify=False)\n"
        "    digest = hashlib.md5(b'token').hexdigest()\n"
        "    cfg = yml.load(user_input)\n"
        "    return (x, obj, digest, cfg)\n"
    )
    safe_code = (
        "import hashlib\n"
        "import subprocess\n"
        "import yaml\n"
        "import requests\n"
        "\n"
        "class SafeWrapper:\n"
        "    '''Docstring present.'''\n"
        "    def eval(self, expr):\n"
        "        return expr\n"
        "    def load(self, data):\n"
        "        return data\n"
        "\n"
        "def eval(arg):\n"
        "    '''Shadowed local function should not be flagged as builtin eval.'''\n"
        "    return arg\n"
        "\n"
        "def run_safe(uid, conn, payload):\n"
        "    '''Parameterized queries, SafeLoader, shell=False, usedforsecurity=False.'''\n"
        "    wrapper = SafeWrapper()\n"
        "    wrapper.eval('x')\n"
        "    wrapper.load(payload)\n"
        "    eval('local_fn')\n"
        "    conn.cursor().execute('SELECT * FROM users WHERE id = ?', (uid,))\n"
        "    conn.cursor().execute('SELECT * FROM users WHERE id = %s', (uid,))\n"
        "    subprocess.run(['echo', 'ok'], shell=False)\n"
        "    yaml.safe_load(payload)\n"
        "    yaml.load(payload, Loader=yaml.SafeLoader)\n"
        "    hashlib.md5(b'cache-key', usedforsecurity=False)\n"
        "    requests.get('https://example.com', verify=True)\n"
    )
    snap = _make_snapshot([("risky.py", risky_code), ("safe.py", safe_code)])
    res = analyze_snapshot_ast(snap, settings=settings)

    risky_findings = [f for f in res.findings if f.file_path == "risky.py"]
    safe_findings = [f for f in res.findings if f.file_path == "safe.py"]

    risky_rules = {f.rule_id for f in risky_findings}
    assert {
        "SEC_EVAL_EXEC",
        "SEC_UNSAFE_PICKLE",
        "SEC_SUBPROCESS_SHELL",
        "SEC_SQL_INJECTION",
        "SEC_HARDCODED_SECRET",
        "SEC_TLS_VERIFY_DISABLED",
        "SEC_WEAK_CRYPTO",
        "SEC_UNSAFE_YAML",
    }.issubset(risky_rules)

    # Zero security findings on safe_code (custom classes, SafeLoader, parameterized SQL, etc.)
    assert [f for f in safe_findings if f.category == "security"] == []

    # Secret value must NEVER appear anywhere in findings
    secret_finding = next(f for f in risky_findings if f.rule_id == "SEC_HARDCODED_SECRET")
    assert "LIVE_SECRET_DO_NOT_ECHO_XYZ" not in secret_finding.title
    assert "LIVE_SECRET_DO_NOT_ECHO_XYZ" not in secret_finding.description
    assert "LIVE_SECRET_DO_NOT_ECHO_XYZ" not in repr(secret_finding.evidence)
    assert secret_finding.evidence.get("redacted") is True

    # Descriptions must use conservative potential-finding language, not confirmed vulnerabilities
    for f in risky_findings:
        if f.category == "security":
            assert "potential" in f.title.lower() or "potential" in f.description.lower()


def test_ast_handles_syntax_recursion_determinism_and_limits(tmp_path: Path) -> None:
    """Syntax/recursion errors isolate cleanly; findings are deterministic and capped."""
    settings = Settings(environment="test", data_dir=tmp_path / "data", analysis_max_findings=10)
    deep_expr = "x = " + ("(" * 2000) + "1" + (")" * 2000)
    valid_src = (
        "def bad():\n"
        "    '''doc'''\n"
        "    eval('1')\n"
    )
    snap = _make_snapshot(
        [
            ("broken.py", "def incomplete(:\n"),
            ("deep.py", deep_expr),
            ("ok.py", valid_src),
        ]
    )
    res_1 = analyze_snapshot_ast(snap, settings=settings)
    res_2 = analyze_snapshot_ast(snap, settings=settings)

    assert res_1.findings == res_2.findings
    assert "broken.py" in res_1.failed_files
    assert "ok.py" in res_1.analyzed_files
    assert any(f.file_path == "ok.py" and f.rule_id == "SEC_EVAL_EXEC" for f in res_1.findings)
    assert res_1.scanner_statuses[0].status == "partial"

    # Global limit prioritization retains highest-severity findings first
    many_src = "\n".join(
        [
            "import subprocess, pickle",
            "def f():",
            "    '''doc'''",
            *[f"    eval(x_{i})" for i in range(15)],
        ]
    )
    many_snap = _make_snapshot([("many.py", many_src)])
    limited = analyze_snapshot_ast(many_snap, settings=settings)
    assert len(limited.findings) == 10
    assert limited.truncated is True
    assert set(AST_RULE_CATALOG)  # Verify catalog exported non-empty
    norm = normalize_and_limit_findings(limited.findings, max_findings=10)
    assert norm.retained_count == 10


def test_ast_lexical_scope_shadowing_reassignment_and_ambiguity(tmp_path: Path) -> None:
    """Local/param shadowing & reassignment suppress false hits; conditional downgrade applies."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    scoped_code = (
        "import pickle\n"
        "import subprocess\n"
        "import yaml\n"
        "from yaml import load\n"
        "\n"
        "class SafeStub:\n"
        "    def load(self, x):\n"
        "        return x\n"
        "    def loads(self, x):\n"
        "        return x\n"
        "    def run(self, x, shell=False):\n"
        "        return x\n"
        "\n"
        "def param_shadowed(pickle, load):\n"
        "    '''Shadowed by function parameters.'''\n"
        "    return (pickle.loads(b'1'), load('x'))\n"
        "\n"
        "def local_shadowed(flag):\n"
        "    '''Local assignment shadows module-level yaml.'''\n"
        "    yaml = SafeStub()\n"
        "    def nested(subprocess):\n"
        "        return subprocess.run('ok', shell=True)\n"
        "    return (yaml.load('a'), nested(SafeStub()))\n"
        "\n"
        "def local_reassigned_after_import():\n"
        "    '''Reassignment of local import should suppress unsafe call.'''\n"
        "    import yaml as y\n"
        "    y = SafeStub()\n"
        "    return y.load('safe')\n"
        "\n"
        "# Unconditional reassignment at module level suppresses following call\n"
        "subprocess = SafeStub()\n"
        "subprocess.run('ok', shell=True)\n"
        "\n"
        "def conditional_rebind(flag):\n"
        "    '''Conditional import or rebind produces ambiguous low-confidence finding.'''\n"
        "    if flag:\n"
        "        import pickle as pk_cond\n"
        "    else:\n"
        "        pk_cond = SafeStub()\n"
        "    return pk_cond.loads(b'x')\n"
    )
    snap = _make_snapshot([("scoped.py", scoped_code)])
    res = analyze_snapshot_ast(snap, settings=settings)

    sec_findings = [f for f in res.findings if f.category == "security"]
    # Only the genuinely ambiguous conditional branch call should remain (at low confidence)
    assert len(sec_findings) == 1
    assert sec_findings[0].rule_id == "SEC_UNSAFE_PICKLE"
    assert sec_findings[0].confidence == "low"
    assert sec_findings[0].evidence["metadata"].get("resolution_ambiguous") is True  # type: ignore[index]


def test_ast_handles_with_and_async_with_nesting(tmp_path: Path) -> None:
    """With / AsyncWith blocks contribute nesting depth without expecting `.orelse`."""
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    code = (
        "def read_with_context(path):\n"
        "    '''Read file using nested with blocks.'''\n"
        "    with open(path, 'r', encoding='utf-8') as handle:\n"
        "        for line in handle:\n"
        "            if line:\n"
        "                with handle:\n"
        "                    return line\n"
        "    return ''\n"
        "\n"
        "async def async_with_context(ctx):\n"
        "    '''Handle async with nesting cleanly.'''\n"
        "    async with ctx:\n"
        "        return 1\n"
    )
    snap = _make_snapshot([("with_blocks.py", code)])
    res = analyze_snapshot_ast(snap, settings=settings)

    assert "with_blocks.py" in res.analyzed_files
    assert res.failed_files == ()
