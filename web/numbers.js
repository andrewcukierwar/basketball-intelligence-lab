export const signed = (n, digits = 1) => {
  if (n == null) return "—";
  const text = Math.abs(n).toFixed(digits);
  return (Number(text) === 0 ? "" : n > 0 ? "+" : "−") + text;
};
export const percent = (n) => `${Math.round(100 * n)}%`;
/** 2025 is 2025–26. */
export const seasonName = (y) =>
  `${y}–${String((y + 1) % 100).padStart(2, "0")}`;
/** Possessions a minute, as in the league since 2016–17 (2.05 to 2.13). Teams differ by up to 4%. */
const PACE = 2.09;
/** A rating per 100 possessions as points in a player's usual game; null without a game. */
export const perGame = (rating, { minutes, games }) =>
  rating == null || !games ? null : (rating * (minutes / games) * PACE) / 100;
