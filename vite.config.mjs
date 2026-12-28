import { resolve } from 'node:path';
import { readFileSync } from 'node:fs';
import { defineConfig } from 'vite';

const frontendRoot = resolve('src/penny/static');
const frontendDist = resolve('src/penny/static/dist');

export default defineConfig({
  root: frontendRoot,
  publicDir: false,
  plugins: [{
    name: 'bundle-font-licenses',
    generateBundle() {
      for (const pkg of ['@fontsource-variable/inter', '@fontsource-variable/source-serif-4', '@fontsource/ibm-plex-mono']) {
        this.emitFile({
          type: 'asset',
          fileName: `assets/${pkg.split('/')[1]}-LICENSE.txt`,
          source: readFileSync(resolve('node_modules', pkg, 'LICENSE')),
        });
      }
    },
  }],
  server: {
    host: '127.0.0.1',
    port: 8000,
    strictPort: true,
    proxy: {
      '^/api/': 'http://127.0.0.1:8001',
    },
  },
  build: {
    outDir: frontendDist,
    emptyOutDir: true,
  },
});
