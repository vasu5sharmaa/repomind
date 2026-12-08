import { QueryClientProvider } from '@tanstack/react-query';
import { useState } from 'react';
import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { createAppQueryClient } from './lib/queryClient';
import { ArchitecturePage } from './pages/ArchitecturePage';
import { ExplorerPage } from './pages/ExplorerPage';
import { NotFoundPage } from './pages/NotFoundPage';
import { OverviewPage } from './pages/OverviewPage';
import { RepositoryQaPage } from './pages/RepositoryQaPage';
import { SearchPage } from './pages/SearchPage';
import { SecurityPage } from './pages/SecurityPage';

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<OverviewPage />} />
      <Route path="/repos/:repositoryId" element={<OverviewPage />} />
      <Route path="/repos/:repositoryId/explorer" element={<ExplorerPage />} />
      <Route path="/repos/:repositoryId/search" element={<SearchPage />} />
      <Route path="/repos/:repositoryId/qa" element={<RepositoryQaPage />} />
      <Route path="/repos/:repositoryId/architecture" element={<ArchitecturePage />} />
      <Route path="/repos/:repositoryId/security" element={<SecurityPage />} />
      <Route path="/explorer" element={<ExplorerPage />} />
      <Route path="/search" element={<SearchPage />} />
      <Route path="/qa" element={<RepositoryQaPage />} />
      <Route path="/architecture" element={<ArchitecturePage />} />
      <Route path="/security" element={<SecurityPage />} />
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
