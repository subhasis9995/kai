/// <reference types="vitest/config" />
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import path from 'node:path';

// The UI belongs in the Kai desktop window. The dev server (`pnpm dev`) and `pnpm preview` would serve it to any browser, so they refuse
// to start unless KAI_ALLOW_BROWSER=1 (UI development, Playwright). Builds and vitest are not affected.
const desktopOnly = {
  name: 'kai-desktop-only',
  apply: 'serve' as const,
  configResolved() {
    if (process.env.KAI_ALLOW_BROWSER !== '1' && !process.env.VITEST) {
      throw new Error('Kai runs in its desktop app. The UI dev/preview server is disabled; set KAI_ALLOW_BROWSER=1 to override (UI development only).');
    }
  },
};

// The app is served by the Python server at /app; in dev, /api is proxied to it.
export default defineConfig({
  base: '/app/',
  plugins: [desktopOnly, react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(import.meta.dirname, 'src') } },
  server: {
    port: Number(process.env.PORT) || 5173,
    proxy: { '/api': { target: process.env.KAI_API ?? 'http://127.0.0.1:8787', changeOrigin: false }, '/tasks': process.env.KAI_API ?? process.env.TOKAI_API ?? 'http://127.0.0.1:8787' },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    target: 'es2022',
    rollupOptions: {
      output: {
        // Vendor code changes far less often than app code: splitting it into its own chunk means a deploy only
        // invalidates the browser cache for the app chunk, not react/react-dom/router/query/radix too.
        manualChunks(id: string) {
          if (!id.includes('node_modules')) return undefined;
          if (id.includes('react-dom') || id.includes(`${path.sep}react${path.sep}`)) return 'vendor-react';
          if (id.includes('@tanstack')) return 'vendor-router';
          if (id.includes('@radix-ui') || id.includes('lucide-react')) return 'vendor-ui';
          return undefined;
        },
      },
    },
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    css: false,
    testTimeout: 20000,   // a cold dynamic import (diagrams, markdown) can be slow while the whole suite runs in parallel
    // One jsdom environment per test file: sharing one between files leaked mocks and made some tests fail now and then.
    isolate: true,
  },
});
