import type {
  AskQuestionRequest,
  QaAnswerMode,
  QaCitationItem,
  QaMessageItem,
} from '../types/api';

// Matches Settings.rag_max_question_chars (1000 default; schema max 4000)
export const EFFECTIVE_MAX_QUESTION_CHARS = 1000;
export const QA_MAX_PATH_PREFIX_LENGTH = 512;
export const QA_MIN_TOP_K = 1;
export const QA_MAX_TOP_K = 20;

export const STARTER_QUESTIONS: ReadonlyArray<string> = [
  'Explain the architecture of this repository.',
  'How does this codebase handle errors?',
  'Where is the main application logic?',
  'Explain the authentication or validation flow.',
];

export interface QaDraftState {
  question: string;
  useLlm: boolean;
  topKInput: string;
  filePathPrefix: string;
  language: string;
  symbolType: string;
}

export interface QaTimelineMessage {
  id: string;
  role: 'user' | 'assistant';
  turnIndex: number | null;
  content: string;
  answerMode: QaAnswerMode | null;
  usedLlm: boolean;
  modelName: string | null;
  fallbackReason: string | null;
  insufficientEvidence: boolean;
  maxRelevanceScore: number | null;
  generationId: string | null;
  citations: QaCitationItem[];
  createdAt: string;
  reconciled?: boolean;
}

export type QaInlineSegment =
  | { kind: 'text'; text: string }
  | { kind: 'code'; text: string }
  | { kind: 'citation'; evidenceId: string; rawText: string };

const INLINE_TOKEN_RE = /(\[E\d+\]|`[^`\n]+`)/g;

export function parseSafeAnswerSegments(
  answerText: string,
  citations: ReadonlyArray<QaCitationItem>,
): QaInlineSegment[] {
  if (!answerText) {
    return [];
  }

  const validIds = new Set(citations.map((item) => item.evidence_id));
  const segments: QaInlineSegment[] = [];
  let lastIndex = 0;

  for (const match of answerText.matchAll(INLINE_TOKEN_RE)) {
    const matchIndex = match.index ?? 0;
    if (matchIndex > lastIndex) {
      segments.push({ kind: 'text', text: answerText.slice(lastIndex, matchIndex) });
    }

    const token = match[0];
    if (token.startsWith('[')) {
      const evidenceId = token.slice(1, -1);
      if (validIds.has(evidenceId)) {
        segments.push({ kind: 'citation', evidenceId, rawText: token });
      } else {
        // Never invent missing citations: render unmatched [E#] as inert plain text
        segments.push({ kind: 'text', text: token });
      }
    } else if (token.startsWith('`') && token.endsWith('`') && token.length >= 2) {
      segments.push({ kind: 'code', text: token.slice(1, -1) });
    } else {
      segments.push({ kind: 'text', text: token });
    }

    lastIndex = matchIndex + token.length;
  }

  if (lastIndex < answerText.length) {
    segments.push({ kind: 'text', text: answerText.slice(lastIndex) });
  }

  return segments;
}

export function validateQaDraft(
  draft: QaDraftState,
): { valid: true; request: AskQuestionRequest } | { valid: false; error: string } {
  const trimmedQuestion = draft.question.trim();
  if (!trimmedQuestion) {
    return { valid: false, error: 'Enter a non-empty question before sending.' };
  }
  if (trimmedQuestion.length > EFFECTIVE_MAX_QUESTION_CHARS) {
    return {
      valid: false,
      error: `Question exceeds the effective ${EFFECTIVE_MAX_QUESTION_CHARS}-character limit (currently ${trimmedQuestion.length}).`,
    };
  }

  const trimmedTopK = draft.topKInput.trim();
  let topK: number | undefined;
  if (trimmedTopK) {
    if (!/^\d+$/.test(trimmedTopK)) {
      return {
        valid: false,
        error: `Top-k must be an integer between ${QA_MIN_TOP_K} and ${QA_MAX_TOP_K}.`,
      };
    }
    const parsedTopK = Number.parseInt(trimmedTopK, 10);
    if (!Number.isSafeInteger(parsedTopK) || parsedTopK < QA_MIN_TOP_K || parsedTopK > QA_MAX_TOP_K) {
      return {
        valid: false,
        error: `Top-k must be between ${QA_MIN_TOP_K} and ${QA_MAX_TOP_K}.`,
      };
    }
    topK = parsedTopK;
  }

  const trimmedPrefix = draft.filePathPrefix.trim();
  if (trimmedPrefix.length > QA_MAX_PATH_PREFIX_LENGTH) {
    return {
      valid: false,
      error: `File path prefix must not exceed ${QA_MAX_PATH_PREFIX_LENGTH} characters.`,
    };
  }
  if (
    trimmedPrefix &&
    (trimmedPrefix.includes('..') ||
      trimmedPrefix.includes('\\') ||
      trimmedPrefix.startsWith('/'))
  ) {
    return {
      valid: false,
      error: 'File path prefix must be a clean repository-relative path (no leading /, \\, or ..).',
    };
  }

  const trimmedLanguage = draft.language.trim();
  if (trimmedLanguage.length > 64) {
    return { valid: false, error: 'Language filter must not exceed 64 characters.' };
  }

  const trimmedSymbolType = draft.symbolType.trim();
  if (trimmedSymbolType.length > 64) {
    return { valid: false, error: 'Symbol type filter must not exceed 64 characters.' };
  }

  return {
    valid: true,
    request: {
      question: trimmedQuestion,
      use_llm: draft.useLlm,
      top_k: topK,
      file_path_prefix: trimmedPrefix ? trimmedPrefix : null,
      language: trimmedLanguage ? trimmedLanguage : null,
      symbol_type: trimmedSymbolType ? trimmedSymbolType : null,
    },
  };
}

export function formatQaCitation(citation: QaCitationItem): string {
  const linePart =
    citation.end_line > citation.start_line
      ? `L${citation.start_line}-L${citation.end_line}`
      : `L${citation.start_line}`;
  return citation.symbol_name
    ? `[${citation.evidence_id}] ${citation.file_path}:${linePart} (${citation.symbol_name})`
    : `[${citation.evidence_id}] ${citation.file_path}:${linePart}`;
}

export function formatFallbackReasonLabel(reason: string): string {
  switch (reason) {
    case 'llm_disabled_by_request':
      return 'Extractive mode selected';
    case 'ollama_disabled':
      return 'Ollama disabled on server';
    case 'ollama_unavailable':
      return 'Local Ollama unavailable';
    case 'ollama_timeout':
      return 'Local Ollama timed out';
    case 'ollama_model_missing':
      return 'Configured Ollama model not pulled';
    case 'ollama_http_error':
      return 'Local Ollama HTTP error';
    case 'ollama_invalid_response':
      return 'Ollama output failed format check';
    case 'ollama_ungrounded_response':
      return 'Ollama draft failed grounding check';
    default:
      return reason;
  }
}

export function mapSessionMessagesToTimeline(
  sessionId: string,
  messages: ReadonlyArray<QaMessageItem>,
): QaTimelineMessage[] {
  return messages.map((msg) => ({
    id: `${sessionId}-turn-${msg.turn_index}`,
    role: msg.role,
    turnIndex: msg.turn_index,
    content: msg.content,
    answerMode: msg.answer_mode,
    usedLlm: msg.used_llm,
    modelName: msg.model_name,
    fallbackReason: null,
    insufficientEvidence: msg.answer_mode === 'insufficient_evidence',
    maxRelevanceScore: null,
    generationId: msg.generation_id,
    citations: msg.citations,
    createdAt: msg.created_at,
    reconciled: true,
  }));
}

export function mergeTimelineMessages(
  existing: ReadonlyArray<QaTimelineMessage>,
  incoming: ReadonlyArray<QaTimelineMessage>,
): QaTimelineMessage[] {
  const byKey = new Map<string, QaTimelineMessage>();
  for (const item of existing) {
    const key = item.turnIndex !== null ? `turn:${item.turnIndex}` : `id:${item.id}`;
    byKey.set(key, item);
  }
  for (const item of incoming) {
    const key = item.turnIndex !== null ? `turn:${item.turnIndex}` : `id:${item.id}`;
    const prev = byKey.get(key);
    if (!prev) {
      byKey.set(key, item);
    } else {
      // Preserve live response fallback/score metadata if both refer to same turn_index
      byKey.set(key, {
        ...item,
        fallbackReason: item.fallbackReason ?? prev.fallbackReason,
        maxRelevanceScore: item.maxRelevanceScore ?? prev.maxRelevanceScore,
      });
    }
  }
  return Array.from(byKey.values()).sort((a, b) => {
    const turnA = a.turnIndex ?? Number.MAX_SAFE_INTEGER;
    const turnB = b.turnIndex ?? Number.MAX_SAFE_INTEGER;
    if (turnA !== turnB) {
      return turnA - turnB;
    }
    return a.createdAt.localeCompare(b.createdAt);
  });
}
