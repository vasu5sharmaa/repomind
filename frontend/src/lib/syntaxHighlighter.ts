import Prism from 'prismjs/components/prism-core';
import 'prismjs/components/prism-clike';
import 'prismjs/components/prism-markup';
import 'prismjs/components/prism-css';
import 'prismjs/components/prism-javascript';
import 'prismjs/components/prism-jsx';
import 'prismjs/components/prism-typescript';
import 'prismjs/components/prism-tsx';
import 'prismjs/components/prism-python';
import 'prismjs/components/prism-json';
import 'prismjs/components/prism-markdown';
import 'prismjs/components/prism-bash';
import 'prismjs/components/prism-yaml';
import 'prismjs/components/prism-toml';
import 'prismjs/components/prism-sql';
import type { Grammar, Token } from 'prismjs';

const MAX_HIGHLIGHT_CHARS = 250_000;
const MAX_HIGHLIGHT_LINES = 4_000;

export interface HighlightedSegment {
  text: string;
  tokenType: string | null;
}

export interface TokenizedSourceResult {
  lines: HighlightedSegment[][];
  highlighted: boolean;
  grammarKey: string | null;
}

const TOKEN_COLOR_CLASSES: Record<string, string> = {
  comment: 'text-slate-500 italic',
  prolog: 'text-slate-500',
  doctype: 'text-slate-500',
  cdata: 'text-slate-500',
  punctuation: 'text-slate-400',
  property: 'text-cyan-300',
  tag: 'text-rose-300',
  boolean: 'text-amber-300',
  number: 'text-amber-300',
  constant: 'text-amber-300',
  symbol: 'text-amber-300',
  selector: 'text-emerald-300',
  'attr-name': 'text-cyan-300',
  string: 'text-emerald-300',
  char: 'text-emerald-300',
  builtin: 'text-cyan-300',
  inserted: 'text-emerald-300',
  operator: 'text-sky-300',
  entity: 'text-amber-300',
  url: 'text-cyan-300',
  variable: 'text-ink',
  'attr-value': 'text-emerald-300',
  keyword: 'text-violet-300 font-medium',
  atrule: 'text-violet-300',
  function: 'text-sky-300',
  'class-name': 'text-amber-200',
  decorator: 'text-violet-300',
  annotation: 'text-violet-300',
  regex: 'text-amber-300',
  important: 'text-rose-300 font-semibold',
  bold: 'font-semibold text-ink',
  italic: 'italic text-ink',
  deleted: 'text-rose-300',
};

export function getTokenClassName(tokenType: string | null): string {
  if (!tokenType) {
    return '';
  }
  return TOKEN_COLOR_CLASSES[tokenType] ?? '';
}

export function splitSourceLines(content: string): string[] {
  if (content === '') {
    return [];
  }

  const normalized = content.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
  const rawLines = normalized.split('\n');
  if (normalized.endsWith('\n')) {
    rawLines.pop();
  }
  return rawLines;
}

export function resolvePrismGrammarKey(
  language: string | null,
  filePath: string,
): string | null {
  const lowerPath = filePath.toLowerCase();
  const extIndex = lowerPath.lastIndexOf('.');
  const ext = extIndex >= 0 ? lowerPath.slice(extIndex) : '';

  switch (ext) {
    case '.py':
    case '.pyi':
    case '.pyw':
      return 'python';
    case '.tsx':
      return 'tsx';
    case '.ts':
    case '.mts':
    case '.cts':
      return 'typescript';
    case '.jsx':
      return 'jsx';
    case '.js':
    case '.mjs':
    case '.cjs':
      return 'javascript';
    case '.json':
      return 'json';
    case '.md':
    case '.mdx':
      return 'markdown';
    case '.sh':
    case '.bash':
    case '.zsh':
      return 'bash';
    case '.yml':
    case '.yaml':
      return 'yaml';
    case '.toml':
      return 'toml';
    case '.css':
      return 'css';
    case '.html':
    case '.htm':
    case '.xml':
    case '.svg':
      return 'markup';
    case '.sql':
      return 'sql';
    default:
      break;
  }

  const lowerLang = (language ?? '').toLowerCase();
  if (lowerLang === 'python') return 'python';
  if (lowerLang === 'typescript') return 'typescript';
  if (lowerLang === 'javascript') return 'javascript';
  if (lowerLang === 'json') return 'json';
  if (lowerLang === 'markdown') return 'markdown';
  if (lowerLang === 'yaml') return 'yaml';
  if (lowerLang === 'toml') return 'toml';
  if (lowerLang === 'css') return 'css';
  if (lowerLang === 'html' || lowerLang === 'xml') return 'markup';
  if (lowerLang === 'shell' || lowerLang === 'bash') return 'bash';
  if (lowerLang === 'sql') return 'sql';

  return null;
}

type PrismTokenNode = string | Token | Array<string | Token>;

function appendTextWithNewlines(
  lines: HighlightedSegment[][],
  text: string,
  tokenType: string | null,
): void {
  const normalized = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
  const parts = normalized.split('\n');
  for (let index = 0; index < parts.length; index += 1) {
    if (index > 0) {
      lines.push([]);
    }
    const piece = parts[index];
    if (piece.length > 0) {
      lines[lines.length - 1].push({ text: piece, tokenType });
    }
  }
}

function collectTokenLines(
  node: PrismTokenNode,
  lines: HighlightedSegment[][],
  inheritedType: string | null,
): void {
  if (typeof node === 'string') {
    appendTextWithNewlines(lines, node, inheritedType);
    return;
  }

  if (Array.isArray(node)) {
    for (const child of node) {
      collectTokenLines(child, lines, inheritedType);
    }
    return;
  }

  const resolvedType = node.type || inheritedType;
  collectTokenLines(node.content as PrismTokenNode, lines, resolvedType);
}

export function tokenizeSourceLines(
  content: string,
  language: string | null,
  filePath: string,
): TokenizedSourceResult {
  const plainLines = splitSourceLines(content);
  if (plainLines.length === 0) {
    return { lines: [], highlighted: false, grammarKey: null };
  }

  const grammarKey = resolvePrismGrammarKey(language, filePath);
  const grammar: Grammar | undefined = grammarKey
    ? Prism.languages[grammarKey]
    : undefined;

  if (
    !grammar ||
    content.length > MAX_HIGHLIGHT_CHARS ||
    plainLines.length > MAX_HIGHLIGHT_LINES
  ) {
    return {
      lines: plainLines.map((line) => (line ? [{ text: line, tokenType: null }] : [])),
      highlighted: false,
      grammarKey,
    };
  }

  const normalized = content.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
  const contentWithoutTrailingNewline = normalized.endsWith('\n')
    ? normalized.slice(0, -1)
    : normalized;

  const tokenStream = Prism.tokenize(contentWithoutTrailingNewline, grammar);
  const tokenizedLines: HighlightedSegment[][] = [[]];
  collectTokenLines(tokenStream, tokenizedLines, null);

  return {
    lines: tokenizedLines,
    highlighted: true,
    grammarKey,
  };
}
