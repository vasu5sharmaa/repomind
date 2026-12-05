import { describe, expect, it } from 'vitest';
import { validateBranchName, validateGitHubRepoUrl } from './githubUrl';

describe('validateGitHubRepoUrl', () => {
  it('normalizes valid HTTPS GitHub repository URLs', () => {
    expect(validateGitHubRepoUrl('https://github.com/pallets/flask')).toEqual({
      valid: true,
      owner: 'pallets',
      repo: 'flask',
      normalizedUrl: 'https://github.com/pallets/flask',
    });

    expect(validateGitHubRepoUrl('  https://GITHUB.COM/tiangolo/fastapi.git/  ')).toEqual({
      valid: true,
      owner: 'tiangolo',
      repo: 'fastapi',
      normalizedUrl: 'https://github.com/tiangolo/fastapi',
    });
  });

  it('rejects non-HTTPS, SSH, credentialed, custom-port, or extra-path URLs', () => {
    const invalidInputs = [
      '',
      '   ',
      'http://github.com/pallets/flask',
      'https://gitlab.com/pallets/flask',
      'git@github.com:pallets/flask.git',
      'https://user:token@github.com/pallets/flask',
      'https://github.com:8443/pallets/flask',
      'https://github.com/pallets/flask?tab=readme',
      'https://github.com/pallets/flask#installation',
      'https://github.com/pallets/flask/tree/main',
      'https://github.com/pallets/../flask',
      `https://github.com/pallets/${'a'.repeat(500)}`,
    ];

    for (const candidate of invalidInputs) {
      const result = validateGitHubRepoUrl(candidate);
      expect(result.valid).toBe(false);
      expect(result.error).toBeTruthy();
    }
  });
});

describe('validateBranchName', () => {
  it('accepts null, blank, and valid git branch names', () => {
    expect(validateBranchName(null)).toEqual({ valid: true, branch: null });
    expect(validateBranchName('  ')).toEqual({ valid: true, branch: null });
    expect(validateBranchName('main')).toEqual({ valid: true, branch: 'main' });
    expect(validateBranchName('release/v2.0_rc1')).toEqual({
      valid: true,
      branch: 'release/v2.0_rc1',
    });
  });

  it('rejects dangerous or malformed git ref names', () => {
    for (const branch of ['-upload-pack', 'feat..main', 'bad//branch', 'refs@{0}', 'heads.lock']) {
      const result = validateBranchName(branch);
      expect(result.valid).toBe(false);
      expect(result.error).toBeTruthy();
    }
  });
});
