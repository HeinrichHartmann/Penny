import { computed } from 'vue/dist/vue.esm-bundler.js';
import { formatCurrency } from '../utils/format.js';

const columns = [
  ['booking_date', 'Date'],
  ['booking', 'Booking'],
  ['account', 'Account'],
  ['category', 'Category'],
  ['amount_cents', 'Amount'],
];

export const TransactionsList = {
  name: 'TransactionsList',
  props: {
    model: { type: Object, required: true },
    filter: { type: String, default: null }, // 'expense' | 'income' | null (all)
    limit: { type: Number, default: 0 }, // 0 = no limit, use pagination
  },
  setup(props) {
    const filteredTxns = computed(() => {
      if (!props.limit) return props.model.visibleTransactions;
      let txns = props.model.sortedTransactions;
      if (props.filter === 'expense') {
        txns = txns.filter(tx => tx.amount_cents < 0);
      } else if (props.filter === 'income') {
        txns = txns.filter(tx => tx.amount_cents >= 0);
      }
      return txns.slice(0, props.limit);
    });

    const filteredTotal = computed(() => {
      if (!props.limit) return props.model.transactions?.total_cents ?? 0;
      return filteredTxns.value.reduce((sum, tx) => sum + tx.amount_cents, 0);
    });

    const filteredCount = computed(() => props.limit
      ? filteredTxns.value.length : props.model.filteredTransactionCount);

    const showPagination = computed(() => !props.limit && props.model.filteredTransactionCount > 0);

    return {
      columns,
      formatCurrency,
      formatDay: (iso) => iso.split('-').reverse().join('.'),
      filteredTxns,
      filteredTotal,
      filteredCount,
      showPagination,
    };
  },
  template: `
    <div class="transactions-panel">
      <div class="txn-header-bar">
        <div class="txn-header-main">
          <div class="txn-header">
            Transactions
            <span class="sub">{{ filteredCount }} transactions</span>
          </div>
        </div>
        <div class="txn-header-total">
          <div class="txn-total">
            <span class="txn-total-label">{{ limit ? 'Shown total:' : 'Total:' }}</span>
            <span class="txn-total-value" :class="filteredTotal >= 0 ? 'income-color' : 'expense-color'">
              {{ formatCurrency(filteredTotal) }}
            </span>
          </div>
          <div v-if="!limit && model.transactions?.balance" class="txn-balance"
               title="Total adds up the listed transactions. Balance is the accounts' balance at the end of the period, based on the bank's stated balances.">
            <span class="txn-balance-label">Balance on {{ formatDay(model.transactions.balance.date) }}:</span>
            <span class="txn-balance-value">{{ formatCurrency(model.transactions.balance.cents) }}</span>
          </div>
        </div>
      </div>
      <div class="txn-table-wrap">
        <table>
          <thead>
            <tr>
              <th v-for="[key, label] in columns" :key="key" scope="col" class="sortable-th"
                  :class="{ 'text-right': key === 'amount_cents' }"
                  :aria-sort="model.transactionSortMarker(key) === '↑' ? 'ascending' : model.transactionSortMarker(key) ? 'descending' : null">
                <button type="button" class="breadcrumb-link" @click="model.toggleTransactionSort(key)">
                  {{ label }}<span class="sort-marker" aria-hidden="true">{{ model.transactionSortMarker(key) }}</span>
                </button>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="tx in filteredTxns" :key="tx.fp">
              <td>{{ tx.booking_date }}</td>
              <td class="desc-cell">
                <details>
                  <summary :title="tx.raw_description || tx.booking">
                    <span>{{ tx.booking }}</span>
                  </summary>
                  <div v-if="tx.raw_description && tx.raw_description !== tx.booking" class="booking-text">
                    <strong>{{ tx.entry_count > 1 ? 'Sample booking text' : 'Original booking text' }}</strong>
                    <div>{{ tx.raw_description }}</div>
                  </div>
                  <div v-else-if="tx.secondaryPayee" class="booking-text">
                    Payee: {{ tx.secondaryPayee }}
                  </div>
                </details>
              </td>
              <td>
                <button type="button" class="breadcrumb-link" :title="tx.account" @click="model.applyAccountFilter(tx.account_id)">
                  {{ tx.account }}{{ tx.subaccount ? '/' + tx.subaccount : '' }}
                </button>
              </td>
              <td>
                <span class="category-entry">
                  <span class="cat-dot" :style="{ background: model.categoryColor(tx.category) || 'var(--muted)' }"></span>
                  <button type="button" class="breadcrumb-link category-cell" :title="tx.category" @click="model.applyCategorySelection(tx.category)">
                    {{ tx.category }}
                  </button>
                </span>
              </td>
              <td class="text-right" :class="{ 'income-color': tx.amount_cents > 0 }">
                {{ tx.amount_cents > 0 ? '+' : '' }}{{ formatCurrency(tx.amount_cents) }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="showPagination" class="txn-footer">
        <span class="txn-footer-summary">
          Showing {{ model.transactionRangeStart }}-{{ model.transactionRangeEnd }} of {{ model.filteredTransactionCount }}
        </span>
        <div class="pagination-controls">
          <button class="shortcut-btn" @click="model.goToTransactionPage(1)" :disabled="model.currentTransactionPage === 1">First</button>
          <button class="shortcut-btn" @click="model.goToPreviousTransactionPage()" :disabled="model.currentTransactionPage === 1">Prev</button>
          <button v-for="page in model.transactionPageButtons" :key="page" class="shortcut-btn"
            :class="{ active: model.currentTransactionPage === page }" @click="model.goToTransactionPage(page)">{{ page }}</button>
          <button class="shortcut-btn" @click="model.goToNextTransactionPage()" :disabled="model.currentTransactionPage === model.totalTransactionPages">Next</button>
          <button class="shortcut-btn" @click="model.goToTransactionPage(model.totalTransactionPages)" :disabled="model.currentTransactionPage === model.totalTransactionPages">Last</button>
        </div>
      </div>
    </div>
  `,
};
