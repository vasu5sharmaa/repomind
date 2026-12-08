import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiClientError } from '../api/client';
import * as repositoriesApi from '../api/repositories';
import { normalizeQaQuestionRequest } from '../hooks/useRepositoryQueries';
import { parseSafeAnswerSegments, validateQaDraft } from '../lib/qaUtils';
import { renderAppAtRoute } from '../test/testUtils';
import type {
  AskQuestionResponse,
  HealthResponse,
  IndexStatusResponse,
  QaSessionDetailResponse,
  RepositoryDetailResponse,
} from '../types/api';

const MOCK_HEALTH: HealthResponse = {
  status: 'ok',
  service: 'RepoMind',
  version: '0.1.0',
  environment: 'development',
  python_version: '3.14.4',
  timestamp: '2026-12-05T12:30:00Z',
};

function makeRepo(id: string, name: string): RepositoryDetailResponse {
  return {
    id,
    url: `https://github.com/octocat/${name}`,
    owner: 'octocat',
    name,
    default_branch: 'main',
    description: `${name} repository`,
    status: 'completed',
    error_message: null,
    total_files: 15,
    total_size_bytes: 20_480,
    total_lines: 710,
    excluded_files_count: 1,
    excluded_reasons: { secret_or_env: 1 },
    languages: {
      Python: { file_count: 10, size_bytes: 16_000, line_count: 550, percentage: 78.1 },
      TypeScript: { file_count: 5, size_bytes: 4_480, line_count: 160, percentage: 21.9 },
    },
    important_files: ['README.md'],
    created_at: '2026-12-05T12:30:00Z',
    updated_at: '2026-12-05T12:30:00Z',
  };
}

function makeReadyIndex(repoId: string, genId = `gen-${repoId}-1`): IndexStatusResponse {
  return {
    repository_id: repoId,
    status: 'completed',
    is_stale: false,
    active_generation_id: genId,
    parse_run_id: `parse-${repoId}-1`,
    embedding_model: 'sentence-transformers/all-MiniLM-L6-v2',
    embedding_dimension: 384,
    chunk_count: 140,
    vector_count: 140,
    indexed_at: '2026-12-05T12:31:00Z',
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

describe('QA utilities, RepositoryQaPage lifecycle, citations, and safety', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('validates effective 1000-char limit, top_k (1..20), request normalization, and safe inline citation parsing', () => {
    expect(
      validateQaDraft({
        question: '   ',
        useLlm: true,
        topKInput: '6',
        filePathPrefix: '',
        language: '',
        symbolType: '',
      }).valid,
    ).toBe(false);

    expect(
      validateQaDraft({
        question: 'q'.repeat(1001),
        useLlm: true,
        topKInput: '6',
        filePathPrefix: '',
        language: '',
        symbolType: '',
      }).valid,
    ).toBe(false);

    expect(
      validateQaDraft({
        question: 'How are errors handled?',
        useLlm: true,
        topKInput: '21',
        filePathPrefix: '',
        language: '',
        symbolType: '',
      }).valid,
    ).toBe(false);

    expect(
      validateQaDraft({
        question: 'How are errors handled?',
        useLlm: true,
        topKInput: '6',
        filePathPrefix: '../etc',
        language: '',
        symbolType: '',
      }).valid,
    ).toBe(false);

    const firstTurn = normalizeQaQuestionRequest({
      question: '  Explain architecture  ',
      use_llm: false,
      top_k: 8,
    });
    expect(firstTurn).toEqual({
      question: 'Explain architecture',
      use_llm: false,
      top_k: 8,
      file_path_prefix: null,
      language: null,
      symbol_type: null,
    });
    expect('session_id' in firstTurn).toBe(false);

    const segments = parseSafeAnswerSegments('Check [E1] and fake [E99] with `Signer.sign`.', [
      {
        evidence_id: 'E1',
        vector_id: 1,
        generation_id: 'gen-1',
        file_path: 'src/signer.py',
        language: 'Python',
        symbol_name: 'Signer.sign',
        symbol_type: 'method',
        start_line: 10,
        end_line: 20,
        score: 0.9,
        snippet: 'def sign(): pass',
      },
    ]);
    expect(segments.filter((s) => s.kind === 'citation')).toHaveLength(1);
    expect(segments.some((s) => s.kind === 'text' && s.text.includes('[E99]'))).toBe(true);
    expect(segments.some((s) => s.kind === 'code' && s.text === 'Signer.sign')).toBe(true);
  });

  it('renders global /qa guidance, navigates to repository QA, and enforces readiness gating without auto-POST', async () => {
    let indexState: IndexStatusResponse['status'] = 'not_indexed';

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (init?.method === 'POST') {
          throw new Error('No automatic POST allowed during readiness gating');
        }
        if (url.endsWith('/health')) return jsonResponse(MOCK_HEALTH);
        if (url.endsWith('/repositories/repo-gate')) {
          return jsonResponse(makeRepo('repo-gate', 'gate'));
        }
        if (url.endsWith('/repositories/repo-gate/index/status')) {
          return jsonResponse(
            makeReadyIndex('repo-gate', 'gen-gate'),
          );
        }
        return jsonResponse({}, 404);
      }),
    );

    const user = userEvent.setup();
    renderAppAtRoute('/qa');

    expect(await screen.findByRole('heading', { name: 'Repository AI Assistant' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /go to repository overview/i })).toHaveAttribute(
      'href',
      '/',
    );

    // Override index status mock cleanly for readiness states test
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (init?.method === 'POST') {
          throw new Error('No automatic POST allowed');
        }
        if (url.endsWith('/health')) return jsonResponse(MOCK_HEALTH);
        if (url.endsWith('/repositories/repo-gate')) {
          return jsonResponse(makeRepo('repo-gate', 'gate'));
        }
        if (url.endsWith('/repositories/repo-gate/index/status')) {
          return jsonResponse({
            ...makeReadyIndex('repo-gate'),
            status: indexState,
            is_stale: indexState === 'stale',
            active_generation_id: indexState === 'not_indexed' ? null : 'gen-gate',
          });
        }
        return jsonResponse({}, 404);
      }),
    );

    await user.type(screen.getByLabelText('Repository ID'), 'repo-gate');
    await user.click(screen.getByRole('button', { name: 'Open AI Assistant' }));

    await waitFor(() => {
      expect(screen.getByText(/repository has not been semantically indexed yet/i)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: /send question/i })).toBeDisabled();

    indexState = 'stale';
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => {
      expect(screen.getByText(/semantic index is stale and requires rebuilding/i)).toBeInTheDocument();
    });
  });

  it(
    'runs multi-turn QA, honors starter/keyboard/IME rules, prevents duplicates, renders all modes & inert malicious payloads, and supports New Chat',
    { timeout: 15_000 },
    async () => {
    const qaRequests: Array<Record<string, unknown>> = [];
    const deferredFirst: { resolve?: (res: Response) => void } = {};
    const setItemSpy = vi.spyOn(Storage.prototype, 'setItem');

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/health')) return jsonResponse(MOCK_HEALTH);
        if (url.endsWith('/repositories/repo-chat')) {
          return jsonResponse(makeRepo('repo-chat', 'chat-repo'));
        }
        if (url.endsWith('/repositories/repo-chat/index/status')) {
          return jsonResponse(makeReadyIndex('repo-chat', 'gen-chat-1'));
        }
        if (url.endsWith('/repositories/repo-chat/qa')) {
          expect(init?.method).toBe('POST');
          const parsedBody = JSON.parse(String(init?.body)) as Record<string, unknown>;
          qaRequests.push(parsedBody);

          if (qaRequests.length === 1) {
            return new Promise<Response>((resolve) => {
              deferredFirst.resolve = resolve;
            });
          }

          if (qaRequests.length === 2) {
            const res2: AskQuestionResponse = {
              repository_id: 'repo-chat',
              session_id: 'sess-chat-100',
              generation_id: 'gen-chat-1',
              turn_index: 3,
              question: String(parsedBody.question),
              answer: 'Extractive summary [E1].',
              answer_mode: 'extractive',
              used_llm: false,
              model_name: null,
              fallback_reason: 'llm_disabled_by_request',
              insufficient_evidence: false,
              max_relevance_score: 0.72,
              citations: [
                {
                  evidence_id: 'E1',
                  vector_id: 4,
                  generation_id: 'gen-chat-1',
                  file_path: 'src/auth.py',
                  language: 'Python',
                  symbol_name: 'check',
                  symbol_type: 'function',
                  start_line: 1,
                  end_line: 3,
                  score: 0.72,
                  snippet: 'def check(): return True',
                },
              ],
              created_at: '2026-12-05T12:35:00Z',
            };
            return jsonResponse(res2);
          }

          const res3: AskQuestionResponse = {
            repository_id: 'repo-chat',
            session_id: 'sess-chat-999',
            generation_id: 'gen-chat-1',
            turn_index: 1,
            question: String(parsedBody.question),
            answer: 'No relevant evidence was retrieved.',
            answer_mode: 'insufficient_evidence',
            used_llm: false,
            model_name: null,
            fallback_reason: null,
            insufficient_evidence: true,
            max_relevance_score: 0.12,
            citations: [],
            created_at: '2026-12-05T12:36:00Z',
          };
          return jsonResponse(res3);
        }
        return jsonResponse({}, 404);
      }),
    );

    const user = userEvent.setup();
    const copySpy = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined);
    renderAppAtRoute('/repos/repo-chat/qa');

    await waitFor(() => {
      expect(screen.getByText('Index Ready')).toBeInTheDocument();
    });
    expect(qaRequests).toHaveLength(0);

    // Clicking a starter populates composer without auto-submitting
    await user.click(screen.getByRole('button', { name: 'How does this codebase handle errors?' }));
    const textarea = screen.getByLabelText(/ask about the indexed codebase/i) as HTMLTextAreaElement;
    expect(textarea.value).toBe('How does this codebase handle errors?');
    expect(qaRequests).toHaveLength(0);

    // Shift+Enter inserts newline rather than submitting
    await user.type(textarea, '{Shift>}{Enter}{/Shift}Please cite files.');
    expect(textarea.value).toContain('\nPlease cite files.');
    expect(qaRequests).toHaveLength(0);

    // IME composition Enter must NOT submit
    fireEvent.keyDown(textarea, {
      key: 'Enter',
      isComposing: true,
      keyCode: 229,
    });
    expect(qaRequests).toHaveLength(0);

    // Plain Enter submits Turn 1, duplicate Enter while in-flight does not duplicate POST
    await user.type(textarea, '{Enter}');
    fireEvent.keyDown(textarea, { key: 'Enter' });

    await waitFor(() => {
      expect(qaRequests).toHaveLength(1);
    });
    expect('session_id' in qaRequests[0]).toBe(false);
    expect(qaRequests[0].use_llm).toBe(true);
    expect(screen.getByRole('status', { name: 'Generating repository answer' })).toBeInTheDocument();

    // Resolve Turn 1 with Local AI (ollama), Space/Unicode citation path, and XSS-looking payload
    const turn1Res: AskQuestionResponse = {
      repository_id: 'repo-chat',
      session_id: 'sess-chat-100',
      generation_id: 'gen-chat-1',
      turn_index: 1,
      question: String(qaRequests[0].question),
      answer:
        'See [E1] and ignore [E42] and `src/fake.py`. <script>window.__pwn=1;</script><img src=x onerror=alert(1)> [bad](javascript:alert(1))',
      answer_mode: 'ollama',
      used_llm: true,
      model_name: 'qwen2.5-coder:1.5b',
      fallback_reason: null,
      insufficient_evidence: false,
      max_relevance_score: 0.89,
      citations: [
        {
          evidence_id: 'E1',
          vector_id: 2,
          generation_id: 'gen-chat-1',
          file_path: 'src/with spaces/café errors.py',
          language: 'Python',
          symbol_name: 'BadSignature',
          symbol_type: 'class',
          start_line: 12,
          end_line: 18,
          score: 0.89,
          snippet: 'class BadSignature(Exception):\n    x = "<script>evil()</script>"',
        },
      ],
      created_at: '2026-12-05T12:34:00Z',
    };
    deferredFirst.resolve?.(jsonResponse(turn1Res));

    await waitFor(() => {
      expect(screen.getByText(/local ai · qwen2\.5-coder:1\.5b/i)).toBeInTheDocument();
    });

    const timeline = screen.getByLabelText('Conversation timeline');
    expect(timeline.querySelector('script')).toBeNull();
    expect(timeline.querySelector('img')).toBeNull();
    expect(screen.queryByRole('link', { name: 'bad' })).toBeNull();
    expect(screen.queryByRole('link', { name: 'src/fake.py' })).toBeNull();

    // Expand snippet & verify Explorer URL with spaces & Unicode + Copy citation + Copy answer
    await user.click(screen.getByRole('button', { name: 'Show snippet for E1' }));
    expect(screen.getByText(/evil\(\)/)).toBeInTheDocument();
    const explorerLink = screen.getByRole('link', { name: /open in explorer/i });
    expect(explorerLink).toHaveAttribute(
      'href',
      '/repos/repo-chat/explorer?file=src%2Fwith+spaces%2Fcaf%C3%A9+errors.py&line=12',
    );

    await user.click(screen.getByRole('button', { name: 'Copy citation E1' }));
    expect(copySpy).toHaveBeenCalledWith(
      '[E1] src/with spaces/café errors.py:L12-L18 (BadSignature)',
    );

    await user.click(screen.getByRole('button', { name: 'Copy answer' }));
    expect(copySpy).toHaveBeenCalledWith(turn1Res.answer);

    // Turn 2: Switch to Extractive Only and send follow-up (must include session_id)
    await user.click(screen.getByRole('button', { name: 'Extractive Only' }));
    await user.type(textarea, 'What else?{Enter}');

    await waitFor(() => {
      expect(qaRequests).toHaveLength(2);
    });
    expect(qaRequests[1].session_id).toBe('sess-chat-100');
    expect(qaRequests[1].use_llm).toBe(false);

    await waitFor(() => {
      expect(screen.getByText('Extractive Evidence')).toBeInTheDocument();
      expect(screen.getByText('Extractive mode selected')).toBeInTheDocument();
    });

    // Click New Chat -> clears local context without deleting backend session; next turn omits session_id & renders insufficient_evidence
    await user.click(screen.getAllByRole('button', { name: 'New Chat' })[0]);
    expect(screen.getByText('New conversation')).toBeInTheDocument();

    await user.type(textarea, 'Unrelated query{Enter}');
    await waitFor(() => {
      expect(qaRequests).toHaveLength(3);
    });
    expect('session_id' in qaRequests[2]).toBe(false);

    await waitFor(() => {
      expect(screen.getByText('Insufficient Evidence')).toBeInTheDocument();
    });

    // No localStorage/sessionStorage persistence of Q&A/code
    expect(setItemSpy).not.toHaveBeenCalled();
  });

  it(
    'handles timeout, 409 session conflict reconciliation, 503 ML runtime errors, and late-response isolation',
    { timeout: 15_000 },
    async () => {
    const deferredSlow: { resolve?: (res: AskQuestionResponse) => void } = {};
    const askSpy = vi.spyOn(repositoriesApi, 'askRepositoryQuestion');
    const detailSpy = vi.spyOn(repositoriesApi, 'getQaSessionDetail');

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/health')) return jsonResponse(MOCK_HEALTH);
        if (url.endsWith('/repositories/repo-iso')) {
          return jsonResponse(makeRepo('repo-iso', 'iso'));
        }
        if (url.endsWith('/repositories/repo-other')) {
          return jsonResponse(makeRepo('repo-other', 'other'));
        }
        if (url.endsWith('/repositories/repo-iso/index/status')) {
          return jsonResponse(makeReadyIndex('repo-iso', 'gen-iso-1'));
        }
        if (url.endsWith('/repositories/repo-other/index/status')) {
          return jsonResponse(makeReadyIndex('repo-other', 'gen-other-1'));
        }
        return jsonResponse({}, 404);
      }),
    );

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-iso/qa');

    await waitFor(() => {
      expect(screen.getByText('Index Ready')).toBeInTheDocument();
    });

    const textarea = screen.getByLabelText(/ask about the indexed codebase/i);

    // 1. Late response isolation: click New Chat before slow Turn 1 resolves -> late reply must be ignored
    askSpy.mockImplementationOnce(
      () =>
        new Promise<AskQuestionResponse>((resolve) => {
          deferredSlow.resolve = resolve;
        }),
    );
    await user.type(textarea, 'Slow abandoned question{Enter}');
    await waitFor(() => {
      expect(askSpy).toHaveBeenCalledTimes(1);
    });
    await user.click(screen.getAllByRole('button', { name: 'New Chat' })[0]);

    deferredSlow.resolve?.({
      repository_id: 'repo-iso',
      session_id: 'sess-stale-old',
      generation_id: 'gen-iso-1',
      turn_index: 1,
      question: 'Slow abandoned question',
      answer: 'STALE_LATE_ANSWER_MUST_NOT_RENDER',
      answer_mode: 'ollama',
      used_llm: true,
      model_name: 'qwen2.5-coder:1.5b',
      fallback_reason: null,
      insufficient_evidence: false,
      max_relevance_score: 0.85,
      citations: [],
      created_at: '2026-12-05T12:40:00Z',
    });
    await waitFor(() => {
      expect(screen.queryByText('STALE_LATE_ANSWER_MUST_NOT_RENDER')).not.toBeInTheDocument();
    });

    // 2. Turn 1 timeout -> explains backend session may still exist (Phase 3 notice)
    askSpy.mockRejectedValueOnce(
      new ApiClientError({
        status: 0,
        errorCode: 'request_timeout',
        detail: 'Request timed out',
        isTimeout: true,
      }),
    );
    await user.type(textarea, 'Timeout first turn{Enter}');
    await waitFor(() => {
      expect(
        screen.getByText(/request timed out — server execution outcome is unknown/i),
      ).toBeInTheDocument();
      expect(
        screen.getByText(/conversation history has been refreshed in case a new session persisted/i),
      ).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: 'Start Fresh Chat' }));

    // 3. Establish a session, then hit 409 qa_session_conflict and reconcile cleanly via getQaSessionDetail
    askSpy.mockResolvedValueOnce({
      repository_id: 'repo-iso',
      session_id: 'sess-reconcile-7',
      generation_id: 'gen-iso-1',
      turn_index: 1,
      question: 'Initial turn',
      answer: 'Initial response',
      answer_mode: 'extractive',
      used_llm: false,
      model_name: null,
      fallback_reason: 'ollama_unavailable',
      insufficient_evidence: false,
      max_relevance_score: 0.8,
      citations: [],
      created_at: '2026-12-05T12:41:00Z',
    });
    await user.type(textarea, 'Initial turn{Enter}');
    await waitFor(() => {
      expect(screen.getByText('Local Ollama unavailable')).toBeInTheDocument();
    });

    askSpy.mockRejectedValueOnce(
      new ApiClientError({
        status: 409,
        errorCode: 'qa_session_conflict',
        detail: 'Another request updated this QA session concurrently.',
      }),
    );
    await user.type(textarea, 'Conflicting follow-up{Enter}');
    await waitFor(() => {
      expect(screen.getByText(/concurrent session update conflict/i)).toBeInTheDocument();
    });

    const reconciledPayload: QaSessionDetailResponse = {
      session_id: 'sess-reconcile-7',
      repository_id: 'repo-iso',
      title: 'Initial turn',
      total_messages: 4,
      limit: 200,
      offset: 0,
      created_at: '2026-12-05T12:41:00Z',
      updated_at: '2026-12-05T12:42:00Z',
      messages: [
        {
          turn_index: 0,
          role: 'user',
          content: 'Initial turn',
          answer_mode: null,
          used_llm: false,
          model_name: null,
          generation_id: null,
          citations: [],
          created_at: '2026-12-05T12:41:00Z',
        },
        {
          turn_index: 1,
          role: 'assistant',
          content: 'Initial response',
          answer_mode: 'extractive',
          used_llm: false,
          model_name: null,
          generation_id: 'gen-iso-1',
          citations: [],
          created_at: '2026-12-05T12:41:00Z',
        },
        {
          turn_index: 2,
          role: 'user',
          content: 'Conflicting follow-up',
          answer_mode: null,
          used_llm: false,
          model_name: null,
          generation_id: null,
          citations: [],
          created_at: '2026-12-05T12:42:00Z',
        },
        {
          turn_index: 3,
          role: 'assistant',
          content: 'Persisted reconciled turn from server.',
          answer_mode: 'extractive',
          used_llm: false,
          model_name: null,
          generation_id: 'gen-iso-1',
          citations: [],
          created_at: '2026-12-05T12:42:00Z',
        },
      ],
    };
    detailSpy.mockResolvedValueOnce(reconciledPayload);

    await user.click(screen.getByRole('button', { name: 'Reconcile Session' }));
    await waitFor(() => {
      expect(screen.getByText('Persisted reconciled turn from server.')).toBeInTheDocument();
    });

    // 4. 503 embedding_model_unavailable renders WSL2 guidance accurately
    askSpy.mockRejectedValueOnce(
      new ApiClientError({
        status: 503,
        errorCode: 'embedding_model_unavailable',
        detail: 'Native ML runtime blocked on Windows.',
      }),
    );
    await user.type(textarea, 'Trigger ML 503{Enter}');
    await waitFor(() => {
      expect(
        screen.getByText(/local cpu ml runtime unavailable on active backend/i),
      ).toBeInTheDocument();
    });

    // 5. Repository switch isolation
    const otherView = renderAppAtRoute('/repos/repo-other/qa');
    await waitFor(() => {
      expect(otherView.container.textContent).toContain('octocat/other');
    });
    expect(otherView.container.textContent).not.toContain('Persisted reconciled turn from server.');
  });

  it(
    'loads paginated session history, restores chronological turns with historical snapshot warnings, deduplicates Load More messages, handles session errors & mobile drawer, and refreshes history after new answers',
    { timeout: 15_000 },
    async () => {
    const sessionListCalls: Array<string> = [];
    const sessionDetailCalls: Array<string> = [];
    const qaPosts: Array<Record<string, unknown>> = [];

    const sessionsPage1 = Array.from({ length: 20 }, (_, idx) => ({
      session_id: `sess-${idx + 1}`,
      repository_id: 'repo-hist',
      title: idx === 0 ? 'Architecture walkthrough' : `Conversation ${idx + 1}`,
      message_count: idx === 0 ? 4 : 2,
      created_at: '2026-12-05T10:00:00Z',
      updated_at: '2026-12-05T11:00:00Z',
    }));

    const detailPage1: QaSessionDetailResponse = {
      session_id: 'sess-1',
      repository_id: 'repo-hist',
      title: 'Architecture walkthrough',
      total_messages: 4,
      limit: 50,
      offset: 0,
      created_at: '2026-12-05T10:00:00Z',
      updated_at: '2026-12-05T11:00:00Z',
      messages: [
        {
          turn_index: 0,
          role: 'user',
          content: 'Explain architecture',
          answer_mode: null,
          used_llm: false,
          model_name: null,
          generation_id: null,
          citations: [],
          created_at: '2026-12-05T10:00:00Z',
        },
        {
          turn_index: 1,
          role: 'assistant',
          content: 'Core flow uses [E1].',
          answer_mode: 'extractive',
          used_llm: false,
          model_name: null,
          generation_id: 'gen-old-001',
          citations: [
            {
              evidence_id: 'E1',
              vector_id: 5,
              generation_id: 'gen-old-001',
              file_path: 'src/core.py',
              language: 'Python',
              symbol_name: 'run_core',
              symbol_type: 'function',
              start_line: 3,
              end_line: 9,
              score: 0.83,
              snippet: 'def run_core(): return True',
            },
          ],
          created_at: '2026-12-05T10:01:00Z',
        },
      ],
    };

    const detailPage2: QaSessionDetailResponse = {
      ...detailPage1,
      offset: 2,
      messages: [
        // Include overlapping turn 1 plus turn 2 & 3 to verify duplicate prevention
        detailPage1.messages[1],
        {
          turn_index: 2,
          role: 'user',
          content: 'Second restored question',
          answer_mode: null,
          used_llm: false,
          model_name: null,
          generation_id: null,
          citations: [],
          created_at: '2026-12-05T10:05:00Z',
        },
        {
          turn_index: 3,
          role: 'assistant',
          content: 'Second restored answer.',
          answer_mode: 'ollama',
          used_llm: true,
          model_name: 'qwen2.5-coder:1.5b',
          generation_id: 'gen-hist-active',
          citations: [],
          created_at: '2026-12-05T10:06:00Z',
        },
      ],
    };

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/health')) return jsonResponse(MOCK_HEALTH);
        if (url.endsWith('/repositories/repo-hist')) {
          return jsonResponse(makeRepo('repo-hist', 'hist-repo'));
        }
        if (url.endsWith('/repositories/repo-hist/index/status')) {
          return jsonResponse(makeReadyIndex('repo-hist', 'gen-hist-active'));
        }
        if (url.includes('/repositories/repo-hist/qa/sessions?')) {
          sessionListCalls.push(url);
          if (url.includes('offset=20')) {
            return jsonResponse({
              repository_id: 'repo-hist',
              total: 21,
              limit: 20,
              offset: 20,
              sessions: [
                {
                  session_id: 'sess-21',
                  repository_id: 'repo-hist',
                  title: 'Older page 2 session',
                  message_count: 2,
                  created_at: '2026-12-05T09:00:00Z',
                  updated_at: '2026-12-05T09:05:00Z',
                },
              ],
            });
          }
          return jsonResponse({
            repository_id: 'repo-hist',
            total: 21,
            limit: 20,
            offset: 0,
            sessions: sessionsPage1,
          });
        }
        if (url.includes('/repositories/repo-hist/qa/sessions/sess-1')) {
          sessionDetailCalls.push(url);
          if (url.includes('offset=2')) {
            return jsonResponse(detailPage2);
          }
          return jsonResponse(detailPage1);
        }
        if (url.includes('/repositories/repo-hist/qa/sessions/sess-missing')) {
          return jsonResponse(
            { detail: 'QA session not found.', error_code: 'qa_session_not_found' },
            404,
          );
        }
        if (url.endsWith('/repositories/repo-hist/qa') && init?.method === 'POST') {
          const parsedBody = JSON.parse(String(init.body)) as Record<string, unknown>;
          qaPosts.push(parsedBody);
          return jsonResponse({
            repository_id: 'repo-hist',
            session_id: String(parsedBody.session_id),
            generation_id: 'gen-hist-active',
            turn_index: 5,
            question: String(parsedBody.question),
            answer: 'Continued restored session reply.',
            answer_mode: 'extractive',
            used_llm: false,
            model_name: null,
            fallback_reason: 'llm_disabled_by_request',
            insufficient_evidence: false,
            max_relevance_score: 0.74,
            citations: [],
            created_at: '2026-12-05T11:02:00Z',
          } satisfies AskQuestionResponse);
        }
        return jsonResponse({}, 404);
      }),
    );

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-hist/qa?session=sess-1');

    // Deep-linked session restores chronologically & shows historical generation warning
    await waitFor(() => {
      expect(screen.getByText('Architecture walkthrough')).toBeInTheDocument();
      expect(screen.getByText(/core flow uses/i)).toBeInTheDocument();
    });
    expect(
      screen.getByText(/repomind does not store historical file snapshots, so open in explorer opens the current scanned source/i),
    ).toBeInTheDocument();
    // Should NOT fabricate fallback reason on restored session message
    expect(screen.queryByText(/ollama_unavailable|llm_disabled_by_request/i)).not.toBeInTheDocument();

    // Paginated Load More Messages merges turn 2 & 3 cleanly without duplicating turn 1
    await user.click(screen.getByRole('button', { name: /load more messages \(2 remaining\)/i }));
    await waitFor(() => {
      expect(screen.getByText('Second restored answer.')).toBeInTheDocument();
    });
    expect(screen.getAllByText(/core flow uses/i)).toHaveLength(1);

    // Continue restored session -> sends session_id='sess-1' & invalidates/refetches session list
    const listCountBeforeAsk = sessionListCalls.length;
    const textarea = screen.getByLabelText(/ask about the indexed codebase/i);
    await user.type(textarea, 'Continue restored chat{Enter}');

    await waitFor(() => {
      expect(qaPosts).toHaveLength(1);
      expect(screen.getByText('Continued restored session reply.')).toBeInTheDocument();
    });
    expect(qaPosts[0].session_id).toBe('sess-1');
    await waitFor(() => {
      expect(sessionListCalls.length).toBeGreaterThan(listCountBeforeAsk);
    });

    // Session list Load More Conversations
    await user.click(screen.getByRole('button', { name: /load more conversations \(1 remaining\)/i }));
    await waitFor(() => {
      expect(screen.getByText('Older page 2 session')).toBeInTheDocument();
    });

    // Mobile History Drawer opens cleanly
    await user.click(screen.getByRole('button', { name: /history \(21\)/i }));
    expect(screen.getByRole('dialog', { name: 'Conversation history drawer' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Close conversation history drawer' }));

    // 404 session deep link error leaves sidebar intact cleanly
    renderAppAtRoute('/repos/repo-hist/qa?session=sess-missing');
    await waitFor(() => {
      expect(screen.getByText(/could not load persisted conversation/i)).toBeInTheDocument();
    });
  });
});
