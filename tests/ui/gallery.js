import { expect, test } from '@playwright/test';

test.use({
  viewport: { width: 1440, height: 960 },
  locale: 'en-US',
  timezoneId: 'UTC',
  deviceScaleFactor: 1,
  reducedMotion: 'reduce',
});

// Keep the real demo data and calculations, but not local paths or wall-clock times.
async function stabilizeMetadata(page) {
  const timestamp = '2024-04-01T09:30:00Z';
  const filename = `0002_${timestamp}_rules.py`;
  await page.route('**/api/imports', async route => {
    const response = await route.fetch();
    const json = await response.json();
    for (const item of json.imports) {
      item.timestamp = timestamp;
      if (item.type === 'rules') item.filenames = [filename];
    }
    await route.fulfill({ response, json });
  });
  await page.route('**/api/rules', async route => {
    const response = await route.fetch();
    const json = await response.json();
    const path = `Penny/rules/${filename}`;
    const run = json.latest_run;
    run.started_at = timestamp;
    run.stats.elapsed_seconds = 0.02;
    for (const log of run.logs) {
      log.message = log.message.replace(json.path, path).replace(/completed in [\d.]+s/, 'completed in 0.02s');
    }
    json.path = path;
    await route.fulfill({ response, json });
  });
}

test('Penny gallery', async ({ page }) => {
  await stabilizeMetadata(page);
  const capture = async (name, subject = page) => {
    await test.step(name, async () => {
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize().width);
      await expect.soft(subject).toHaveScreenshot(`${name}.png`, { animations: 'disabled' });
    });
  };
  const show = async (view, ready, tab = 'expense') => {
    await page.goto(`/?view=${view}&tab=${tab}&from=2024-03-01&to=2024-03-31`);
    await expect(page.locator(ready).first()).toBeVisible();
    await page.waitForLoadState('networkidle');
  };

  await page.goto('/');
  const demo = page.getByRole('button', { name: 'Import Demo Data' });
  await expect(demo).toBeVisible();
  await capture('import-empty');
  await demo.click();
  await expect(page.getByText('Import Successful')).toBeVisible();
  await expect(page.locator('tbody tr').first()).toBeVisible();
  await capture('import');

  for (const [view, ready] of [
    ['accounts', '.account-card'],
    ['rules', 'textarea'],
    ['transactions', 'tbody tr'],
    ['balance', 'canvas'],
    ['settings', 'main input[type=checkbox]'],
  ]) {
    await show(view, ready);
    await capture(view);
  }
  for (const [tab, ready] of [
    ['expense', 'canvas'],
    ['income', 'canvas'],
    ['cashflow', 'canvas'],
    ['breakout', 'canvas'],
    ['activity', '.tab-content .txn-header'],
    ['heatmap', '.tab-content .txn-header'],
    ['report', 'pre.report-text'],
  ]) {
    await show('report', ready, tab);
    await capture(tab === 'report' ? 'report-text' : `report-${tab}`);
  }

  await page.setViewportSize({ width: 390, height: 844 });
  for (const [view, ready] of [['import', 'tbody tr'], ['transactions', 'tbody tr'], ['report', 'canvas']]) {
    await show(view, ready);
    await capture(`${view}-narrow`);
  }
  await capture('chart-narrow', page.locator('.tab-content'));
});
