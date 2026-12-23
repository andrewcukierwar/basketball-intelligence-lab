/** The explore page without its looks: the address, filters, SQL text and axes. Pure functions. */

export const VIEWS = { scatter: "Scatter", bar: "Bars", table: "Table" };
export const OPS = {
  ge: "at least",
  le: "at most",
  is: "is",
  not: "is not",
  has: "contains",
};
const SYMBOL = { ge: ">=", le: "<=", is: "=", not: "<>" };
/** Tests that a column can take. Numbers have no "contains": 900 is 900.0 to a database. */
export const opsOf = (type) =>
  Object.keys(OPS).filter((op) => type !== "number" || op !== "has");
export const POINTS = 3000;
export const BARS = 30;
export const ROWS = 300;

/** What the address asks for. Anything unknown is dropped, so an old link still opens. */
export function read(search, tables) {
  const q = new URLSearchParams(search);
  const table = tables.find((t) => t.name === q.get("table")) ?? tables[0];
  const sql = q.get("sql");
  const known = (name) =>
    name && (sql != null || table.columns.some((c) => c.name === name)) && name;
  // A column of a query may have a colon in its own name.
  const [, sort, dir] = (q.get("sort") ?? "").match(/^(.*):(up|down)$/s) ?? [];
  return {
    table: table.name,
    sql,
    view: Object.hasOwn(VIEWS, q.get("view")) ? q.get("view") : "table",
    x: known(q.get("x")) || "",
    y: known(q.get("y")) || "",
    color: known(q.get("color")) || "",
    size: known(q.get("size")) || "",
    sort: known(sort) ? { key: sort, dir: dir === "up" ? 1 : -1 } : null,
    filters:
      sql != null
        ? []
        : q.getAll("filter").flatMap((f) => {
            const [column, op, ...value] = f.split(":");
            const found = table.columns.find((c) => c.name === column);
            return found && opsOf(found.type).includes(op)
              ? [{ column, op, value: value.join(":") }]
              : [];
          }),
  };
}

export function write(state) {
  const q = new URLSearchParams();
  if (state.sql == null) q.set("table", state.table);
  else q.set("sql", state.sql);
  q.set("view", state.view);
  for (const k of ["x", "y", "color", "size"]) if (state[k]) q.set(k, state[k]);
  if (state.sort)
    q.set("sort", `${state.sort.key}:${state.sort.dir === 1 ? "up" : "down"}`);
  for (const f of state.filters)
    q.append("filter", `${f.column}:${f.op}:${f.value}`);
  return `?${q}`;
}

const isDay = (v) =>
  /^\d{4}-\d\d-\d\d$/.test(v) &&
  !Number.isNaN(Date.parse(v)) &&
  new Date(v).toISOString().startsWith(v); // no February 30

/** A filter without a value, or with letters where a number or a day belongs, is not used yet. */
export function ready(f, column) {
  const v = f.value.trim();
  if (v === "") return false;
  if (column.type === "number") return Number.isFinite(Number(v));
  return column.type !== "date" || f.op === "has" || isDay(v);
}

/** Whether a query may read one of `names`. These two functions can pick a table while running. */
export const mayRead = (sql, names, reads) =>
  /\bquery(_table)?\b/i.test(sql) ||
  names.some(
    (n) => reads.includes(n) || new RegExp(`\\b${n}\\b`, "i").test(sql),
  );

function passes(value, { op, value: wanted }, type) {
  if (value == null) return false;
  if (op === "has")
    return String(value).toLowerCase().includes(wanted.trim().toLowerCase());
  const other = type === "number" ? Number(wanted) : wanted.trim();
  if (op === "ge") return value >= other;
  if (op === "le") return value <= other;
  return (value === other) === (op === "is");
}

/** Rows of a column-by-column table that pass every filter, sorted. Empty values go last. */
export function select(data, columns, state) {
  const at = Object.fromEntries(data.columns.map((c, i) => [c, i]));
  const type = Object.fromEntries(columns.map((c) => [c.name, c]));
  const used = state.filters.filter((f) => ready(f, type[f.column]));
  const picked = [];
  for (let i = 0; i < (data.values[0]?.length ?? 0); i++)
    if (
      used.every((f) =>
        passes(data.values[at[f.column]][i], f, type[f.column].type),
      )
    )
      picked.push(i);
  if (state.sort) {
    const by = data.values[at[state.sort.key]];
    picked.sort((i, j) => {
      const [a, b] = [by[i], by[j]];
      if (a == null || b == null) return (a == null) - (b == null);
      return (a < b ? -1 : a > b ? 1 : 0) * state.sort.dir;
    });
  }
  return picked.map((i) =>
    Object.fromEntries(data.columns.map((c, k) => [c, data.values[k][i]])),
  );
}

const text = (v) => `'${v.replaceAll("'", "''")}'`;

/** The same question as SQL. */
export function sqlOf(state, columns) {
  const type = Object.fromEntries(columns.map((c) => [c.name, c]));
  const where = state.filters
    .filter((f) => ready(f, type[f.column]))
    .map((f) => {
      const value = f.value.trim();
      if (f.op === "has")
        return `contains(lower(${f.column}::VARCHAR), ${text(value.toLowerCase())})`;
      return `${f.column} ${SYMBOL[f.op]} ${type[f.column].type === "number" ? Number(value) : text(value)}`;
    });
  return [
    `SELECT ${shownColumns(state, columns).join(", ")}`,
    `FROM ${state.table}`,
    where.length && `WHERE ${where.join("\n  AND ")}`,
    state.sort &&
      `ORDER BY ${state.sort.key} ${state.sort.dir === 1 ? "ASC" : "DESC"} NULLS LAST`,
  ]
    .filter(Boolean)
    .join("\n");
}

/** Every column in the table view; next to a chart only what it uses. */
export function shownColumns(state, columns) {
  const names = columns.map((c) => c.name);
  if (state.view === "table") return names;
  const used = new Set([
    ...names.filter((n) => ["player_id", "name", "team"].includes(n)),
    ...[state.x, state.y, state.color, state.size, state.sort?.key],
    ...state.filters.map((f) => f.column),
  ]);
  return names.filter((n) => used.has(n));
}

const cell = (v) =>
  v == null
    ? ""
    : typeof v === "number"
      ? String(v)
      : `"${String(v).replaceAll('"', '""')}"`;

/** Whether a text asks and does not command. DuckDB's read-only transaction guards the rest. */
export const asks = (sql) =>
  /^(select|with|from|values|table|show|describe|summarize|explain|pivot|unpivot|\()(?!\w)/i.test(
    sql.replace(/^(\s|--[^\n]*(\n|$)|\/\*[^]*?\*\/)+/, ""),
  );

export const csv = (data) =>
  [
    data.columns.join(","),
    ...(data.values[0] ?? []).map((_, i) =>
      data.values.map((v) => cell(v[i])).join(","),
    ),
  ].join("\n");

export const SQL_TYPES = { number: "DOUBLE", text: "VARCHAR", date: "DATE" };
export const create = (t) =>
  `CREATE TABLE ${t.name} (${t.columns.map((c) => `${c.name} ${SQL_TYPES[c.type]}`).join(", ")})`;

/** What a reader pastes into their own assistant, before their question. */
export const schemaText = (tables, edition) =>
  [
    `You write one DuckDB SQL query for BILL, a site with NBA player ratings. Data: the ${edition.day} edition of the ${edition.season} season.`,
    "",
    "Rules:",
    "- Answer with a single SELECT (WITH is fine). The database is read-only and holds only the tables below.",
    "- Use only the columns listed. Return at most 5,000 rows. Give every computed column a plain name.",
    "- JALEN ratings are estimates in points per 100 possessions; 0 is the average rated player. Mind the *_sd columns.",
    "- Many numbers can be empty (NULL). Filter on minutes or possessions before ranking players.",
    "- `hindsight` says what happened in finished games. Never present it as a forecast.",
    "- To draw the result, I choose number columns as X and Y. Keep `name` in it to label points.",
    "",
    ...tables.flatMap((t) => [
      `-- ${t.about}. ${t.rows.toLocaleString("en-US")} rows.`,
      `CREATE TABLE ${t.name} (`,
      ...t.columns.map(
        (c, i) =>
          `  ${c.name} ${SQL_TYPES[c.type]}${i < t.columns.length - 1 ? "," : ""} -- ${c.about}`,
      ),
      ");",
      "-- Sample rows:",
      ...t.sample.map(
        (r) => `--   ${r.map((v) => cell(v) || "NULL").join(", ")}`,
      ),
      "",
    ]),
    "My question: ",
  ].join("\n");

/** About `count` round steps from `low` to `high`, whatever their size. */
export function axis(low, high, count = 6) {
  if (low === high) [low, high] = [low - 1, high + 1];
  const rough = (high - low) / count,
    ten = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((m) => m * ten).find((s) => s >= rough * 0.99);
  const from = Math.floor(low / step + 1e-9),
    to = Math.ceil(high / step - 1e-9);
  return {
    at: Array.from({ length: to - from + 1 }, (_, i) =>
      Number(((from + i) * step).toPrecision(12)),
    ),
    digits: Math.max(0, -Math.floor(Math.log10(step) + 1e-9)),
  };
}

/** The three most common values of a text column get a colour each; the rest share a grey. */
export function groups(values) {
  const count = new Map();
  for (const v of values) if (v != null) count.set(v, (count.get(v) ?? 0) + 1);
  return [...count]
    .sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1))
    .slice(0, 3)
    .map(([v]) => v)
    .sort();
}

const preset = (name, about, state) => ({
  name,
  about,
  state: {
    ...{ sql: null, x: "", y: "", color: "", size: "", sort: null },
    ...{ table: "players", view: "scatter", filters: [], ...state },
  },
});
const least = (column, value) => ({ column, op: "ge", value: String(value) });
export const PRESETS = [
  preset("Offense and defense", "Who helps on which side", {
    ...{ x: "offense", y: "defense", color: "position_group", size: "minutes" },
    filters: [least("minutes", 300)],
  }),
  preset(
    "Box score or team results",
    "Where each rating comes from: the box score, or results with the player on court",
    {
      ...{ x: "box_prior", y: "on_court", color: "impact" },
      filters: [least("minutes", 300)],
    },
  ),
  preset("Young risers", "Players under 24 whose rating rose most in 30 days", {
    ...{ view: "bar", y: "change_30", sort: { key: "change_30", dir: -1 } },
    filters: [
      { column: "age", op: "le", value: "23.9" },
      least("minutes", 200),
    ],
  }),
  preset("Luck and skill", "Which results came from luck so far", {
    ...{ table: "hindsight", x: "skill_impact", y: "luck" },
    filters: [least("possessions", 500)],
  }),
  preset("Shooters", "Three-point tries and accuracy", {
    ...{ table: "skills", x: "three_point_tries_per_75", y: "three_point_pct" },
    color: "true_shooting_pct",
    filters: [least("minutes", 300)],
  }),
  preset("WAR by team", "SQL: projected wins above replacement, added up", {
    ...{ view: "bar", y: "war", sort: null },
    sql: "SELECT team AS name, round(sum(war), 1) AS war, count(war) AS players\nFROM players\nWHERE team IS NOT NULL\nGROUP BY team\nORDER BY war DESC",
  }),
];
