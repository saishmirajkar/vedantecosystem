const r2 = (x: number) => Math.round((x + Number.EPSILON) * 100) / 100;

/** Mirrors the server's pricing (line rounded, then tax on the line) so the total shown is the total charged.
 * The server still checks it: a mismatch fails safely with a price-changed error. */
export function lineTotal(price: number, qty: number, rate: number): number {
  const line = r2(price * qty);
  return r2(line + r2((line * rate) / 100));
}
