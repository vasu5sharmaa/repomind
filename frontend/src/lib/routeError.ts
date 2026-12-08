const CHUNK_ERROR_PATTERNS = [
  'chunkloaderror',
  'loading chunk',
  'loading css chunk',
  'failed to fetch dynamically imported module',
  'importing a module script failed',
  'error loading dynamically imported module',
  'unable to preload css',
];

/**
 * Sentinel error thrown when a dynamic route chunk import fails so the route
 * error boundary can distinguish cached React.lazy import rejections from
 * recoverable component rendering errors.
 */
export class RouteChunkLoadError extends Error {
  constructor(cause?: unknown) {
    super('Failed to load workspace route bundle');
    this.name = 'RouteChunkLoadError';
    if (cause !== undefined) {
      this.cause = cause;
    }
  }
}

export function isRouteChunkError(error: Error | null | undefined): boolean {
  if (!error) {
    return false;
  }
  if (
    error instanceof RouteChunkLoadError ||
    error.name === 'RouteChunkLoadError' ||
    error.name === 'ChunkLoadError'
  ) {
    return true;
  }
  const normalizedMessage = error.message.toLowerCase();
  return CHUNK_ERROR_PATTERNS.some((pattern) => normalizedMessage.includes(pattern));
}
