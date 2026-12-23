import React, { useContext, useState } from "react";
import { Lines, Spark, ticks } from "./charts.jsx";
import { Card } from "./card.jsx";
import { Explained } from "./profile.jsx";
import { profile } from "./ai.js";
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

function Plot({ players, current, select }) {
  const [near, setNear] = useState(null);
  const size = 440,
    left = 42,
    bottom = 40,
    top = 10;
  const values = players.flatMap((p) => [p.projection, p.net]);
  const low = Math.floor(Math.min(...values) - 0.5),
    high = Math.ceil(Math.max(...values) + 0.5);
  const x = (v) => left + ((v - low) * (size - left - 10)) / (high - low),
    y = (v) => top + ((high - v) * (size - top - bottom)) / (high - low);
  const scale = ticks(low, high, 8);
  const named = players.find((p) => p.id === near) ?? current;
  return (
    <svg
      className="plot"
      viewBox={`0 0 ${size} ${size}`}
      role="group"
      aria-label="Season impact against preseason projection"
    >
      {scale.at.map((t) => (
        <g key={t}>
          <path
            className="grid"
            d={`M${left} ${y(t)}H${size - 10}M${x(t)} ${top}V${size - bottom}`}
          />
          <text x={left - 6} y={y(t) + 4} textAnchor="end">
            {signed(t, scale.digits)}
          </text>
          <text x={x(t)} y={size - bottom + 15} textAnchor="middle">
            {signed(t, scale.digits)}
          </text>
        </g>
      ))}
      <path
        className="reference"
        d={`M${x(low)} ${y(low)}L${x(high)} ${y(high)}`}
      />
      <text
        transform={`translate(11 ${(size - bottom) / 2}) rotate(-90)`}
        textAnchor="middle"
      >
        Season impact
      </text>
      <text x={(size + left) / 2} y={size - 6} textAnchor="middle">
        Preseason projection
      </text>
      <text className="zone" x={left + 8} y={top + 16}>
        Beating the projection
      </text>
      <text
        className="zone"
        x={size - 18}
        y={size - bottom - 10}
        textAnchor="end"
      >
        Falling short
      </text>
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
            r={current.id === p.id ? 7 : 4}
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
      {named.projection != null && (
        <text
          className="name"
          x={
            x(named.projection) + (x(named.projection) > size * 0.6 ? -11 : 11)
          }
          y={y(named.net) - 7}
          textAnchor={x(named.projection) > size * 0.6 ? "end" : "start"}
        >
          {named.name}
        </text>
      )}
    </svg>
  );
}

function Spotlight({ p }) {
  return (
    <aside aria-live="polite">
      <small>
        {p.team ?? "—"} · {p.position} · {p.games} games
      </small>
      <h2>{p.name}</h2>
      {[
        ["Preseason projection", signed(p.projection)],
        ["Season impact", signed(p.net)],
        ["Change", signed(p.change)],
      ].map(([label, value]) => (
        <div key={label}>
          {label}
          <strong>{value}</strong>
        </div>
      ))}
      <p className="note">
        Offense {signed(p.offense)}, defense {signed(p.defense)}. The true value
        is likely within ±{(1.96 * p.net_sd).toFixed(1)} of the estimate.
        {p.debut &&
          ` The projection is from ${shortDay(p.debut)}, before this player’s first game.`}
        {p.projection == null &&
          " No projection, because this player had no rating to start from."}
      </p>
      <a href={"/players/" + p.id}>View profile →</a>
    </aside>
  );
}

const rating = ([key, title]) => ({ key, title, show: (p) => signed(p[key]) });
const columns = [
  { key: "rank", title: "Rank", up: true },
  {
    key: "name",
    title: "Player",
    text: true,
    show: (p) => <button className="plain">{p.name}</button>,
  },
  { key: "team", title: "Team", text: true, show: (p) => p.team ?? "—" },
  { key: "type", title: "Type", text: true, show: (p) => p.type ?? "—" },
  { key: "minutes", title: "Min" },
  ...[
    ["offense", "Offense"],
    ["defense", "Defense"],
    ["net", "Impact"],
  ].map(rating),
  {
    key: "war",
    title: "WAR",
    help: "Wins above a replacement player over 82 games, at today’s rating and expected playing time",
    show: (p) => (p.war == null ? "—" : signed(p.war)),
  },
  ...[
    ["projection", "Projection"],
    ["change", "Change"],
  ].map(rating),
  {
    key: "spark",
    title: "30 days",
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
  const [id, setId] = useState(null),
    [query, filter] = useState(""),
    [floor, setFloor] = useState(() =>
      FLOORS.findLast(
        (f) => data.players.filter((p) => p.minutes >= f).length >= 200 || !f,
      ),
    ),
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
    ranked.filter((p) =>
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
    setFloor(0);
  };
  return (
    <>
      <small>JALEN · Player ratings</small>
      <h1>Who’s beating their projection?</h1>
      <p className="lede">
        Players above the dashed line are doing better than JALEN expected
        before opening night. Points per 100 possessions; 0 is the average of
        all players JALEN rates.
      </p>
      <div className="bar controls">
        <input
          type="search"
          aria-label="Filter players"
          placeholder="Player, team or type"
          value={query}
          onChange={(e) => filter(e.target.value)}
        />
        <label>
          Minutes played{" "}
          <select
            value={floor}
            onChange={(e) => setFloor(Number(e.target.value))}
          >
            {FLOORS.map((f) => (
              <option key={f} value={f}>
                {f ? `${f}+` : "Any"}
              </option>
            ))}
          </select>
        </label>
      </div>
      {!current ? (
        <p>
          No player matches. <button onClick={reset}>Show everyone</button>
        </p>
      ) : (
        <>
          <section className="linked">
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
              <p>None of these players had a rating before opening night.</p>
            )}
            <Spotlight p={current} />
          </section>
          <h2>Player ratings</h2>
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
            Impact is offense plus defense: JALEN’s best estimate before today’s
            games. It weighs this season’s play against earlier seasons, so it
            moves slowly. The projection is the same estimate from the morning
            of opening night, or of the first game of a player who started
            later.
          </p>
          <p className="note">
            <b>Impact is a rate and WAR is a count.</b> WAR turns the rating,
            the expected minutes and the expected share of games into wins above
            a replacement player over a full 82 games. That is a player rated
            −1.5, about what a team finds for minutes that nobody on its roster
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
