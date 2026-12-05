import { GitBranch, Globe, RefreshCw, Sparkles } from 'lucide-react';
import { useState } from 'react';
import type { FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAnalyzeRepositoryMutation } from '../../hooks/useRepositoryQueries';
import { validateBranchName, validateGitHubRepoUrl } from '../../lib/githubUrl';
import type { RepositoryDetailResponse } from '../../types/api';
import { Button } from '../ui/Button';
import { Card, CardHeader } from '../ui/Card';
import { ErrorPanel } from '../ui/ErrorPanel';
import { Input } from '../ui/Input';

export interface RepositoryUrlFormProps {
  initialUrl?: string;
  compact?: boolean;
  onSuccess?: (repository: RepositoryDetailResponse) => void;
}

export function RepositoryUrlForm({
  initialUrl = '',
  compact = false,
  onSuccess,
}: RepositoryUrlFormProps) {
  const navigate = useNavigate();
  const analyzeMutation = useAnalyzeRepositoryMutation();

  const [urlInput, setUrlInput] = useState(initialUrl);
  const [branchInput, setBranchInput] = useState('');
  const [forceRefresh, setForceRefresh] = useState(false);
  const [showOptions, setShowOptions] = useState(false);
  const [urlError, setUrlError] = useState<string | null>(null);
  const [branchError, setBranchError] = useState<string | null>(null);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    if (analyzeMutation.isPending) {
      return;
    }

    const urlValidation = validateGitHubRepoUrl(urlInput);
    const branchValidation = validateBranchName(branchInput);

    setUrlError(urlValidation.valid ? null : (urlValidation.error ?? 'Invalid repository URL.'));
    setBranchError(
      branchValidation.valid ? null : (branchValidation.error ?? 'Invalid branch name.'),
    );

    if (!urlValidation.valid || !urlValidation.normalizedUrl || !branchValidation.valid) {
      return;
    }

    analyzeMutation.mutate(
      {
        url: urlValidation.normalizedUrl,
        branch: branchValidation.branch,
        force_refresh: forceRefresh,
      },
      {
        onSuccess: (repository) => {
          onSuccess?.(repository);
          navigate(`/repos/${encodeURIComponent(repository.id)}`);
        },
      },
    );
  };

  return (
    <Card padding={compact ? 'sm' : 'lg'}>
      <CardHeader
        title={compact ? 'Analyze another GitHub repository' : 'Analyze a public GitHub repository'}
        description="Submit a public https://github.com/owner/repo URL to clone, scan, and index metadata safely."
        action={
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setShowOptions((prev) => !prev)}
            aria-expanded={showOptions}
          >
            <GitBranch className="mr-1.5 inline h-3.5 w-3.5" aria-hidden="true" />
            {showOptions ? 'Hide options' : 'Branch & options'}
          </Button>
        }
      />

      <form onSubmit={handleSubmit} noValidate className="mt-4 space-y-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start">
          <div className="min-w-0 flex-1">
            <Input
              label="GitHub Repository URL"
              name="repositoryUrl"
              type="url"
              value={urlInput}
              onChange={(event) => {
                setUrlInput(event.target.value);
                if (urlError) {
                  setUrlError(null);
                }
              }}
              placeholder="https://github.com/pallets/flask"
              error={urlError}
              disabled={analyzeMutation.isPending}
              leadingIcon={<Globe className="h-4 w-4" aria-hidden="true" />}
              autoComplete="off"
              spellCheck={false}
            />
          </div>

          <div className="sm:pt-6">
            <Button
              type="submit"
              isLoading={analyzeMutation.isPending}
              disabled={analyzeMutation.isPending}
              className="w-full sm:w-auto"
            >
              <Sparkles className="mr-1.5 inline h-4 w-4" aria-hidden="true" />
              {analyzeMutation.isPending ? 'Analyzing...' : 'Analyze Repository'}
            </Button>
          </div>
        </div>

        {showOptions ? (
          <div className="grid grid-cols-1 gap-4 rounded-lg border border-border-subtle bg-canvas/60 p-4 sm:grid-cols-2">
            <Input
              label="Target Branch (optional)"
              name="branch"
              type="text"
              value={branchInput}
              onChange={(event) => {
                setBranchInput(event.target.value);
                if (branchError) {
                  setBranchError(null);
                }
              }}
              placeholder="Defaults to repository default branch"
              error={branchError}
              disabled={analyzeMutation.isPending}
              leadingIcon={<GitBranch className="h-4 w-4" aria-hidden="true" />}
              autoComplete="off"
              spellCheck={false}
            />

            <div className="flex items-end pb-1">
              <label className="inline-flex cursor-pointer items-center gap-2.5 text-xs text-ink-muted">
                <input
                  type="checkbox"
                  checked={forceRefresh}
                  onChange={(event) => setForceRefresh(event.target.checked)}
                  disabled={analyzeMutation.isPending}
                  className="h-4 w-4 rounded border-border-strong bg-canvas text-violet-500 focus:ring-cyan-400"
                />
                <span className="inline-flex items-center gap-1.5">
                  <RefreshCw className="h-3.5 w-3.5 text-ink-subtle" aria-hidden="true" />
                  Force fresh clone & re-analysis
                </span>
              </label>
            </div>
          </div>
        ) : null}

        {analyzeMutation.isError ? (
          <ErrorPanel
            title="Repository analysis failed"
            error={analyzeMutation.error}
          />
        ) : null}
      </form>
    </Card>
  );
}
