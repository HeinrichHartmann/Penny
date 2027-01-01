import { createAccountsViewState } from './accounts.js';
import { formatCurrency } from '../utils/format.js';

export const AccountsView = {
  name: 'AccountsView',
  props: {
    model: { type: Object, required: true },
    actions: { type: Object, required: true },
    filters: { type: Object, required: true },
    toggleAccount: { type: Function, required: true },
  },
  setup(props) {
    const {
      editingAccountId,
      editingAccountData,
      recordingBalanceForId,
      balanceData,
      startEditingAccount,
      cancelEditingAccount,
      startRecordingBalance,
      cancelRecordingBalance,
    } = createAccountsViewState();

    const saveAccountMetadata = async (accountId) => {
      try {
        const updates = {};
        if (editingAccountData.value.display_name !== undefined) {
          updates.display_name = editingAccountData.value.display_name || null;
        }
        if (editingAccountData.value.iban !== undefined) {
          updates.iban = editingAccountData.value.iban || null;
        }
        if (editingAccountData.value.holder !== undefined) {
          updates.holder = editingAccountData.value.holder || null;
        }
        if (editingAccountData.value.notes !== undefined) {
          updates.notes = editingAccountData.value.notes || null;
        }

        cancelEditingAccount();
        await props.actions.saveAccountMetadata(accountId, updates);
      } catch (error) {
        console.error('Failed to update account:', error);
        alert('Failed to update account: ' + error.message);
      }
    };

    const saveBalanceSnapshot = async (accountId) => {
      try {
        const balanceCents = Math.round(parseFloat(balanceData.value.balance_cents) * 100);
        if (isNaN(balanceCents)) {
          alert('Please enter a valid balance amount');
          return;
        }

        await props.actions.saveBalanceSnapshot(accountId, {
          balance_cents: balanceCents,
          balance_date: balanceData.value.balance_date,
          note: balanceData.value.note || null,
        });

        cancelRecordingBalance();
      } catch (error) {
        console.error('Failed to record balance:', error);
        alert('Failed to record balance: ' + error.message);
      }
    };

    const hideAccount = async (accountId) => {
      if (!confirm('Are you sure you want to hide this account? You can show it again using the "Show Archived" toggle.')) {
        return;
      }
      try {
        await props.actions.archiveAccount(accountId);
      } catch (error) {
        console.error('Failed to hide account:', error);
        alert('Failed to hide account: ' + error.message);
      }
    };

    return {
      editingAccountId,
      editingAccountData,
      recordingBalanceForId,
      balanceData,
      startEditingAccount,
      cancelEditingAccount,
      saveAccountMetadata,
      startRecordingBalance,
      cancelRecordingBalance,
      saveBalanceSnapshot,
      hideAccount,
      formatCurrency,
      formatDate: (iso) => iso.split('-').reverse().join('.'),
    };
  },
  template: `
    <div>
      <div class="section-heading">
        <h2>Accounts</h2>
        <label style="display: flex; align-items: center; gap: 8px; cursor: pointer; font-size: 0.9rem;">
          <input
            type="checkbox"
            :checked="model.includeHidden"
            @change="actions.setIncludeHiddenAccounts($event.target.checked)"
            style="cursor: pointer;"
          >
          <span>Show Archived</span>
        </label>
      </div>

      <div v-if="model.loading" class="panel" style="padding: 40px; text-align: center;">
        <p style="color: var(--muted);">Loading accounts...</p>
      </div>

      <div v-else-if="model.accounts.length === 0" class="panel" style="padding: 40px; text-align: center;">
        <p style="color: var(--muted);">No accounts imported yet. Import CSVs to see your accounts here.</p>
      </div>

      <div v-else style="display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 380px), 1fr)); gap: 16px;">
        <div v-for="acc in model.accounts" :key="acc.id"
          :class="['panel', 'account-card', filters.accounts.includes(acc.id) ? 'active' : 'inactive']"
          :style="{
            padding: '16px 18px',
            transition: 'all 0.2s',
            opacity: acc.hidden ? 0.6 : 1,
            border: acc.hidden ? '2px dashed var(--muted)' : ''
          }">

          <div v-if="editingAccountId === acc.id" style="margin-bottom: 16px;">
            <div style="margin-bottom: 12px;">
              <label style="display: block; font-size: 0.75rem; color: var(--muted); margin-bottom: 4px;">Display Name</label>
              <input
                v-model="editingAccountData.display_name"
                type="text"
                :placeholder="acc.bank + ' #' + acc.id"
                @keyup.enter="saveAccountMetadata(acc.id)"
                @keyup.escape="cancelEditingAccount"
                style="width: 100%; padding: 6px 10px; border: 1px solid var(--accent); border-radius: 4px; font-size: 0.9rem;"
                autofocus
              >
            </div>
            <div style="margin-bottom: 12px;">
              <label style="display: block; font-size: 0.75rem; color: var(--muted); margin-bottom: 4px;">IBAN</label>
              <input
                v-model="editingAccountData.iban"
                type="text"
                placeholder="DE89 3704 0044 0532 0130 00"
                @keyup.enter="saveAccountMetadata(acc.id)"
                @keyup.escape="cancelEditingAccount"
                style="width: 100%; padding: 6px 10px; border: 1px solid var(--accent); border-radius: 4px; font-size: 0.9rem;"
              >
            </div>
            <div style="margin-bottom: 12px;">
              <label style="display: block; font-size: 0.75rem; color: var(--muted); margin-bottom: 4px;">Account Holder</label>
              <input
                v-model="editingAccountData.holder"
                type="text"
                placeholder="John Doe"
                @keyup.enter="saveAccountMetadata(acc.id)"
                @keyup.escape="cancelEditingAccount"
                style="width: 100%; padding: 6px 10px; border: 1px solid var(--accent); border-radius: 4px; font-size: 0.9rem;"
              >
            </div>
            <div style="margin-bottom: 12px;">
              <label style="display: block; font-size: 0.75rem; color: var(--muted); margin-bottom: 4px;">Notes</label>
              <textarea
                v-model="editingAccountData.notes"
                placeholder="Optional notes..."
                rows="2"
                @keyup.escape="cancelEditingAccount"
                style="width: 100%; padding: 6px 10px; border: 1px solid var(--accent); border-radius: 4px; font-size: 0.9rem; resize: vertical;"
              ></textarea>
            </div>
            <div style="display: flex; gap: 8px;">
              <button
                @click="saveAccountMetadata(acc.id)"
                class="action primary">
                Save Metadata
              </button>
              <button
                @click="cancelEditingAccount"
                class="action">
                Cancel
              </button>
            </div>
          </div>

          <div v-else-if="recordingBalanceForId === acc.id" style="margin-bottom: 16px;">
            <h3 style="font-size: 1rem; margin-bottom: 12px;">Record Balance Snapshot</h3>
            <div style="margin-bottom: 12px;">
              <label style="display: block; font-size: 0.75rem; color: var(--muted); margin-bottom: 4px;">Balance (€)</label>
              <input
                v-model="balanceData.balance_cents"
                type="number"
                step="0.01"
                placeholder="0.00"
                @keyup.enter="saveBalanceSnapshot(acc.id)"
                @keyup.escape="cancelRecordingBalance"
                style="width: 100%; padding: 6px 10px; border: 1px solid var(--accent); border-radius: 4px; font-size: 0.9rem;"
                autofocus
              >
            </div>
            <div style="margin-bottom: 12px;">
              <label style="display: block; font-size: 0.75rem; color: var(--muted); margin-bottom: 4px;">Date</label>
              <input
                v-model="balanceData.balance_date"
                type="date"
                @keyup.enter="saveBalanceSnapshot(acc.id)"
                @keyup.escape="cancelRecordingBalance"
                style="width: 100%; padding: 6px 10px; border: 1px solid var(--accent); border-radius: 4px; font-size: 0.9rem;"
              >
            </div>
            <div style="margin-bottom: 12px;">
              <label style="display: block; font-size: 0.75rem; color: var(--muted); margin-bottom: 4px;">Note (optional)</label>
              <input
                v-model="balanceData.note"
                type="text"
                placeholder="e.g., Monthly balance check"
                @keyup.enter="saveBalanceSnapshot(acc.id)"
                @keyup.escape="cancelRecordingBalance"
                style="width: 100%; padding: 6px 10px; border: 1px solid var(--accent); border-radius: 4px; font-size: 0.9rem;"
              >
            </div>
            <div style="display: flex; gap: 8px;">
              <button
                @click="saveBalanceSnapshot(acc.id)"
                class="action primary">
                Save Balance
              </button>
              <button
                @click="cancelRecordingBalance"
                class="action">
                Cancel
              </button>
            </div>
          </div>

          <div v-else class="acct">
            <div class="acct-head">
              <button
                class="account-toggle"
                :aria-label="'Include ' + acc.label"
                :aria-pressed="filters.accounts.includes(acc.id)"
                @click="toggleAccount(acc.id)"
              >
                <svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
                  <rect x="2" y="4" width="16" height="12" rx="2"/>
                  <path d="M2 8h16M5 12h4"/>
                </svg>
              </button>
              <div class="acct-title">
                <div class="acct-name">
                  {{ acc.label }}
                  <span v-if="acc.hidden" class="acct-badge">Archived</span>
                </div>
                <div class="acct-meta">
                  {{ acc.bank }}<span v-if="acc.iban"> · {{ acc.iban.slice(-8) }}</span>
                </div>
              </div>
              <div class="acct-total" v-if="acc.estimated_balance_cents != null">
                {{ formatCurrency(acc.estimated_balance_cents) }}
              </div>
              <div class="acct-total acct-muted" v-else>No balance</div>
              <details class="acct-menu">
                <summary aria-label="Account actions">⋯</summary>
                <div class="acct-menu-items">
                  <button class="link" @click="startEditingAccount(acc)">Edit details</button>
                  <button class="link" @click="startRecordingBalance(acc)">Record balance</button>
                  <button v-if="!acc.hidden" class="link danger" @click="hideAccount(acc.id)">Archive account</button>
                  <p class="acct-muted">{{ acc.balance_snapshot_count }} balance snapshots</p>
                  <p v-if="acc.holder" class="acct-muted">{{ acc.holder }}</p>
                  <p v-if="acc.notes" class="acct-muted"><em>{{ acc.notes }}</em></p>
                </div>
              </details>
            </div>

            <ul v-if="acc.subaccount_balances?.length > 1" class="acct-lines">
              <li v-for="sub in acc.subaccount_balances" :key="sub.type">
                <span class="acct-line-name">{{ sub.type }}</span>
                <span class="acct-line-amount">{{ formatCurrency(sub.estimated_balance_cents) }}</span>
              </li>
            </ul>

            <div class="acct-foot">
              <span v-if="acc.up_to_date_as_of">As of {{ formatDate(acc.up_to_date_as_of) }}</span>
              <span v-else>Never imported</span>
              <span>· <a href="#" class="acct-tx-link" @click.prevent="actions.showAccountTransactions(acc.id)">{{ acc.transaction_count.toLocaleString('de-DE') }} transactions</a></span>
            </div>

            <ul v-if="acc.warnings?.length" class="acct-warnings">
              <li v-for="w in acc.warnings" :key="w.id" :class="'acct-warning ' + w.kind">
                <span aria-hidden="true">⚠</span>
                <span class="acct-warning-text">{{ w.message }}</span>
                <button class="acct-warning-dismiss" :aria-label="'Dismiss: ' + w.message"
                  @click="actions.acknowledgeWarning(acc.id, w.id)">✕</button>
              </li>
            </ul>
          </div>
        </div>
      </div>
    </div>
  `,
};
