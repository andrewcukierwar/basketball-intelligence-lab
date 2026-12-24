/** The Sleeper page's arithmetic that depends on the reader's choices. Pure functions. */

export const SPANS = {
  week: "This week",
  next: "Next week",
  season: "Rest of season",
};
/** A drop that costs the season more than this is only made when the reader asks for it. */
const COST = -1;
/** Drops this close in what they bring are equal; the player with the worse outlook goes. */
const EVEN = 1;

/** What a pickup adds over `span` with the drop that suits it, or with the one the reader chose. */
export function best(player, span, drops, chosen) {
  let options = Object.entries(player.gains);
  if (chosen != null) options = options.filter(([sid]) => sid === chosen);
  else if (span !== "season")
    options = options.filter(([, g]) => g.season >= COST);
  if (!options.length) return null;
  const top = Math.max(...options.map(([, g]) => g[span]));
  const found = options
    .filter(([, g]) => g[span] >= top - EVEN)
    .map(([sid, g]) => ({
      ...g,
      drop: drops.find((d) => d.sid === sid) ?? null,
    }))
    .sort((x, y) => (x.drop?.season ?? 0) - (y.drop?.season ?? 0));
  return found[0];
}

/** Free agents by what they add over `span`, best first. */
export const ranked = (pickups, span, chosen) =>
  pickups.players
    .flatMap((p) => {
      const g = best(p, span, pickups.drops, chosen);
      return g ? [{ ...p, id: p.sid, player: p.id, gain: g }] : [];
    })
    .sort((a, b) => b.gain[span] - a.gain[span]);

const list = new Intl.ListFormat("en-US");

/** The page's first line: what to do now. */
export function headline(data) {
  const lock = data.squad.filter((r) => r.advice === "lock");
  if (lock.length === 1)
    return `Lock in ${lock[0].name}’s ${lock[0].last.points}.`;
  if (lock.length)
    return `Lock in ${list.format(lock.map((r) => `${r.name}’s ${r.last.points}`))}.`;
  if (data.squad.some((r) => r.advice === "wait"))
    return "Wait. No score is worth locking in yet.";
  return "Nothing to lock in right now.";
}
