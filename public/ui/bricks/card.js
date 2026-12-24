// A card: a white box with an optional title, a hint under it, an image before them, and actions on the right.
export const card = ({ title = '', hint = '', image = '', actions = '', body = '', className = '', tag = 'section', attrs = '' } = {}) => `
  <${tag} class="card ${className}" ${attrs}>${title || actions ? `<header>${image}<div>${title ? `<h2>${title}</h2>` : ''}${hint ? `<p>${hint}</p>` : ''}</div>${actions}</header>` : ''}${body}</${tag}>`;

/** A centered message in place of empty content. */
export const empty = (message) => `<div class="empty">${message}</div>`;

/** A colored notice above a block: amber, or red with color 'red'. */
export const note = (message, color = '') => `<div class="note ${color}">${message}</div>`;
