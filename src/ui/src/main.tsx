import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { RouterProvider } from '@tanstack/react-router';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { ApiError, errorMessage } from '@/api/client';
import { router } from '@/router';
import { useUi } from '@/store/ui';
import './styles.css';

const toastError = (title: string, e: unknown) => useUi.getState().toast({ title, body: errorMessage(e), kind: 'error' });

const queryClient = new QueryClient({
  queryCache: new QueryCache({
    // Background refetch failures are shown once, quietly; screens still render their own error states.
    onError: (e, q) => {
      if (q.state.data !== undefined && !(e instanceof DOMException)) toastError('Could not refresh', e);
    },
  }),
  mutationCache: new MutationCache(),
  defaultOptions: {
    queries: {
      staleTime: 5_000,
      refetchOnWindowFocus: true,
      retry: (n, e) => n < 2 && !(e instanceof ApiError && e.status >= 400 && e.status < 500),
    },
  },
});

createRoot(document.getElementById('root') as HTMLElement).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
);
