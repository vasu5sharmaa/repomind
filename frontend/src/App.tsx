import { QueryClientProvider } from '@tanstack/react-query';
import { useState } from 'react';
import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { createAppQueryClient } from './lib/queryClient';
import { ExplorerPage } from './pages/ExplorerPage';
import { NotFoundPage } from './pages/NotFoundPage';
import { OverviewPage } from './pages/OverviewPage';
import { PlaceholderFeaturePage } from './pages/PlaceholderFeaturePage';
import { RepositoryQaPage } from './pages/RepositoryQaPage';
import { SearchPage } from './pages/SearchPage';

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<OverviewPage />} />
      <Route path="/repos/:repositoryId" element={<OverviewPage />} />
      <Route path="/repos/:repositoryId/explorer" element={<ExplorerPage />} />
      <Route path="/repos/:repositoryId/search" element={<SearchPage />} />
      <Route path="/repos/:repositoryId/qa" element={<RepositoryQaPage />} />
      <Route
        path="/repos/:repositoryId/architecture"
        element={<PlaceholderFeaturePage section="architecture" />}
      />
      <Route
        path="/repos/:repositoryId/security"
        element={<PlaceholderFeaturePage section="security" />}
      />
      <Route path="/explorer" element={<ExplorerPage />} />
      <Route path="/search" element={<SearchPage />} />
      <Route path="/qa" element={<RepositoryQaPage />} />
      <Route
        path="/architecture"
        element={<PlaceholderFeaturePage section="architecture" />}
      />
      <Route path="/security" element={<PlaceholderFeaturePage section="security" />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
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
