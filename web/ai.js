/** What the "Copy for AI" buttons put on the clipboard: Markdown that says where it came from. */

const MOST = 200; // rows
const KINDS = {
  estimate: "Model estimates and forecasts. Records such as 18-9 are results.",
  hindsight:
    "HINDSIGHT: what happened in finished games. Not a rating and not a forecast.",
  record: "How earlier forecasts and ratings did in finished games.",
};

/** The text in a React element, as a reader sees it. */
export function words(node) {
  if (node == null || typeof node === "boolean") return "";
  if (Array.isArray(node)) return node.map(words).join("");
  if (typeof node.type === "function") return words(node.type(node.props)); // small parts of a cell, without state
  if (typeof node === "object") return words(node.props?.children);
  return String(node);
}

export function stamp(edition, kind) {
  return [
    edition.synthetic &&
      "**INVENTED TEST DATA. Every name and number is made up.**",
    KINDS[kind],
    `Source: BILL, a private research site. ${edition.day} edition (${edition.id || "no id"}), model ${edition.model}, version ${edition.version}, information up to ${edition.as_of}. ${edition.label}; do not republish.`,
    "Ratings are points per 100 possessions unless this page says per game; 0 is the average rated player.",
  ]
    .filter(Boolean)
    .join("\n");
}

const line = (cells) =>
  `| ${cells.map((c) => c.replaceAll("|", "\\|").replace(/\s+/g, " ").trim()).join(" | ")} |`;

/** A page's table, cell by cell as shown. Columns without a value in words, such as small charts, are left out. */
export function markdown(columns, rows) {
  const kept = columns.filter((c) => !c.fixed);
  return [
    line(kept.map((c) => words(c.title))),
    line(kept.map(() => "---")),
    ...rows
      .slice(0, MOST)
      .map((r) => line(kept.map((c) => words(c.show ? c.show(r) : r[c.key])))),
    rows.length > MOST && `(The first ${MOST} of ${rows.length} rows.)`,
  ]
    .filter(Boolean)
    .join("\n");
}

export const page = (title, edition, kind, ...parts) =>
  [`# ${title}`, stamp(edition, kind), ...parts].filter(Boolean).join("\n\n") +
  "\n";

const json = (value) => "```json\n" + JSON.stringify(value) + "\n```";

/** A whole profile. The hindsight part comes last, under its own warning. */
export function profile(p, d, edition) {
  const { happened, history, ...rest } = d;
  const { spark, change, rank, ...row } = p;
  const { credit, ...results } = happened ?? {};
  const { log, ...credits } = credit ?? {};
  return page(
    `${p.name}: JALEN profile`,
    edition,
    "estimate",
    "net is offense plus defense. net_sd is its standard deviation (95% range: 1.96 times that). war is projected wins above replacement over 82 games, with an 80% range. parts add up to the rating. Percentiles: 100 is best. play_types are last season's.",
    json({
      player: row,
      ...rest,
      rating_by_week: history.filter(
        (_, i) => (history.length - 1 - i) % 7 === 0,
      ),
    }),
    happened && `## What actually happened\n\n${KINDS.hindsight}`,
    happened && json({ ...results, ...(credit && { credit: credits }) }),
  );
}

export const games = (data, edition) =>
  page(
    `NBA forecasts for ${data.day ?? edition.day}`,
    edition,
    "estimate",
    "margin is home minus away. chance is the home team's chance to win. No betting data is used.",
    json(data.games),
  );

export const game = (g, edition) => {
  const { squads, ...rest } = g;
  return page(
    `${g.away} at ${g.home}: JALEN forecast`,
    edition,
    "estimate",
    "margin is home minus away. chance is the home team's chance to win. p10 to p90 is an 80% range. No betting data is used.",
    json(rest),
  );
};
