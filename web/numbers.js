export const signed = (n, digits = 1) => {
  if (n == null) return "—";
  const text = Math.abs(n).toFixed(digits);
  return (Number(text) === 0 ? "" : n > 0 ? "+" : "−") + text;
};
export const percent = (n) => `${Math.round(100 * n)}%`;
