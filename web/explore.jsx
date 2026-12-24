import React, { useContext, useEffect, useMemo, useState } from "react";
import { placeLabels } from "./labels.js";
import { Card } from "./card.jsx";
import { Bars } from "./profile.jsx";
import { Copy, Edition, shortDay, sorted, Table } from "./lib.jsx";
import {
  axis,
  BARS,
  groups,
  OPS,
  mayRead,
  opsOf,
  POINTS,
  PRESETS,
  read,
  ROWS,
  schemaText,
  select,
  shownColumns,
  sqlOf,
  VIEWS,
  write,
} from "./explore.js";

const label = (name) => name.replaceAll("_", " ");
const DAY = 86_400_000;

/** Decimals that a column needs, so that all its values line up. Three at most. */
function digitsOf(rows, name) {
  let most = 0;
  for (const r of rows)
    if (typeof r[name] === "number" && !Number.isInteger(r[name])) {
      const rest = String(r[name]).split(".")[1]?.length ?? 3;
      most = Math.max(most, Math.min(rest, 3));
    }
  return most;
}

function show(value, type, digits) {
  if (value == null) return "—";
  if (type !== "number") return String(value);
  const text = Math.abs(value).toFixed(digits);
  return (value < 0 && Number(text) !== 0 ? "−" : "") + text;
}

const fetched = new Map();
const PATIENCE = 30_000; // milliseconds for one table
const getTable = (id) => (name) => {
  const key = `${id}/${name}`;
  if (!fetched.has(key)) {
    const stop = new AbortController();
    const timer = setTimeout(() => stop.abort(), PATIENCE);
    const asked = fetch(`/api/explore/${name}?edition=${id}`, {
      signal: stop.signal,
    })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .catch(() => {
        throw Error("The BILL API did not send this table.");
      })
      .finally(() => clearTimeout(timer));
    asked.catch(() => fetched.delete(key));
    fetched.set(key, asked);
  }
  return fetched.get(key);
};

/** Colours of one column: up to three groups, or shades of a number. */
function painter(rows, column, whole) {
  if (!column) return { paint: () => "var(--blue)" };
  const values = rows.map((r) => r[column.name]).filter((v) => v != null);
  if (column.type === "number" && values.length) {
    const low = values.reduce((a, b) => Math.min(a, b)),
      high = values.reduce((a, b) => Math.max(a, b));
    const both = low < 0 && high > 0,
      far = Math.max(Math.abs(low), Math.abs(high));
    const mix = (hue, share) =>
      `color-mix(in oklab, ${hue} ${Math.round(100 * share ** 0.6)}%, #cfc9bc)`;
    const paint = (v) => {
      if (v == null) return "var(--paper)";
      if (both)
        return mix(v < 0 ? "var(--pick)" : "var(--blue)", Math.abs(v) / far);
      return mix("var(--blue)", high === low ? 1 : (v - low) / (high - low));
    };
    return {
      paint,
      scale: {
        low,
        high,
        stops: [0, 0.25, 0.5, 0.75, 1].map((s) =>
          paint(low + s * (high - low)),
        ),
      },
    };
  }
  const named = groups(whole);
  const colors = ["var(--blue)", "var(--pick)", "#475569"];
  const paint = (v) => colors[named.indexOf(v)] ?? "#b8ae9a";
  const others = values.some((v) => !named.includes(v));
  return {
    paint,
    keys: [
      ...named.map((v) => [v, paint(v)]),
      ...(others ? [["Other", paint()]] : []),
    ],
  };
}

const number = (v, type) => (type === "date" ? Date.parse(v) / DAY : v);

/** The points farthest from the middle, the farthest first. */
function outliers(dots, px, py) {
  if (dots.length < 10) return [];
  const far = [px, py].map((f) => {
    const v = dots.map(f);
    const mean = v.reduce((a, b) => a + b, 0) / v.length;
    const sd = Math.sqrt(v.reduce((a, b) => a + (b - mean) ** 2, 0) / v.length);
    return v.map((x) => ((x - mean) / (sd || 1)) ** 2);
  });
  return dots
    .map((_, i) => i)
    .sort((i, j) => far[0][j] + far[1][j] - far[0][i] - far[1][i])
    .slice(0, 12);
}

/** The rows that have a place on the chart. */
const placed = (rows, { x, y }) =>
  rows.filter((r) => r[x] != null && r[y] != null);

function Scatter({ rows, columns, state, whole }) {
  const [near, setNear] = useState(null),
    [kept, keep] = useState(null);
  const by = Object.fromEntries(columns.map((c) => [c.name, c]));
  const [cx, cy] = [by[state.x], by[state.y]];
  const all = placed(rows, state);
  const dots = all.slice(0, POINTS);
  if (!dots.length) return <p>No row has both numbers.</p>;
  const narrow = window.innerWidth < 700;
  const [width, height, left, right, top, bottom] = narrow
    ? [380, 360, 52, 14, 14, 46]
    : [1100, 520, 60, 16, 16, 48];
  const scale = (c, count) => {
    const v = dots.map((r) => number(r[c.name], c.type));
    return axis(
      v.reduce((a, b) => Math.min(a, b)),
      v.reduce((a, b) => Math.max(a, b)),
      count,
    );
  };
  const ax = scale(cx, narrow ? 4 : 8),
    ay = scale(cy, 6);
  const ends = (a) => [a.at[0], a.at[a.at.length - 1]];
  const [x0, x1] = ends(ax),
    [y0, y1] = ends(ay);
  const px = (r) =>
      left +
      ((number(r[cx.name], cx.type) - x0) * (width - left - right)) / (x1 - x0),
    py = (r) =>
      height -
      bottom -
      ((number(r[cy.name], cy.type) - y0) * (height - top - bottom)) /
        (y1 - y0);
  const tick = (v, a, c) =>
    c.type === "date"
      ? shortDay(new Date(v * DAY).toISOString().slice(0, 10))
      : (v < 0 ? "−" : "") + Math.abs(v).toFixed(a.digits);
  const most = state.size
    ? dots.reduce((m, r) => Math.max(m, Math.abs(r[state.size] ?? 0)), 0)
    : 0;
  const radius = (r) =>
    most
      ? 2.5 + 6 * Math.sqrt(Math.abs(r[state.size] ?? 0) / most)
      : dots.length > 800
        ? 2.5
        : 5;
  const { paint, keys, scale: shades } = painter(dots, by[state.color], whole);
  const at = near ?? kept,
    chosen = dots[at];
  const find = (e) => {
    const box = e.currentTarget.getBoundingClientRect();
    const mx = ((e.clientX - box.left) * width) / box.width,
      my = ((e.clientY - box.top) * height) / box.height;
    let best = null,
      far = 24 ** 2;
    dots.forEach((r, i) => {
      const d = (px(r) - mx) ** 2 + (py(r) - my) ** 2;
      if (d < far) [best, far] = [i, d];
    });
    return best;
  };
  const told = [...new Set([state.x, state.y, state.color, state.size])].filter(
    (n) => n && by[n],
  );
  const digits = Object.fromEntries(told.map((n) => [n, digitsOf(dots, n)]));
  const title = (r) => r.name ?? r.team ?? "Row";
  const spot = (i) => ({
    key: i,
    name: String(title(dots[i])),
    x: px(dots[i]),
    y: py(dots[i]),
    r: radius(dots[i]),
  });
  const spots = dots.map((_, i) => spot(i));
  const area = { x0: left, x1: width - right, y0: 0, y1: height - bottom };
  const main = placeLabels(chosen ? [spot(at)] : [], spots, area, { size: 13 });
  const names = placeLabels(
    outliers(dots, px, py)
      .filter((i) => i !== at && dots[i].name)
      .map(spot),
    spots,
    area,
    { taken: main.map((m) => m.box), most: 2 },
  ).slice(0, 4);
  return (
    <figure className="explored">
      <svg
        className="plot"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`${label(cy.name)} against ${label(cx.name)}, ${dots.length} points. The table below has the values.`}
        onPointerMove={(e) => setNear(find(e))}
        onPointerLeave={() => setNear(null)}
        onClick={(e) => keep(find(e))}
      >
        {ax.at.map((t) => (
          <g key={`x${t}`}>
            <path
              className={t === 0 && cx.type === "number" ? "reference" : "grid"}
              d={`M${left + ((t - x0) * (width - left - right)) / (x1 - x0)} ${top}V${height - bottom}`}
            />
            <text
              x={left + ((t - x0) * (width - left - right)) / (x1 - x0)}
              y={height - bottom + 16}
              textAnchor="middle"
            >
              {tick(t, ax, cx)}
            </text>
          </g>
        ))}
        {ay.at.map((t) => (
          <g key={`y${t}`}>
            <path
              className={t === 0 && cy.type === "number" ? "reference" : "grid"}
              d={`M${left} ${height - bottom - ((t - y0) * (height - top - bottom)) / (y1 - y0)}H${width - right}`}
            />
            <text
              x={left - 7}
              y={
                height -
                bottom -
                ((t - y0) * (height - top - bottom)) / (y1 - y0) +
                4
              }
              textAnchor="end"
            >
              {tick(t, ay, cy)}
            </text>
          </g>
        ))}
        <text x={(left + width - right) / 2} y={height - 6} textAnchor="middle">
          {label(cx.name)}
        </text>
        <text
          transform={`translate(12 ${(top + height - bottom) / 2}) rotate(-90)`}
          textAnchor="middle"
        >
          {label(cy.name)}
        </text>
        {dots.map((r, i) => (
          <circle
            key={i}
            cx={px(r)}
            cy={py(r)}
            r={radius(r)}
            style={{ fill: paint(r[state.color]) }}
          />
        ))}
        {names.map((l) => (
          <text
            key={`o${l.key}`}
            className="outlier"
            x={l.at.x}
            y={l.at.y}
            textAnchor={l.at.anchor}
          >
            {l.name}
          </text>
        ))}
        {chosen && (
          <>
            <circle
              className="near"
              cx={px(chosen)}
              cy={py(chosen)}
              r={radius(chosen) + 2}
            />
            {main.map((l) => (
              <text
                key="name"
                className="name"
                x={l.at.x}
                y={l.at.y}
                textAnchor={l.at.anchor}
              >
                {l.name}
              </text>
            ))}
          </>
        )}
      </svg>
      <figcaption>
        {keys && (
          <p className="legend">
            <b>{label(state.color)}</b>
            {keys.map(([name, color]) => (
              <span key={name}>
                <i style={{ background: color }} /> {name}
              </span>
            ))}
          </p>
        )}
        {shades && (
          <p className="legend">
            <b>{label(state.color)}</b>{" "}
            {show(shades.low, "number", digits[state.color])}
            <svg
              className="shades"
              viewBox="0 0 100 10"
              preserveAspectRatio="none"
              aria-hidden="true"
            >
              <linearGradient id="shades">
                {shades.stops.map((color, i, all) => (
                  <stop
                    key={i}
                    offset={i / (all.length - 1)}
                    stopColor={color}
                  />
                ))}
              </linearGradient>
              <rect width="100" height="10" fill="url(#shades)" />
            </svg>
            {show(shades.high, "number", digits[state.color])}
          </p>
        )}
        <p aria-live="polite">
          {chosen ? (
            <>
              <b>{title(chosen)}</b>
              {told.map(
                (n) =>
                  ` · ${label(n)} ${show(chosen[n], by[n].type, digits[n])}`,
              )}
            </>
          ) : (
            `${dots.length.toLocaleString("en-US")} points${state.size ? `; bigger dots have ${dots.some((r) => r[state.size] < 0) ? `a ${label(state.size)} farther from 0` : `more ${label(state.size)}`}` : ""}.`
          )}
          {!chosen && <span data-no-card=""> Point at one to see it.</span>}
          {all.length > dots.length &&
            ` Only the first ${POINTS.toLocaleString("en-US")} of ${all.length.toLocaleString("en-US")} rows are drawn: add a filter.`}
        </p>
      </figcaption>
    </figure>
  );
}

const titled = (t) => t.charAt(0).toUpperCase() + t.slice(1);
/** A chart that can be saved, unless it may put hindsight next to estimates. */
const Framed = ({ off, children, ...about }) =>
  off ? children : <Card {...about}>{children}</Card>;

function Results({ rows, columns, state, change, whole, back, mixed }) {
  const by = Object.fromEntries(columns.map((c) => [c.name, c]));
  const axes = (kinds, name) => by[name] && kinds.includes(by[name].type);
  const names =
    state.sql == null
      ? shownColumns(state, columns)
      : columns.map((c) => c.name);
  const shown = rows.slice(0, ROWS);
  const digits = Object.fromEntries(names.map((n) => [n, digitsOf(shown, n)]));
  // a row of a finished season opens that season's profile
  const old = state.sql
    ? mayRead(state.sql, ["past_seasons"], [])
    : state.table === "past_seasons";
  const text =
    columns.find((c) => c.name === "name") ??
    columns.find((c) => c.type !== "number");
  const drawn = axes(["number"], state.y)
    ? rows.filter((r) => r[state.y] != null)
    : [];
  const numbers = ["number", "date"];
  const pictured =
    state.view === "bar"
      ? axes(["number"], state.y)
      : state.view === "scatter" &&
        axes(numbers, state.x) &&
        axes(numbers, state.y);
  const pictures =
    state.view === "bar"
      ? drawn.slice(0, BARS)
      : placed(rows, state).slice(0, POINTS);
  const asked = [
    text?.name,
    "team",
    ...(state.view === "bar"
      ? [state.y]
      : [state.x, state.y, state.color, state.size]),
  ].filter((n) => by[n]);
  return (
    <>
      <Framed
        off={mixed || !pictured || !pictures.length}
        title={titled(
          state.view === "bar"
            ? label(state.y)
            : `${label(state.y ?? "")} against ${label(state.x ?? "")}`,
        )}
        kind={back ? "hindsight" : "explore"}
        range="This chart shows no ranges. Columns that end in “sd” hold the uncertainty."
        data={{
          ...(state.sql != null && { sql: state.sql }),
          rows: rows.length,
          drawn: pictures.map((r) =>
            Object.fromEntries(asked.map((n) => [n, r[n]])),
          ),
        }}
      >
        {state.view === "scatter" &&
          (axes(["number", "date"], state.x) &&
          axes(["number", "date"], state.y) ? (
            <Scatter {...{ rows, columns, state, whole }} />
          ) : (
            <p>Choose number columns for X and Y.</p>
          ))}
        {state.view === "bar" &&
          (axes(["number"], state.y) ? (
            <figure className="explored">
              <figcaption>
                <b>{label(state.y)}</b>
                {drawn.length > BARS &&
                  `, first ${BARS} of ${drawn.length.toLocaleString("en-US")} rows`}
              </figcaption>
              <Bars
                label={label(state.y)}
                format={(v) =>
                  show(v, "number", digitsOf(drawn.slice(0, BARS), state.y))
                }
                rows={drawn.slice(0, BARS).map((r, i) => ({
                  id: i,
                  name: text ? String(r[text.name] ?? "—") : `Row ${i + 1}`,
                  value: r[state.y],
                }))}
              />
            </figure>
          ) : (
            <p>Choose a number column for the bars.</p>
          ))}
      </Framed>
      <p className="note">
        {rows.length.toLocaleString("en-US")}{" "}
        {rows.length === 1 ? "row" : "rows"}
        {rows.length > ROWS && `; the table shows the first ${ROWS}`}.
      </p>
      {rows.length === 0 ? (
        <p>Nothing matches.</p>
      ) : (
        <Table
          columns={names.map((n) => ({
            key: n,
            title: label(n),
            text: by[n].type !== "number",
            help: by[n].about,
            show: ({ r }) =>
              n === "name" &&
              Number.isInteger(r.player_id) &&
              (!old || r.season) ? (
                <a
                  href={`/players/${r.player_id}${old ? `?season=${r.season}` : ""}`}
                >
                  {r.name}
                </a>
              ) : (
                show(r[n], by[n].type, digits[n])
              ),
          }))}
          rows={shown.map((r, i) => ({ id: i, r }))}
          sort={state.sort ?? {}}
          setSort={(sort) => change({ sort })}
          copy={
            !mixed && {
              title: "BILL explore result",
              kind: back ? "hindsight" : "estimate",
            }
          }
        />
      )}
      {mixed && (
        <p className="note">
          “Copy for AI” and saving are off, because this query may put hindsight
          and estimates in one table. Ask for them in two queries to copy both.
        </p>
      )}
    </>
  );
}

function Pick({ name, value, options, set, none }) {
  return (
    <label>
      {name}{" "}
      <select value={value} onChange={(e) => set(e.target.value)}>
        {(none || !options.some((o) => o[0] === value)) && (
          <option value="">{none ?? "Choose"}</option>
        )}
        {options.map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </select>
    </label>
  );
}

function Look({ state, columns, change }) {
  const some = (...kinds) =>
    columns
      .filter((c) => kinds.includes(c.type) && c.name !== "player_id")
      .map((c) => [c.name, label(c.name)]);
  const pick = (name, key, options, none) => (
    <Pick
      {...{ name, options, none }}
      value={state[key]}
      set={(v) => change({ [key]: v })}
    />
  );
  return (
    <div className="asks">
      <Pick
        name="Show as"
        value={state.view}
        options={Object.entries(VIEWS)}
        set={(view) => change({ view })}
      />
      {state.view === "scatter" && pick("X", "x", some("number", "date"))}
      {state.view !== "table" &&
        pick(
          state.view === "bar" ? "Length" : "Y",
          "y",
          some(...(state.view === "bar" ? ["number"] : ["number", "date"])),
        )}
      {state.view === "scatter" &&
        pick("Color", "color", some("number", "text"), "None")}
      {state.view === "scatter" && pick("Size", "size", some("number"), "None")}
    </div>
  );
}

function Filters({ state, columns, change }) {
  const set = (i, part) =>
    change({
      filters: state.filters.map((f, k) => (k === i ? { ...f, ...part } : f)),
    });
  return (
    <div className="asks">
      {state.filters.map((f, i) => {
        const type = columns.find((c) => c.name === f.column).type;
        return (
          <fieldset key={i}>
            <legend>Filter {i + 1}</legend>
            <select
              aria-label="Column"
              value={f.column}
              onChange={(e) => {
                const to = columns.find((c) => c.name === e.target.value);
                const op = opsOf(to.type).includes(f.op) ? f.op : "ge";
                set(i, { column: to.name, op, value: "" });
              }}
            >
              {columns.map((c) => (
                <option key={c.name} value={c.name}>
                  {label(c.name)}
                </option>
              ))}
            </select>
            <select
              aria-label="Test"
              value={f.op}
              onChange={(e) => set(i, { op: e.target.value })}
            >
              {opsOf(type).map((key) => (
                <option key={key} value={key}>
                  {OPS[key]}
                </option>
              ))}
            </select>
            <input
              aria-label="Value"
              type={type === "date" && f.op !== "has" ? "date" : "text"}
              inputMode={type === "number" ? "decimal" : undefined}
              value={f.value}
              onChange={(e) => set(i, { value: e.target.value })}
            />
            <button
              aria-label={`Remove filter ${i + 1}`}
              onClick={() =>
                change({ filters: state.filters.filter((_, k) => k !== i) })
              }
            >
              ×
            </button>
          </fieldset>
        );
      })}
      <button
        onClick={() => {
          const names = columns.map((c) => c.name);
          const column =
            ["minutes", "possessions", "name"].find((n) => names.includes(n)) ??
            names[0];
          change({
            filters: [
              ...state.filters,
              { column, op: column === "name" ? "has" : "ge", value: "" },
            ],
          });
        }}
      >
        + Filter
      </button>
    </div>
  );
}

function Sql({
  tables,
  state,
  change,
  draft,
  setDraft,
  setReads,
  back,
  mixed,
}) {
  const id = useContext(Edition);
  const [answer, setAnswer] = useState({});
  const [again, setAgain] = useState(0);
  useEffect(() => {
    let current = true;
    if (!state.sql.trim()) return setAnswer({});
    setAnswer({ waiting: true });
    const asked = state.sql;
    import("./sql.js")
      .then(({ run }) => run(state.sql, id, tables, getTable(id)))
      .then((found) => {
        if (!current) return;
        setReads(found.reads);
        setAnswer({ asked, found });
      })
      .catch((e) => current && setAnswer({ asked, error: e.message }));
    return () => {
      current = false;
    };
  }, [state.sql, again, id]);
  const go = () =>
    draft === state.sql ? setAgain(again + 1) : change({ sql: draft });
  const { found } = answer;
  return (
    <section data-asked={answer.asked}>
      <label className="sql">
        SQL (DuckDB, read-only)
        <textarea
          rows={Math.min(16, Math.max(5, draft.split("\n").length + 1))}
          spellCheck="false"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) go();
          }}
        />
      </label>
      <p>
        <button onClick={go}>Run</button>{" "}
        <span className="hint">
          Ctrl or ⌘ + Enter. Everything runs in this browser; the first query
          loads about 35 MB.
        </span>
      </p>
      {answer.waiting && <p role="status">Running…</p>}
      {answer.error && (
        <pre role="alert" className="warn">
          {answer.error}
        </pre>
      )}
      {found && (
        <>
          <Look state={state} columns={found.columns} change={change} />
          {found.cut && (
            <p className="warn">Only the first 5,000 rows are kept.</p>
          )}
          <Results
            rows={
              found.columns.some((c) => c.name === state.sort?.key)
                ? sorted(found.rows, state.sort)
                : found.rows
            }
            columns={found.columns}
            state={state}
            change={change}
            whole={found.rows.map((r) => r[state.color])}
            back={back}
            mixed={mixed}
          />
        </>
      )}
    </section>
  );
}

function Builder({ tables, state, change, back }) {
  const id = useContext(Edition);
  const table = tables.find((t) => t.name === state.table);
  const [answer, setAnswer] = useState({});
  useEffect(() => {
    let current = true;
    getTable(id)(state.table)
      .then((data) => current && setAnswer({ name: state.table, data }))
      .catch((e) => current && setAnswer({ error: e.message }));
    return () => {
      current = false;
    };
  }, [state.table, id]);
  const data = answer.name === state.table ? answer.data : null;
  const rows = useMemo(
    () => data && select(data, table.columns, state),
    [data, state],
  );
  return (
    <>
      <div className="asks">
        <Pick
          name="Table"
          value={state.table}
          options={tables.map((t) => [t.name, label(t.name)])}
          set={(name) =>
            change({
              table: name,
              view: "table",
              x: "",
              y: "",
              color: "",
              size: "",
              sort: null,
              filters: [],
            })
          }
        />
        <span className="hint">{table.about}.</span>
      </div>
      <Look state={state} columns={table.columns} change={change} />
      <Filters state={state} columns={table.columns} change={change} />
      {answer.error ? (
        <p role="alert">{answer.error}</p>
      ) : rows ? (
        <Results
          rows={rows}
          columns={table.columns}
          state={state}
          change={change}
          back={back}
          whole={
            state.color ? data.values[data.columns.indexOf(state.color)] : []
          }
        />
      ) : (
        <p>Loading…</p>
      )}
      <details>
        <summary>What the columns mean</summary>
        <dl className="meanings">
          {table.columns.map((c) => (
            <div key={c.name}>
              <dt>{label(c.name)}</dt>
              <dd>{c.about}</dd>
            </div>
          ))}
        </dl>
      </details>
    </>
  );
}

export function Explore({ data, edition }) {
  const { tables } = data;
  const from = () =>
    location.search ? read(location.search, tables) : PRESETS[0].state;
  const [state, setState] = useState(from),
    [draft, setDraft] = useState(state.sql ?? "");
  useEffect(() => {
    const back = () => {
      const next = from();
      setState(next);
      setDraft(next.sql ?? "");
    };
    addEventListener("popstate", back);
    return () => removeEventListener("popstate", back);
  }, []);
  const change = (part, push = false) => {
    const next = { ...state, ...part };
    setState(next);
    if ("sql" in part) setDraft(part.sql ?? "");
    history[push ? "pushState" : "replaceState"](
      null,
      "",
      location.pathname + write(next),
    );
  };
  const [reads, setReads] = useState([]); // tables that the last query used
  const past = tables.filter((t) => t.hindsight).map((t) => t.name);
  const looksBack =
    state.sql == null
      ? past.includes(state.table)
      : mayRead(state.sql, past, reads);
  const mixed =
    looksBack &&
    state.sql != null &&
    mayRead(
      state.sql,
      tables.filter((t) => !t.hindsight).map((t) => t.name),
      reads,
    );
  const table = tables.find((t) => t.name === state.table);
  return (
    <>
      <small>Research / Explore</small>
      <h1>Ask your own question</h1>
      <p className="lede">
        Draw and filter BILL’s numbers, or write SQL. It all happens in your
        browser, and the address of this page always holds what you see.
      </p>
      <h2>Start from</h2>
      <div className="presets">
        {PRESETS.map((p) => (
          <button
            key={p.name}
            title={p.about}
            aria-pressed={write(p.state) === write(state)}
            onClick={() => change(p.state, true)}
          >
            {p.name}
          </button>
        ))}
      </div>
      <div className="bar">
        <div className="presets" role="group" aria-label="How to ask">
          <button
            aria-pressed={state.sql == null}
            onClick={() =>
              state.sql != null && change({ ...PRESETS[0].state }, true)
            }
          >
            Build
          </button>
          <button
            aria-pressed={state.sql != null}
            onClick={() =>
              state.sql == null &&
              change(
                { sql: sqlOf(state, table.columns), filters: [], sort: null },
                true,
              )
            }
          >
            Write SQL
          </button>
        </div>
        <span>
          <Copy text={() => location.origin + location.pathname + write(state)}>
            Copy link
          </Copy>{" "}
          <Copy text={() => schemaText(tables, edition)}>
            Copy schema for your AI
          </Copy>
        </span>
      </div>
      {looksBack && (
        <p className="notice" role="note">
          <b>May include hindsight.</b> Hindsight says what happened in finished
          games. It is not a rating and not a forecast.
        </p>
      )}
      {state.sql == null ? (
        <Builder {...{ tables, state, change, back: looksBack }} />
      ) : (
        <Sql
          {...{
            tables,
            state,
            change,
            draft,
            setDraft,
            setReads,
            back: looksBack,
            mixed,
          }}
        />
      )}
      <p className="note">
        Ratings are JALEN’s estimates in points per 100 possessions. A link
        shows the newest edition, so its numbers change every day. Search enough
        charts and some pattern will turn up by chance. For your own AI: paste
        the schema, ask, and bring the SQL back here. Read it before you trust
        the answer.
      </p>
    </>
  );
}
