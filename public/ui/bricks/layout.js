// How a tab arranges its blocks. A block is { id, view(data, site), bind?(data, site, ui), resize?(data, site) }.
// Blocks take the full width unless wrapped: half(block), third(block).
export const half = (block) => ({ ...block, size: 'half' });
export const third = (block) => ({ ...block, size: 'third' });

/** A tab can ask for several reports: data() returns { name: path }. part(name, block) gives a block the answer of one. */
export const part = (name, block) => ({
  ...block,
  view: (d, site) => (d[name] ? block.view(d[name], site) : ''),
  bind: (d, site, ui) => d[name] && block.bind?.(d[name], site, ui),
  resize: (d, site) => d[name] && block.resize?.(d[name], site),
});

/** The HTML of a list of blocks, each in its slot. */
export const renderBlocks = (blocks, d, site) =>
  `<div class="blocks">${blocks.map((b) => `<div class="slot ${b.size ?? 'full'}" data-block="${b.id}">${b.view(d, site)}</div>`).join('')}</div>`;
