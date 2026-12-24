export const signed = (n, digits = 1) => {
  if (n == null) return "—";
  const text = Math.abs(n).toFixed(digits);
  return (Number(text) === 0 ? "" : n > 0 ? "+" : "−") + text;
};
export const percent = (n) => `${Math.round(100 * n)}%`;
/** 2025 is 2025–26. */
export const seasonName = (y) =>
  `${y}–${String((y + 1) % 100).padStart(2, "0")}`;
