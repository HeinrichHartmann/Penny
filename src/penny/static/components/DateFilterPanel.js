/**
 * DateFilterPanel component for date range selection.
 */
import { MONTH_BUTTONS } from '../utils/date.js';

export const DateFilterPanel = {
  name: 'DateFilterPanel',
  props: {
    heading: { type: String, required: true },
    state: { type: Object, required: true },
    actions: { type: Object, required: true },
  },
  setup() {
    return {
      monthButtons: MONTH_BUTTONS,
    };
  },
  template: `
    <div>
      <div class="section-heading">
        <h2>{{ heading }}</h2>
        <div class="selector-date-picker-row">
          <input type="date" aria-label="From date" class="date-input" :value="state.filters.from" @input="actions.updateFrom($event.target.value)">
          <span class="selector-date-arrow">→</span>
          <input type="date" aria-label="To date" class="date-input" :value="state.filters.to" @input="actions.updateTo($event.target.value)">
        </div>
      </div>
      <div class="selector-date-shortcuts">
        <div role="group" aria-label="Year">
          <button v-for="y in state.yearButtons.slice().reverse().slice(0, 3)" :key="y" @click="actions.setYear(y)"
            class="shortcut-btn" :aria-pressed="actions.isActiveYear(y)">
            {{ y }}
          </button>
          <button @click="actions.setAll()" class="shortcut-btn" aria-label="All dates"
            :aria-pressed="state.filters.from === state.meta.min_date && state.filters.to === state.meta.max_date">
            All
          </button>
        </div>
        <div role="group" aria-label="Month">
          <button v-for="m in monthButtons" :key="m.value" @click="actions.setMonth($event, m.value)"
            :disabled="state.monthShortcutYear === null"
            class="shortcut-btn" :aria-pressed="actions.isActiveMonth(m.value)">
            {{ m.label }}
          </button>
          <button @click="actions.setYearAllMonths()" class="shortcut-btn" aria-label="All months"
            :aria-pressed="state.monthShortcutYear !== null && state.filters.from === state.monthShortcutYear+'-01-01' && state.filters.to === state.monthShortcutYear+'-12-31'">
            All
          </button>
        </div>
      </div>
    </div>
  `,
};
