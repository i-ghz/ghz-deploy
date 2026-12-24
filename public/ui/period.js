// The period chosen in the page bar, as words and as the query string of a report.
import { T, LOCALE } from './words.js';
import { state } from './kit.js';

const day = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString(LOCALE, { day: 'numeric', month: 'short', year: 'numeric' });

/** The name shown for the current period, exact dates included. */
export const periodLabel = () => (state.period === 'custom' && state.from && state.to ? T.range(day(state.from), day(state.to)) : T.periods[state.period]);

export const periodQuery = () =>
  state.period === 'custom' && state.from && state.to ? `period=custom&from=${state.from}&to=${state.to}` : `period=${state.period}`;
