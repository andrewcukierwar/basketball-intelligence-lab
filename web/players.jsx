import React, { useContext, useState } from "react";
import { Lines, Spark, ticks } from "./charts.jsx";
import { Card } from "./card.jsx";
import { Explained } from "./profile.jsx";
import { profile } from "./ai.js";
import { placeLabels } from "./labels.js";
import { Portrait } from "./portrait.jsx";
import {
  About,
  Copy,
  Load,
  percent,
  shortDay,
  signed,
  sorted,
  Table,
} from "./lib.jsx";

/** The best rating, the largest surprises both ways, and the second-best rating. */
const notable = (players) => {
  const by = (f) => [...players].sort((a, b) => f(b) - f(a));
  const [first, second] = by((p) => p.net);
  const change = by((p) => p.net - p.projection);
  return [...new Set([first, change[0], change.at(-1), second])].filter(
    Boolean,
  );
};

/** A short line from the edge of a dot to its name. */
function leader({ x, y, r, box, at }) {
  const to = {
    x: { start: box.x0 - 3, end: box.x1 + 3, middle: x }[at.anchor],
    y:
      at.anchor === "middle"
        ? box.y0 > y
          ? box.y0
          : box.y1
        : (box.y0 + box.y1) / 2,
  };
  const far = Math.hypot(to.x - x, to.y - y),
    from = (r + 2) / far;
  if (from >= 1) return "";
  return `M${x + (to.x - x) * from} ${y + (to.y - y) * from}L${to.x} ${to.y}`;
}

function Plot({ players, current, select }) {
  const [near, setNear] = useState(null);
  const narrow = window.innerWidth < 700;
  const [width, height, left, right, top, bottom] = narrow
    ? [380, 340, 44, 12, 12, 48]
    : [980, 398, 72, 14, 12, 58];
  const size = narrow ? 13 : 17;
  const range = (key) => {
    const v = players.map((p) => p[key]);
    return [Math.floor(Math.min(...v) - 0.5), Math.ceil(Math.max(...v) + 0.5)];
  };
  let [x0, x1] = range("projection"),
    [y0, y1] = range("net");
  // Each axis fits its own numbers, unless that would leave little of the line x = y.
  if (Math.min(x1, y1) - Math.max(x0, y0) < Math.max(x1 - x0, y1 - y0) / 2) {
    x0 = y0 = Math.min(x0, y0);
    x1 = y1 = Math.max(x1, y1);
  }
  const x = (v) => left + ((v - x0) * (width - left - right)) / (x1 - x0),
    y = (v) => top + ((y1 - v) * (height - top - bottom)) / (y1 - y0);
  const across = ticks(x0, x1, narrow ? 6 : 9),
    up = ticks(y0, y1, 8);
  const [from, to] = [Math.max(x0, y0), Math.min(x1, y1)]; // the part of x = y that shows
  const named = players.find((p) => p.id === near) ?? current;
  const radius = (p) => (p.id === current.id ? 9 : 4.5) * (narrow ? 0.8 : 1);
  const spot = (p) => ({
    key: p.id,
    name: p.name,
    x: x(p.projection),
    y: y(p.net),
    r: radius(p),
  });
  const dots = players.map(spot);
  const area = { x0: left, x1: width - right, y0: top, y1: height - bottom };
  const zones = [
    { x0: left, x1: left + size * 11, y0: top, y1: top + size * 1.8 },
    {
      x0: width - right - size * 7,
      x1: width - right,
      y0: height - bottom - size * 1.8,
      y1: height - bottom,
    },
  ];
  const main = placeLabels(
    named.projection == null ? [] : [spot(named)],
    dots,
    area,
    { size: size + 2, taken: zones, lead: size },
  );
  const others = placeLabels(
    notable(players)
      .filter((p) => p.id !== named.id)
      .map(spot),
    dots,
    area,
    { size, taken: [...zones, ...main.map((m) => m.box)], most: 2, lead: size },
  );
  return (
    <svg
      className="plot front"
      viewBox={`0 0 ${width} ${height}`}
      role="group"
      aria-label="Season impact against starting projection"
    >
      {up.at.map((t) => (
        <g key={t}>
          <path className="grid" d={`M${left} ${y(t)}H${width - right}`} />
          <path className="axis" d={`M${left - 6} ${y(t)}H${left}`} />
          <text x={left - 12} y={y(t) + size * 0.32} textAnchor="end">
            {signed(t, up.digits)}
          </text>
        </g>
      ))}
      {across.at.map((t) => (
        <g key={t}>
          <path className="grid" d={`M${x(t)} ${top}V${height - bottom}`} />
          <path className="axis" d={`M${x(t)} ${height - bottom}v6`} />
          <text x={x(t)} y={height - bottom + size + 9} textAnchor="middle">
            {signed(t, across.digits)}
          </text>
        </g>
      ))}
      <path
        className="axis"
        d={`M${left} ${top}V${height - bottom}H${width - right}`}
      />
      <path
        className="reference"
        d={`M${x(from)} ${y(from)}L${x(to)} ${y(to)}`}
      />
      <text
        transform={`translate(${size * 0.85} ${(height - bottom) / 2}) rotate(-90)`}
        textAnchor="middle"
      >
        Season impact
      </text>
      <text x={(width + left) / 2} y={height - 6} textAnchor="middle">
        Starting projection
      </text>
      <text className="zone" x={left + 10} y={top + size * 1.2}>
        Beating the projection
      </text>
      <text
        className="zone"
        x={width - right - 8}
        y={height - bottom - 10}
        textAnchor="end"
      >
        Falling short
      </text>
      {named.projection != null && (
        <ellipse
          className="halo"
          cx={x(named.projection)}
          cy={y(named.net)}
          rx={narrow ? 11 : 15}
          ry={narrow ? 11 : 15}
        />
      )}
      {[...players]
        .sort((a, b) => (a.id === current.id) - (b.id === current.id))
        .map((p) => (
          <circle
            key={p.id}
            role="button"
            tabIndex="0"
            aria-label={p.name}
            aria-pressed={current.id === p.id}
            cx={x(p.projection)}
            cy={y(p.net)}
            r={radius(p)}
            onPointerEnter={() => setNear(p.id)}
            onPointerLeave={() => setNear(null)}
            onFocus={() => setNear(p.id)}
            onBlur={() => setNear(null)}
            onClick={() => select(p.id)}
            onKeyDown={(e) => {
              if (["Enter", " "].includes(e.key)) {
                e.preventDefault();
                select(p.id);
              }
            }}
          />
        ))}
      {[...others, ...main].map((l) => (
        <g key={l.key}>
          <path className="leader" d={leader(l)} />
          <text
            className={l.key === named.id ? "name" : "outlier"}
            x={l.at.x}
            y={l.at.y}
            textAnchor={l.at.anchor}
          >
            {l.name}
          </text>
        </g>
      ))}
    </svg>
  );
}

/** The change in words, from the rounded number so that the two agree. */
function against(change) {
  if (change == null) return null;
  const v = Number(change.toFixed(1));
  if (v === 0) return "Level with projection";
  return `${signed(v)} ${v > 0 ? "above" : "below"} projection`;
}

const POSITIONS = { G: "Guard", F: "Forward", C: "Center" };
const position = (p) =>
  p.position
    ?.split("-")
    .map((k) => POSITIONS[k] ?? k)
    .join("-")
    .replace(/-./, (c) => c.toLowerCase());

function Spotlight({ p }) {
  return (
    <aside aria-live="polite">
      <Portrait team={p.team} />
      <h2>{p.name}</h2>
      <p className="who">
        {[p.team, position(p), p.type].filter(Boolean).join(" • ")}
      </p>
      <dl>
        {[
          ["Preseason projection", p.projection],
          ["Season impact", p.net],
        ].map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{signed(value)}</dd>
          </div>
        ))}
      </dl>
      {p.change != null && <p className="delta">{against(p.change)}</p>}
      <p className="note">
        {p.games} games. The true value is likely within ±
        {(1.96 * p.net_sd).toFixed(1)} of the estimate.
        {p.debut &&
          ` The projection is from ${shortDay(p.debut)}, before this player’s first game.`}
        {p.projection == null &&
          " No projection, because this player had no rating to start from."}
      </p>
      <a href={"/players/" + p.id}>View profile →</a>
    </aside>
  );
}

const rating = ([key, title]) => ({
  key,
  title,
  show: (p) => (key === "net" ? <b>{signed(p[key])}</b> : signed(p[key])),
});
const columns = [
  { key: "rank", title: "Rank", up: true },
  {
    key: "name",
    title: "Player",
    text: true,
    show: (p) => <button className="plain">{p.name}</button>,
  },
  { key: "team", title: "Team", text: true, show: (p) => p.team ?? "—" },
  ...[
    ["offense", "Offense"],
    ["defense", "Defense"],
    ["net", "Impact"],
    ["projection", "Projection"],
    ["change", "Change"],
  ].map(rating),
  {
    key: "war",
    title: "WAR",
    help: "Wins above a replacement player over 82 games, at today’s rating and expected playing time",
    show: (p) => (p.war == null ? "—" : signed(p.war)),
  },
  {
    key: "spark",
    title: "Last 30 days",
    fixed: true,
    show: (p) => <Spark values={p.spark} />,
  },
];
const FLOORS = [0, 100, 300];
const PAGE = 50;

/** The middle 95% range of these ratings. */
const typical = (players) =>
  (
    1.96 *
    players.map((p) => p.net_sd).sort((a, b) => a - b)[players.length >> 1]
  ).toFixed(1);

export function Players({ data }) {
  const edition = useContext(About);
  const [id, setId] = useState(null),
    [query, filter] = useState(""),
    [floor, setFloor] = useState(() =>
      FLOORS.findLast(
        (f) => data.players.filter((p) => p.minutes >= f).length >= 200 || !f,
      ),
    ),
    [spot, setSpot] = useState(""),
    [all, setAll] = useState(false),
    [sort, setSort] = useState({ key: "net", dir: -1 });
  const wanted = query.trim().toLowerCase();
  const ranked = data.players
    .filter((p) => p.minutes >= floor)
    .sort((a, b) => b.net - a.net)
    .map((p, i) => ({
      ...p,
      rank: i + 1,
      change: p.projection == null ? null : p.net - p.projection,
    }));
  const rows = sorted(
    ranked.filter(
      (p) =>
        (!spot || p.position?.split("-").includes(spot)) &&
        `${p.name} ${p.team} ${p.type}`.toLowerCase().includes(wanted),
    ),
    sort,
  );
  const plotted = rows.filter((p) => p.projection != null);
  const current = rows.find((p) => p.id === id) ?? rows[0];
  const place = rows.indexOf(current);
  const visible = all ? rows : rows.slice(0, Math.max(PAGE, place + 1));
  const reset = () => {
    filter("");
    setSpot("");
    setFloor(0);
  };
  return (
    <>
      <section className="story">
        <div>
          <small>
            Player impact <i>/</i> {edition.season.replace("-", "–")}
          </small>
          <h1>Who’s beating their projection?</h1>
          <p className="lede">
            Season impact versus preseason expectations, in points per 100
            possessions.
          </p>
          {plotted.length ? (
            <Card
              title="Season impact against starting projection"
              kind="estimate"
              range={`${plotted.length} players, points per 100 possessions. One player’s rating is typically within ±${typical(plotted)} (95% range). Projections are from the morning of opening night, or for ${plotted.filter((p) => p.debut).length} of them from before a later first game.`}
              data={plotted.map(
                ({ id, name, net, net_sd, projection, debut }) => ({
                  id,
                  name,
                  net,
                  net_sd,
                  projection,
                  projected_before: debut ?? "opening night",
                }),
              )}
            >
              <Plot players={plotted} current={current} select={setId} />
            </Card>
          ) : (
            current && (
              <p>None of these players had a rating before opening night.</p>
            )
          )}
        </div>
        {current && <Spotlight p={current} />}
      </section>
      <div className="heading">
        <h2>Player ratings</h2>
        <div className="controls">
          <input
            type="search"
            aria-label="Filter players"
            placeholder="Player, team or type"
            value={query}
            onChange={(e) => filter(e.target.value)}
          />
          <select
            aria-label="Position"
            value={spot}
            onChange={(e) => setSpot(e.target.value)}
          >
            <option value="">All positions</option>
            {Object.entries(POSITIONS).map(([key, name]) => (
              <option key={key} value={key}>
                {name}s
              </option>
            ))}
          </select>
          <select
            aria-label="Minutes played"
            value={floor}
            onChange={(e) => setFloor(Number(e.target.value))}
          >
            {FLOORS.map((f) => (
              <option key={f} value={f}>
                {f ? `${f}+ minutes` : "Any minutes"}
              </option>
            ))}
          </select>
        </div>
      </div>
      {!current ? (
        <p>
          No player matches. <button onClick={reset}>Show everyone</button>
        </p>
      ) : (
        <>
          <Table
            copy={{
              title: "JALEN player ratings",
              kind: "estimate",
              note: "WAR is projected wins above replacement over 82 games.",
            }}
            columns={columns}
            rows={visible}
            selected={current.id}
            select={setId}
            sort={sort}
            setSort={setSort}
          />
          {rows.length > visible.length && (
            <button className="more" onClick={() => setAll(true)}>
              Show all {rows.length} players
            </button>
          )}
          <p className="note">
            Players above the dashed line are doing better than JALEN expected
            before opening night; 0 is the average of all players it rates.
            Impact is offense plus defense: JALEN’s best estimate before today’s
            games. It weighs this season’s play against earlier seasons, so it
            moves slowly. The projection is the same estimate from the morning
            of opening night, or of the first game of a player who started
            later.
          </p>
          <p className="note">
            <b>Ratings are shown 14% closer to zero</b> than the model’s own. In
            eight past seasons the model’s ratings were further apart than
            teams’ results. Forecasts do not change.
          </p>
          <p className="note">
            <b>Impact is a rate and WAR is a count.</b> WAR turns the rating,
            the expected minutes and the expected share of games into wins above
            a replacement player over a full 82 games. That is a player rated
            −1.3, about what a team finds for minutes that nobody on its roster
            fills, and a point a game is worth about 2.5 wins. WAR is a forecast
            and not what a player has won so far; that is on the profile. A dash
            means that no playing time is expected.
          </p>
        </>
      )}
    </>
  );
}

export function Profile({ id, data }) {
  const edition = useContext(About);
  const p = data.players.find((q) => String(q.id) === id);
  if (!p) return <h1>No rating for this player</h1>;
  return (
    <>
      <small>
        {p.team ?? "—"} · {p.position} · JALEN profile
      </small>
      <h1>{p.name}</h1>
      <Load url={"/api/players/" + id}>
        {(d) => {
          const h = d.history;
          const column = (f) => h.map(f);
          return (
            <>
              <p className="copy">
                <Copy text={() => profile(p, d, edition)}>Copy for AI</Copy>
              </p>
              <p className="lede">
                {[
                  d.age && `${Math.round(d.age)} years old`,
                  d.height,
                  `${p.games} games`,
                  `${p.minutes.toLocaleString("en-US")} minutes this season`,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
              <dl className="tiles">
                {[
                  ["Season impact", p.net],
                  ["Offense", p.offense],
                  ["Defense", p.defense],
                  ["Projected WAR", p.war],
                  ["Preseason projection", p.projection],
                ].map(([label, value]) => (
                  <div key={label}>
                    <dt>{label}</dt>
                    <dd>{signed(value)}</dd>
                  </div>
                ))}
              </dl>
              {d.war && (
                <p className="note">
                  <b>Projected WAR</b> is wins above a replacement player over a
                  full 82 games, at today’s rating with{" "}
                  {Math.round(d.war.minutes)} minutes a game in{" "}
                  {percent(d.war.share)} of the games. The 80% range is{" "}
                  {signed(d.war.low)} to {signed(d.war.high)}, for doubt about
                  the rating only.
                </p>
              )}
              <h2>Impact this season</h2>
              <Card
                title={`${p.name}: rating by day`}
                kind="estimate"
                range="Points per 100 possessions, before each day’s games. The shaded band is the 95% range for impact."
                data={h}
              >
                <Lines
                  label={`${p.name}’s rating by day`}
                  days={column((r) => r.day)}
                  format={(v, digits) => signed(v, digits)}
                  reference={0}
                  series={[
                    {
                      key: "net",
                      name: "Impact",
                      className: "pick",
                      values: column((r) => r.net),
                      low: column((r) => r.net - 1.96 * r.net_sd),
                      high: column((r) => r.net + 1.96 * r.net_sd),
                    },
                    {
                      key: "offense",
                      name: "Offense",
                      className: "main",
                      values: column((r) => r.offense),
                    },
                    {
                      key: "defense",
                      name: "Defense",
                      className: "quiet",
                      values: column((r) => r.defense),
                    },
                  ]}
                />
              </Card>
              <p className="note">
                Points per 100 possessions, before each day’s games. The shaded
                band is the 95% range for impact.
                {p.debut &&
                  ` The projection is from ${shortDay(p.debut)}, before this player’s first game.`}
              </p>
              <Explained p={p} d={d} players={data.players} last={data.last} />
            </>
          );
        }}
      </Load>
      <p>
        <a href="/">← All players</a>
      </p>
    </>
  );
}
