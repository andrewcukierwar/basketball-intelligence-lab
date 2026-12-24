/**
 * The geometry of a player's emblem: a disc of dots whose size follows the player's skills. Each
 * skill is a petal, as long as its percentile.
 */
const PETALS = [
  ["Points per 75", "Scoring"],
  ["True shooting %", "Efficiency"],
  ["Three-point tries per 75", "Threes"],
  ["Free throw tries per 75", "Free throws"],
  ["Assist %", "Passing"],
  ["Defensive rebound %", "Rebounds"],
  ["Steals per 75", "Steals"],
  ["Blocks per 75", "Blocks"],
];
export const SIZE = 424;
export const REACH = 156;
const CENTER = SIZE / 2,
  CORE = 40,
  STEP = 7.6;

/** The skills that make petals, with the percentile of each; none with too few of them. */
export function petals(skills = []) {
  const found = PETALS.flatMap(([name, label]) => {
    const skill = skills.find((s) => s.name === name);
    return skill?.percentile == null
      ? []
      : [{ label, percentile: skill.percentile }];
  });
  return found.length < 3 ? [] : found;
}

const length = (percentile) =>
  CORE + 14 + ((REACH - CORE - 14) * percentile) / 100;

/** Dots on a grid turned by 45 degrees, always the same ones, so that their size can glide. */
const GRID = [];
for (let i = -20; i <= 20; i++)
  for (let j = -20; j <= 20; j++) {
    const x = ((i + j) * STEP) / Math.SQRT2,
      y = ((i - j) * STEP) / Math.SQRT2;
    const far = Math.hypot(x, y);
    if (far > CORE + 3 && far < REACH)
      GRID.push({
        x: Number((CENTER + x).toFixed(1)),
        y: Number((CENTER + y).toFixed(1)),
        far,
        angle: Math.atan2(x, -y),
      });
  }

const near = (a, b) =>
  Math.abs(((a - b + 3 * Math.PI) % (2 * Math.PI)) - Math.PI);

/** How large each dot is: full by the middle, smaller towards the edge of its petal. */
export function dots(found) {
  const wide = (1.12 * Math.PI) / found.length;
  return GRID.map(({ x, y, far, angle }) => {
    let r = 0;
    if (!found.length) r = 3 * Math.max(0, 1 - far / 118);
    found.forEach((p, i) => {
      const off = near(angle, (2 * Math.PI * i) / found.length) / wide;
      if (off >= 1) return;
      const edge = CORE + (length(p.percentile) - CORE) * (1 - off ** 2.2);
      const depth = (edge - far) / (edge - CORE);
      if (depth > 0) r = Math.max(r, 1.3 + 3.1 * depth ** 0.6);
    });
    return { x, y, r: Number(r.toFixed(2)) };
  });
}

/** Where a petal's words go, outside the disc. */
export function captions(found) {
  return found.map((p, i) => {
    const angle = (2 * Math.PI * i) / found.length;
    const [x, y] = [Math.sin(angle), -Math.cos(angle)];
    return {
      ...p,
      x: CENTER + x * (REACH + 16),
      y: CENTER + y * (REACH + 24) - (y < -0.9 ? 6 : 1),
      anchor: Math.abs(x) < 0.2 ? "middle" : x > 0 ? "start" : "end",
    };
  });
}
