const OWNER_PATTERN = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$/;
const REPO_PATTERN = /^[A-Za-z0-9._-]+$/;
const BRANCH_PATTERN = /^[A-Za-z0-9._/-]+$/;

export interface GitHubUrlValidationResult {
  valid: boolean;
  normalizedUrl?: string;
  owner?: string;
  repo?: string;
  error?: string;
}

export interface BranchValidationResult {
  valid: boolean;
  branch: string | null;
  error?: string;
}

export function validateGitHubRepoUrl(rawUrl: string): GitHubUrlValidationResult {
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return { valid: false, error: 'Repository URL is required.' };
  }

  if (trimmed.length > 512) {
    return { valid: false, error: 'Repository URL must not exceed 512 characters.' };
  }

  if (/\s/.test(trimmed)) {
    return { valid: false, error: 'Repository URL must not contain whitespace.' };
  }

  if (trimmed.includes('\\') || trimmed.includes('..')) {
    return { valid: false, error: 'Repository URL contains unsafe path characters.' };
  }

  if (trimmed.startsWith('git@') || trimmed.includes('@')) {
    return {
      valid: false,
      error: 'Use a public HTTPS GitHub URL (for example, https://github.com/owner/repo).',
    };
  }

  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return {
      valid: false,
      error: 'Enter a valid HTTPS GitHub repository URL (https://github.com/owner/repo).',
    };
  }

  if (parsed.protocol !== 'https:') {
    return { valid: false, error: 'Only HTTPS GitHub repository URLs are supported.' };
  }

  if (parsed.hostname.toLowerCase() !== 'github.com') {
    return { valid: false, error: 'Only github.com repository URLs are supported.' };
  }

  if (parsed.port !== '') {
    return { valid: false, error: 'Custom ports are not allowed in repository URLs.' };
  }

  if (parsed.username || parsed.password) {
    return { valid: false, error: 'Credentials are not allowed in repository URLs.' };
  }

  if (parsed.search || parsed.hash) {
    return { valid: false, error: 'Query parameters and URL fragments are not allowed.' };
  }

  const segments = parsed.pathname.split('/').filter(Boolean);
  if (segments.length !== 2) {
    return {
      valid: false,
      error: 'URL must target a repository root: https://github.com/owner/repo.',
    };
  }

  const owner = segments[0];
  let repo = segments[1];
  if (repo.endsWith('.git')) {
    repo = repo.slice(0, -4);
  }

  if (!OWNER_PATTERN.test(owner)) {
    return { valid: false, error: 'GitHub owner name has an invalid format.' };
  }

  if (
    !repo ||
    repo.length > 100 ||
    repo === '.' ||
    repo === '..' ||
    !REPO_PATTERN.test(repo)
  ) {
    return { valid: false, error: 'GitHub repository name has an invalid format.' };
  }

  return {
    valid: true,
    owner,
    repo,
    normalizedUrl: `https://github.com/${owner}/${repo}`,
  };
}

export function validateBranchName(rawBranch?: string | null): BranchValidationResult {
  if (rawBranch === undefined || rawBranch === null) {
    return { valid: true, branch: null };
  }

  const trimmed = rawBranch.trim();
  if (!trimmed) {
    return { valid: true, branch: null };
  }

  if (trimmed.length > 120) {
    return {
      valid: false,
      branch: null,
      error: 'Branch name must not exceed 120 characters.',
    };
  }

  if (
    trimmed.startsWith('-') ||
    trimmed.startsWith('/') ||
    trimmed.endsWith('/') ||
    trimmed.includes('..') ||
    trimmed.includes('//') ||
    trimmed.includes('@{') ||
    trimmed.endsWith('.lock') ||
    !BRANCH_PATTERN.test(trimmed)
  ) {
    return {
      valid: false,
      branch: null,
      error: 'Branch name contains invalid Git reference characters.',
    };
  }

  return { valid: true, branch: trimmed };
}
