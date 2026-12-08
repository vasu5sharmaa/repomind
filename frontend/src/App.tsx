import { QueryClientProvider } from '@tanstack/react-query';
import { Suspense, lazy, useState } from 'react';
import { BrowserRouter, Route, Routes, useLocation } from 'react-router-dom';
import { RouteErrorBoundary } from './components/layout/RouteErrorBoundary';
import { RouteLoadingFallback } from './components/layout/RouteLoadingFallback';
import { createAppQueryClient } from './lib/queryClient';
import { RouteChunkLoadError } from './lib/routeError';
import { NotFoundPage } from './pages/NotFoundPage';
import { OverviewPage } from './pages/OverviewPage';

const ExplorerPage = lazy(() =>
  import('./pages/ExplorerPage')
    .then((module) => ({
      default: module.ExplorerPage,
    }))
    .catch((cause) => {
      throw new RouteChunkLoadError(cause);
    }),
);

const SearchPage = lazy(() =>
  import('./pages/SearchPage')
    .then((module) => ({
      default: module.SearchPage,
    }))
    .catch((cause) => {
      throw new RouteChunkLoadError(cause);
    }),
);

const RepositoryQaPage = lazy(() =>
  import('./pages/RepositoryQaPage')
    .then((module) => ({
      default: module.RepositoryQaPage,
    }))
    .catch((cause) => {
      throw new RouteChunkLoadError(cause);
    }),
);

const ArchitecturePage = lazy(() =>
  import('./pages/ArchitecturePage')
    .then((module) => ({
      default: module.ArchitecturePage,
    }))
    .catch((cause) => {
      throw new RouteChunkLoadError(cause);
    }),
);

const SecurityPage = lazy(() =>
  import('./pages/SecurityPage')
    .then((module) => ({
      default: module.SecurityPage,
    }))
    .catch((cause) => {
      throw new RouteChunkLoadError(cause);
    }),
);

export function AppRoutes() {
  const location = useLocation();

  return (
    <RouteErrorBoundary resetKey={location.pathname}>
      <Suspense fallback={<RouteLoadingFallback />}>
        <Routes>
          <Route path="/" element={<OverviewPage />} />
          <Route path="/repos/:repositoryId" element={<OverviewPage />} />
          <Route path="/repos/:repositoryId/explorer" element={<ExplorerPage />} />
          <Route path="/repos/:repositoryId/search" element={<SearchPage />} />
          <Route path="/repos/:repositoryId/qa" element={<RepositoryQaPage />} />
          <Route
            path="/repos/:repositoryId/architecture"
            element={<ArchitecturePage />}
          />
          <Route path="/repos/:repositoryId/security" element={<SecurityPage />} />
          <Route path="/explorer" element={<ExplorerPage />} />
          <Route path="/search" element={<SearchPage />} />
          <Route path="/qa" element={<RepositoryQaPage />} />
          <Route path="/architecture" element={<ArchitecturePage />} />
          <Route path="/security" element={<SecurityPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </Suspense>
    </RouteErrorBoundary>
  );
}

export function App() {
  const [queryClient] = useState(createAppQueryClient);

  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </QueryClientProvider>
  );
}

export default App;
