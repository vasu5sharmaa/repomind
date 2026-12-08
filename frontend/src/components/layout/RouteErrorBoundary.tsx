import { AlertTriangle, Home, RefreshCw, RotateCcw } from 'lucide-react';
import { Component } from 'react';
import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { isRouteChunkError } from '../../lib/routeError';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';

export interface RouteErrorBoundaryProps {
  children: ReactNode;
  resetKey?: string;
  onReload?: () => void;
}

interface RouteErrorBoundaryState {
  error: Error | null;
}

/**
 * Catches lazy-route chunk load or route-render failures without tearing down
 * the outer QueryClientProvider or BrowserRouter.
 *
 * React.lazy caches rejected dynamic-import promises, and stale deployment URLs
 * cannot be resolved by an in-memory retry. For chunk/import failures, only
 * manual page reload (preserving the current URL & query params) and returning
 * to Overview are offered; for ordinary component render errors, Try Again
 * resets boundary state cleanly.
 */
export class RouteErrorBoundary extends Component<
  RouteErrorBoundaryProps,
  RouteErrorBoundaryState
> {
  state: RouteErrorBoundaryState = {
    error: null,
  };

  static getDerivedStateFromError(error: Error): RouteErrorBoundaryState {
    return { error };
  }

  componentDidUpdate(prevProps: RouteErrorBoundaryProps) {
    if (this.state.error && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ error: null });
    }
  }

  private handleRetry = () => {
    this.setState({ error: null });
  };

  private handleReload = () => {
    if (this.props.onReload) {
      this.props.onReload();
      return;
    }
    if (typeof window !== 'undefined') {
      window.location.reload();
    }
  };

  render() {
    if (!this.state.error) {
      return this.props.children;
    }

    const isChunkError = isRouteChunkError(this.state.error);

    return (
      <div className="flex min-h-screen items-center justify-center bg-canvas px-4 py-8 text-ink sm:px-6">
        <Card
          padding="lg"
          role="alert"
          className="w-full max-w-lg space-y-5 border-rose-500/35 bg-surface/95"
        >
          <div className="flex items-start gap-3">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-rose-500/35 bg-rose-500/15 text-rose-300">
              <AlertTriangle className="h-5 w-5" aria-hidden="true" />
            </span>
            <div className="min-w-0 flex-1">
              <h1 className="text-lg font-semibold tracking-tight text-ink">
                {isChunkError
                  ? 'Unable to load workspace bundle'
                  : 'Unable to render workspace view'}
              </h1>
              <p className="mt-1 text-sm text-ink-muted">
                {isChunkError
                  ? 'This route module could not be loaded—often because of an interrupted network connection or an updated deployment bundle. Reload the page to fetch the latest bundle at this address, or return to the Workspace Overview.'
                  : 'An unexpected rendering error occurred while displaying this workspace view. You can try rendering again, reload the page, or return to the Workspace Overview.'}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            {!isChunkError ? (
              <Button
                type="button"
                variant="primary"
                size="sm"
                onClick={this.handleRetry}
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Try Again</span>
              </Button>
            ) : null}
            <Button
              type="button"
              variant={isChunkError ? 'primary' : 'secondary'}
              size="sm"
              onClick={this.handleReload}
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Reload Page</span>
            </Button>
            <Link
              to="/"
              onClick={this.handleRetry}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border-strong bg-elevated px-3 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
            >
              <Home className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
              <span>Return to Overview</span>
            </Link>
          </div>
        </Card>
      </div>
    );
  }
}
