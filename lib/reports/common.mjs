// Small pieces shared by the reports.

/** a / b, or null when b is 0: a ratio we cannot compute is unknown, not zero. */
export const ratio = (a, b) => (b ? a / b : null);

/**
 * A set of whole numbers, for a report that has millions: 16 bytes each at most, where a Set takes 60 and more. add(n) says if it is
 * new. Past `most` slots of 8 bytes the report stops: this memory is not the one that openToRead (lib/db.mjs) looks at.
 */
export function numberSet(most = 2 ** 23) {
  let bits = 12, slots = new Float64Array(2 ** bits), size = 0; // 0: free, else the number + 1
  const placeOf = (n) => {
    let i = Math.imul((n | 0) ^ Math.imul(n / 4294967296, 0x85ebca6b), 0x9e3779b1) >>> (32 - bits);
    while (slots[i] !== 0 && slots[i] !== n) i = (i + 1) & (slots.length - 1);
    return i;
  };
  function wider() {
    if (slots.length * 2 > most) throw new Error('this report needs too much memory');
    const before = slots;
    (bits += 1), (slots = new Float64Array(2 ** bits));
    for (const n of before) if (n !== 0) slots[placeOf(n)] = n;
  }
  return {
    add(number) {
      const n = number + 1;
      let i = placeOf(n);
      if (slots[i] === n) return false;
      if (++size > slots.length * 0.6) wider(), (i = placeOf(n));
      slots[i] = n;
      return true;
    },
  };
}
