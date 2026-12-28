import { defineConfig } from '@playwright/test';
import { resolve } from 'node:path';

const gallery = process.env.PENNY_GALLERY === '1';
const PORT = process.env.PENNY_UI_TEST_PORT || (gallery ? '9322' : '9321');
const RUN_ID = process.env.PENNY_UI_TEST_RUN_ID || `${Date.now()}`;
const storage = resolve(import.meta.dirname, '.playwright', `penny-${PORT}-${RUN_ID}`);

export default defineConfig({
  testDir: '.',
  testMatch: gallery ? '**/gallery.js' : '**/*.spec.js',
  snapshotPathTemplate: '{testDir}/../../docs/screenshots/{arg}{ext}',
  outputDir: `${storage}/results`,
  timeout: gallery ? 180_000 : 60_000,
  fullyParallel: false,
  retries: 0,
  reporter: 'list',
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    trace: 'on-first-retry',
  },
  webServer: {
    command: `uv run env HOME="$PENNY_TEST_HOME" python -c "from penny.server import run_server; run_server(port=${PORT})"`,
    url: `http://127.0.0.1:${PORT}/api/health`,
    timeout: Number(process.env.PENNY_UI_START_TIMEOUT || 60_000),
    reuseExistingServer: false,
    env: {
      PENNY_TEST_HOME: storage,
      PENNY_VAULT_DIR: `${storage}/vault`,
      PENNY_DATA_DIR: `${storage}/data`,
    },
  },
});
