import { SelectorHeader } from '../components/SelectorHeader.js';
import { TransactionsList } from './TransactionsList.js';

export const TransactionsView = {
  name: 'TransactionsView',
  components: {
    SelectorHeader,
    TransactionsList,
  },
  props: {
    model: { type: Object, required: true },
  },
  template: `
    <div>
      <selector-header
        heading="Transactions"
        :state="model.selectorState"
        :actions="model.selectorActions"
      ></selector-header>

      <transactions-list :model="model"></transactions-list>
    </div>
  `,
};
