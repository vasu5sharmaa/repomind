"""Deterministic, zero-LLM extractive answer synthesizer grounded in retrieved EvidenceBlocks."""

import re
from dataclasses import dataclass
from typing import Literal

from app.core.config import Settings
from app.rag.context_builder import (
    BuiltRagContext,
    EvidenceBlock,
    extract_verified_citation_ids,
    resolve_verified_citations,
    sanitize_untrusted_repo_text,
)

_QUERY_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{1,}")
_DEF_PREFIXES: tuple[str, ...] = ("def ", "async def ", "class ", "export ", "function ")


@dataclass(frozen=True, slots=True)
class ExtractiveAnswerResult:
    """Deterministic extractive QA output strictly backed by retrieved EvidenceBlocks."""

    answer: str
    answer_mode: Literal["extractive", "insufficient_evidence"]
    used_llm: Literal[False]
    insufficient_evidence: bool
    citations: tuple[EvidenceBlock, ...]


def _extract_query_terms(question: str) -> set[str]:
    return {tok.lower() for tok in _QUERY_TOKEN_RE.findall(question) if len(tok) >= 2}


def _select_representative_lines(
    block: EvidenceBlock,
    *,
    query_terms: set[str],
    max_lines: int = 3,
) -> list[tuple[int, str]]:
    """Pick the most informative source lines from block.snippet with exact line numbers."""
    raw_lines = block.snippet.splitlines()
    if not raw_lines:
        return []

    scored: list[tuple[int, int, str]] = []
    for offset, line in enumerate(raw_lines):
        stripped = line.strip()
        if not stripped:
            continue
        line_no = block.start_line + offset
        lower = stripped.lower()
        hits = sum(1 for term in query_terms if term in lower)
        is_def = 2 if lower.startswith(_DEF_PREFIXES) else 0
        is_ret = 1 if ("return " in lower or "raise " in lower) else 0
        score = hits * 3 + is_def + is_ret
        scored.append((score, line_no, stripped))

    if not scored:
        return []

    top = sorted(scored, key=lambda item: (-item[0], item[1]))[:max_lines]
    top.sort(key=lambda item: item[1])
    return [(line_no, sanitize_untrusted_repo_text(text[:180])) for _s, line_no, text in top]


def _group_blocks_by_file(
    blocks: tuple[EvidenceBlock, ...],
) -> list[tuple[str, list[EvidenceBlock]]]:
    """Group evidence blocks by file path ordered by top file relevance score."""
    grouped: dict[str, list[EvidenceBlock]] = {}
    best_score: dict[str, float] = {}
    for block in blocks:
        grouped.setdefault(block.file_path, []).append(block)
        prev = best_score.get(block.file_path, float("-inf"))
        if block.score > prev:
            best_score[block.file_path] = block.score

    ordered_files = sorted(
        grouped.keys(),
        key=lambda path: (-best_score[path], path),
    )
    result: list[tuple[str, list[EvidenceBlock]]] = []
    for path in ordered_files:
        file_blocks = sorted(grouped[path], key=lambda b: (b.start_line, b.vector_id))
        result.append((path, file_blocks))
    return result


def generate_extractive_answer(
    *,
    question: str,
    context: BuiltRagContext,
    settings: Settings,
    fallback_reason: str | None = None,
) -> ExtractiveAnswerResult:
    """Synthesize a deterministic, non-LLM answer strictly from retrieved EvidenceBlocks."""
    if context.insufficient_evidence or not context.evidence_blocks:
        if context.filtered_low_score_count > 0:
            detail = (
                f"Insufficient evidence in retrieved repository code: "
                f"{context.filtered_low_score_count} candidate chunk(s) fell below the configured "
                f"relevance threshold (rag_min_score={settings.rag_min_score:.2f}, "
                f"max_score={context.max_relevance_score:.4f})."
            )
        else:
            detail = (
                "Insufficient evidence in retrieved repository code: "
                "no indexed code chunks matched the query and filters."
            )
        message = (
            f"{detail} No implementation behavior can be established without stronger "
            "matching repository evidence; refine your question or inspect repository files."
        )
        return ExtractiveAnswerResult(
            answer=message[: settings.rag_max_answer_chars],
            answer_mode="insufficient_evidence",
            used_llm=False,
            insufficient_evidence=True,
            citations=(),
        )

    query_terms = _extract_query_terms(question)
    file_groups = _group_blocks_by_file(context.evidence_blocks)

    header = "Extractive Answer (deterministic non-LLM summary grounded in retrieved code):"
    if fallback_reason:
        header = (
            f"Extractive Answer (deterministic non-LLM fallback; reason={fallback_reason}):"
        )

    lines: list[str] = [header, "", "### Observed Code Evidence"]
    included_ids: list[str] = []

    for file_path, blocks in file_groups:
        safe_file = sanitize_untrusted_repo_text(file_path)
        lines.append(f"- File `{safe_file}`:")
        for block in blocks:
            included_ids.append(block.evidence_id)
            symbol_label = (
                sanitize_untrusted_repo_text(block.symbol_name)
                if block.symbol_name
                else (block.symbol_type or "code_window")
            )
            kind_label = sanitize_untrusted_repo_text(block.symbol_type or "code")
            lines.append(
                f"  - [{block.evidence_id}] `{safe_file}:{block.start_line}-{block.end_line}` "
                f"(`{symbol_label}`, {kind_label}, score={block.score:.4f}):"
            )
            rep_lines = _select_representative_lines(block, query_terms=query_terms, max_lines=3)
            for line_no, excerpt in rep_lines:
                lines.append(f"    - L{line_no}: `{excerpt}`")

    cited_tags = ", ".join(f"[{eid}]" for eid in included_ids)
    file_list = ", ".join(f"`{sanitize_untrusted_repo_text(path)}`" for path, _ in file_groups)

    symbol_descriptions: list[str] = []
    for block in context.evidence_blocks:
        if block.symbol_name:
            safe_sym = sanitize_untrusted_repo_text(block.symbol_name)
            symbol_descriptions.append(f"`{safe_sym}` [{block.evidence_id}]")

    lines.extend(["", "### Grounded Summary (Conclusions)"])
    if symbol_descriptions:
        lines.append(
            "Based strictly on retrieved evidence "
            f"({cited_tags}), relevant code appears in {file_list}, including symbols: "
            + ", ".join(symbol_descriptions)
            + "."
        )
    else:
        lines.append(
            f"Based strictly on retrieved evidence ({cited_tags}), matching source windows "
            f"were found in {file_list}."
        )
    lines.append(
        "Scope note: These findings reflect static retrieved snippets only and do not infer "
        "behavior outside the cited line ranges."
    )

    rendered = "\n".join(lines)
    if len(rendered) > settings.rag_max_answer_chars:
        cutoff = max(0, settings.rag_max_answer_chars - 32)
        trimmed = rendered[:cutoff].rsplit("\n", 1)[0].rstrip()
        rendered = f"{trimmed}\n...[truncated to max answer chars]"
        rendered = rendered[: settings.rag_max_answer_chars]

    # Verify every [E#] reference in final answer belongs strictly to context.citation_map
    verified_ids = extract_verified_citation_ids(
        rendered,
        context.citation_map,
        reject_unknown=True,
    )
    if not verified_ids:
        verified_ids = included_ids
    verified_blocks = tuple(resolve_verified_citations(verified_ids, context.citation_map))

    return ExtractiveAnswerResult(
        answer=rendered,
        answer_mode="extractive",
        used_llm=False,
        insufficient_evidence=False,
        citations=verified_blocks,
    )
