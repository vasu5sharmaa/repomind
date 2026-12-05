import { QueryClientProvider } from '@tanstack/react-query';
import { useState } from 'react';
import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { createAppQueryClient } from './lib/queryClient';
import { NotFoundPage } from './pages/NotFoundPage';
import { OverviewPage } from './pages/OverviewPage';
import { PlaceholderFeaturePage } from './pages/PlaceholderFeaturePage';

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<OverviewPage />} />
      <Route path="/repos/:repositoryId" element={<OverviewPage />} />
      <Route
        path="/repos/:repositoryId/explorer"
        element={<PlaceholderFeaturePage section="explorer" />}
      />
      <Route
        path="/repos/:repositoryId/search"
        element={<PlaceholderFeaturePage section="search" />}
      />
      <Route
        path="/repos/:repositoryId/qa"
        element={<PlaceholderFeaturePage section="qa" />}
      />
      <Route
        path="/repos/:repositoryId/architecture"
        element={<PlaceholderFeaturePage section="architecture" />}
      />
      <Route
        path="/repos/:repositoryId/security"
        element={<PlaceholderFeaturePage section="security" />}
      />
      <Route path="/explorer" element={<PlaceholderFeaturePage section="explorer" />} />
      <Route path="/search" element={<PlaceholderFeaturePage section="search" />} />
      <Route path="/qa" element={<PlaceholderFeaturePage section="qa" />} />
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
