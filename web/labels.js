/** Where names go on a dot chart, so that they cover neither each other nor many dots. */

const touch = (a, b) =>
  a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;

/**
 * Places for `items` (`{key, name, x, y, r}`), the most important first. `dots` are all `{x, y, r}`,
 * `area` is the plot and `taken` are boxes that already hold text, all as `{x0, y0, x1, y1}`. A name
 * without a free place, or that would cover more than `most` dots, is left out. `size` is the font
 * size.
 */
export function placeLabels(
  items,
  dots,
  area,
  { size = 12, taken = [], most = Infinity } = {},
) {
  const used = [...taken],
    placed = [];
  for (const item of items) {
    const wide = item.name.length * size * 0.58,
      gap = item.r + 5;
    let best = null;
    for (const [dx, dy, anchor] of [
      [gap, 0, "start"],
      [-gap, 0, "end"],
      [gap * 0.7, -gap, "start"],
      [-gap * 0.7, -gap, "end"],
      [gap * 0.7, gap, "start"],
      [-gap * 0.7, gap, "end"],
      [0, -gap - size * 0.6, "middle"],
      [0, gap + size * 0.6, "middle"],
    ]) {
      const x = item.x + dx,
        y = item.y + dy;
      const x0 =
        x - (anchor === "end" ? wide : anchor === "middle" ? wide / 2 : 0);
      const box = { x0, x1: x0 + wide, y0: y - size * 0.6, y1: y + size * 0.6 };
      if (
        box.x0 < area.x0 ||
        box.x1 > area.x1 ||
        box.y0 < area.y0 ||
        box.y1 > area.y1 ||
        used.some((u) => touch(u, box))
      )
        continue;
      const covered = dots.filter((d) =>
        touch(box, {
          x0: d.x - d.r,
          x1: d.x + d.r,
          y0: d.y - d.r,
          y1: d.y + d.r,
        }),
      ).length;
      if (!best || covered < best.covered)
        best = { ...item, covered, box, at: { x, y: y + size * 0.35, anchor } };
    }
    if (!best || best.covered > most) continue;
    used.push(best.box);
    placed.push(best);
  }
  return placed;
}
