import { expect, test } from '@playwright/test';

test('demo import journey keeps core views populated', async ({ page }) => {
  const uiTimeoutMs = 1_000;
  const firstTransactionDate = () => page.locator('tbody tr').first().locator('td').first();
  const firstBalanceTransactionDate = () => page.locator('main table').last().locator('tbody tr').first().locator('td').first();
  const balanceChartCanvas = () => page.locator('canvas').first();

  await page.goto('/');

  await expect(page.getByRole('heading', { name: 'Import', exact: true })).toBeVisible();

  const importDemoButton = page.getByRole('button', { name: 'Import Demo Data' });
  await expect(importDemoButton).toBeVisible();
  await importDemoButton.click();

  await expect(page.getByRole('heading', { name: 'Import History' })).toBeVisible();
  await expect(importDemoButton).toHaveCount(0);
  await expect(page.getByRole('status')).toContainText('balance-anchors.tsv');
  await expect(page.getByRole('status')).toContainText('Balance snapshots: 4 added, 0 skipped');
  await expect(page.getByText('Balance · Data through 2024-03-29', { exact: true })).toBeVisible();
  const estimate = await page.locator('.summary-card .value').innerText();
  const rulesRow = page.locator('tbody tr').filter({ hasText: /rules\.py/ });
  await expect(rulesRow).toBeVisible();
  await expect(rulesRow.getByRole('checkbox')).toHaveCount(0);

  await page.getByRole('button', { name: 'Accounts' }).click();
  await expect(page.getByRole('heading', { name: 'Accounts', exact: true })).toBeVisible();
  await expect(page.locator('.account-card .acct-total').first()).toHaveText(estimate);
  await expect(page.locator('.account-card').first()).toContainText('Last import');
  await page.locator('.acct-menu summary').first().click();
  await expect(page.getByText(/\b[1-9]\d* transactions\b/).first()).toBeVisible({ timeout: uiTimeoutMs });

  await page.getByRole('button', { name: 'Rules' }).click();
  await expect(page.getByRole('heading', { name: 'Classification Rules' })).toBeVisible();
  await expect.soft(page.getByText(/Last run:/)).toBeVisible({ timeout: uiTimeoutMs });
  await expect.soft(page.getByText('Matched', { exact: true })).toBeVisible({ timeout: uiTimeoutMs });
  await expect.soft(page.getByText('Unmatched', { exact: true })).toBeVisible({ timeout: uiTimeoutMs });
  await expect.soft(page.getByText('Save rules or click "Run Classification" to see results')).toHaveCount(0, { timeout: uiTimeoutMs });

  await page.getByRole('button', { name: 'Transactions' }).click();
  await expect(page.getByRole('heading', { name: 'Transactions', exact: true })).toBeVisible();
  await expect.soft(page.getByRole('button', { name: '2024' })).toBeVisible({ timeout: uiTimeoutMs });
  await expect.soft(page.getByRole('button', { name: '2023' })).toBeVisible({ timeout: uiTimeoutMs });
  await expect.soft(page.getByRole('button', { name: '2022' })).toBeVisible({ timeout: uiTimeoutMs });

  await page.getByRole('button', { name: '2024' }).click();
  await expect.soft(page.locator('input[type="date"]').first()).toHaveValue('2024-01-01', { timeout: uiTimeoutMs });
  await expect.soft(page.locator('input[type="date"]').nth(1)).toHaveValue('2024-12-31', { timeout: uiTimeoutMs });
  await expect.soft(firstTransactionDate()).toContainText('2024-03-29', { timeout: uiTimeoutMs });

  await page.getByRole('button', { name: '2023' }).click();
  await expect.soft(page.locator('input[type="date"]').first()).toHaveValue('2023-01-01', { timeout: uiTimeoutMs });
  await expect.soft(page.locator('input[type="date"]').nth(1)).toHaveValue('2023-12-31', { timeout: uiTimeoutMs });
  await expect.soft(firstTransactionDate()).toContainText('2023-12-29', { timeout: uiTimeoutMs });

  await page.getByRole('button', { name: '2022' }).click();
  await expect.soft(page.locator('input[type="date"]').first()).toHaveValue('2022-01-01', { timeout: uiTimeoutMs });
  await expect.soft(page.locator('input[type="date"]').nth(1)).toHaveValue('2022-12-31', { timeout: uiTimeoutMs });
  await expect.soft(firstTransactionDate()).toContainText('2022-12-29', { timeout: uiTimeoutMs });

  await page.getByRole('button', { name: 'All dates', exact: true }).click();
  await page.getByPlaceholder('Search description').fill('Sparen');
  await expect.soft(page.locator('tbody tr').first()).toBeVisible({ timeout: uiTimeoutMs });
  await expect.soft(page.getByText('Showing 1-24 of 24')).toBeVisible({ timeout: uiTimeoutMs });
  await expect.soft(page.locator('tbody tr').nth(9)).toContainText('2023-06-29', { timeout: uiTimeoutMs });
  const booking = page.locator('tbody tr').nth(9).locator('.desc-cell');
  await booking.locator('summary').click();
  await expect(booking).toContainText('Sparen');

  await page.getByRole('button', { name: 'Report' }).click();
  await expect(page.getByRole('heading', { name: 'Report', exact: true })).toBeVisible();
  await expect.soft(page.getByText('Expenses')).toBeVisible({ timeout: uiTimeoutMs });
  await page.locator('[data-tab="report"]').click();
  await expect.soft(page.locator('pre.report-text')).not.toHaveText('Loading...', { timeout: uiTimeoutMs });

  await page.getByRole('button', { name: 'Balance' }).click();
  await expect(page.getByRole('heading', { name: 'Account Balance History' })).toBeVisible();
  await expect.soft(page.getByText('No balance data available for the selected accounts and date range.')).toHaveCount(0, { timeout: uiTimeoutMs });
  await expect.soft(page.getByText('Recorded Balance Snapshots')).toBeVisible({ timeout: uiTimeoutMs });

  await expect.soft(balanceChartCanvas()).toBeVisible({ timeout: uiTimeoutMs });

  await page.getByRole('button', { name: '2024' }).click();
  await expect.soft(page.locator('input[type="date"]').first()).toHaveValue('2024-01-01', { timeout: uiTimeoutMs });
  await expect.soft(page.locator('input[type="date"]').nth(1)).toHaveValue('2024-12-31', { timeout: uiTimeoutMs });

  await page.getByRole('button', { name: 'Mar' }).click();
  await expect.soft(page.locator('input[type="date"]').first()).toHaveValue('2024-03-01', { timeout: uiTimeoutMs });
  await expect.soft(page.locator('input[type="date"]').nth(1)).toHaveValue('2024-03-31', { timeout: uiTimeoutMs });
  await expect.soft(firstBalanceTransactionDate()).toContainText('2024-03-', { timeout: uiTimeoutMs });
  const marchFirstBalanceDate = (await firstBalanceTransactionDate().textContent())?.trim();
  const marchChartImage = await balanceChartCanvas().evaluate((canvas) => canvas.toDataURL());

  await page.getByRole('button', { name: 'Feb' }).click();
  await expect.soft(page.locator('input[type="date"]').first()).toHaveValue('2024-02-01', { timeout: uiTimeoutMs });
  await expect.soft(page.locator('input[type="date"]').nth(1)).toHaveValue('2024-02-29', { timeout: uiTimeoutMs });
  await expect.soft(firstBalanceTransactionDate()).toContainText('2024-02-', { timeout: uiTimeoutMs });
  const februaryFirstBalanceDate = (await firstBalanceTransactionDate().textContent())?.trim();
  expect(februaryFirstBalanceDate).not.toBe(marchFirstBalanceDate);
  await page.waitForFunction((previousImage) => {
    const canvas = document.querySelector('canvas');
    return Boolean(canvas) && canvas.toDataURL() !== previousImage;
  }, marchChartImage);
});

test('transaction count and total cover all matches on every page', async ({ page }) => {
  const transactions = Array.from({ length: 31 }, (_, i) => ({
    fp: String(i), booking_date: '2024-03-01', amount_cents: -100, category: 'food',
  }));
  await page.route('**/api/transactions?*', route => route.fulfill({
    json: { transactions, count: 31, total_cents: -3100 },
  }));
  await page.goto('/?view=transactions');
  const panel = page.locator('.transactions-panel');
  await panel.locator('tbody tr').nth(17).scrollIntoViewIfNeeded();
  await expect(panel.locator('thead')).toBeInViewport();
  for (const range of ['1-30', '31-31']) {
    await expect(panel.locator('.txn-footer-summary')).toHaveText(`Showing ${range} of 31`);
    await expect(panel.locator('.txn-header')).toContainText('31 transactions');
    await expect(panel.locator('.txn-total')).toHaveText(/Total:\s*-31,00\s*€/);
    if (range === '1-30') await panel.getByRole('button', { name: 'Next' }).click();
  }
});

test('booking labels preserve bank text and expand on narrow screens', async ({ page }) => {
  const merchant = 'Long merchant '.repeat(12).trim();
  const original = `Original booking ${'1234567890'.repeat(12)} REF-42`;
  const transactions = [
    { merchant, raw_description: original, amount_cents: 123456789 },
    { merchant: 'Zed', raw_description: 'ATM withdrawal', classification_rule: '(default)' },
    { merchant: 'Card', raw_description: 'Card reference 21', category: 'uncategorized' },
    { merchant: 'Debit', raw_description: 'Bank debit', transaction_type: 'Debit' },
    { merchant: 'Unknown', raw_description: 'Invoice 65' },
  ].map((tx, index) => ({
    fp: String(index), booking_date: '2024-03-01', amount_cents: -1234,
    category: 'Other', classification_rule: 'matched', account: 'Checking', ...tx,
  }));
  await page.route('**/api/transactions?*', route => route.fulfill({
    json: { transactions, count: 5, total_cents: 123451853 },
  }));
  await page.goto('/?view=transactions');
  const table = page.locator('.txn-table-wrap');
  const labels = table.locator('summary');
  await expect(labels).toHaveText([merchant, 'ATM withdrawal', 'Card reference 21', 'Bank debit', 'Invoice 65']);
  const amounts = table.locator('tbody td:last-child');
  await expect(amounts.first()).toHaveText('+1.234.567,89 €');
  await expect(amounts.nth(1)).toHaveText('-12,34 €');
  await labels.first().press('Enter');
  const source = table.getByText(original, { exact: true });
  await expect(source).toBeVisible();
  await labels.first().press('Enter');
  await expect(source).toBeHidden();
  await page.setViewportSize({ width: 390, height: 844 });
  await labels.first().click();
  await expect(source).toBeVisible();
  expect(await table.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await table.getByRole('button', { name: 'Booking' }).click();
  await expect(labels.first()).toHaveText('ATM withdrawal');
  await labels.first().click();
  await expect(table.getByText('Payee: Zed')).toBeVisible();
});

test('mixed uploads show every outcome and refresh history after failures', async ({ page }) => {
  const outcomes = [
    { json: { filename: 'rules.py', type: 'rules' } },
    { status: 400, json: { detail: 'Invalid statement' } },
    { status: 500, headers: { 'X-Penny-Committed-Sequence': '7', 'X-Penny-Failed-Step': 'classification' },
      json: { detail: 'Rules evaluation failed' } },
    { json: { filename: 'balances.tsv', type: 'balance_anchors', snapshots_created: 1,
      snapshots_skipped: 1, errors: ['Line 3: unknown account'] } },
  ];
  await page.route('**/api/import', route => route.fulfill(outcomes.shift()));
  await page.route('**/api/imports', route => route.fulfill({
    json: { imports: outcomes.length ? [] : [
      { sequence: 7, enabled: true, type: 'ingest', filenames: ['stored.csv'] },
    ] },
  }));
  await page.goto('/');
  await expect(page.getByText(/No imports yet/)).toBeVisible();
  await page.locator('input[type=file]').setInputFiles(
    ['rules.py', 'bad.csv', 'stored.csv', 'balances.tsv'].map(name => ({
      name, mimeType: 'text/plain', buffer: Buffer.from('fixture'),
    }))
  );
  const receipt = page.getByRole('status');
  await expect(receipt).toContainText('Classification rules updated');
  await expect(receipt).toContainText('Invalid statement');
  await expect(receipt).toContainText('Saved as entry #7; classification failed');
  await expect(receipt).toContainText('Balance snapshots: 1 added, 1 skipped');
  await expect(receipt).toContainText('Line 3: unknown account');
  const included = page.getByRole('checkbox', { name: 'Include stored.csv' });
  await expect(included).toBeChecked();
  await page.route('**/api/imports/7/toggle', route => route.fulfill({
    status: 409, json: { detail: 'Cannot rebuild this archive' },
  }));
  await included.click();
  await expect(page.getByText(/Cannot rebuild this archive/)).toBeVisible();
  await expect(included).toBeChecked();
});
