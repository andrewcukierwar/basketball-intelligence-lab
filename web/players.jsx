import React, { useContext, useEffect, useRef, useState } from "react";
import { Lines, Spark, ticks } from "./charts.jsx";
import { Card } from "./card.jsx";
import { Explained } from "./profile.jsx";
import { profile } from "./ai.js";
import { placeLabels } from "./labels.js";
import { Drawing } from "./emblem.jsx";
import { Drawn, Stories } from "./front.jsx";
import { bestOf, finish, lead, standing } from "./stories.js";
import { PastStories } from "./past.jsx";
import {
  About,
  Copy,
  Load,
  percent,
  perGame,
  seasonName,
  shortDay,
  signed,
  sorted,
  Table,
  to,
  YEAR,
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

/** The player under the pointer or the keyboard focus, in a small card by the dot. */
function Hint({ p, x, y }) {
  return (
    <div
      className={`hint-card ${x > 0.6 ? "left" : ""} ${y > 0.6 ? "above" : ""}`}
      style={{ left: `${100 * x}%`, top: `${100 * y}%` }}
      data-no-card=""
      aria-hidden="true"
    >
      <b>{p.name}</b>
      <span>{[p.team, position(p)].filter(Boolean).join(", ")}</span>
      <p>
        {signed(p.projection)} <i>→</i> <strong>{signed(p.net)}</strong>
      </p>
      <span>{against(p.change)}</span>
    </div>
  );
}

function Plot({ players, current, select }) {
  const [near, setNear] = useState(null);
  const svg = useRef(null);
  // Every dot starts on the dashed line, at its projection, and moves to today's rating.
  const [risen, rise] = useState(false);
  useEffect(() => {
    const frame = requestAnimationFrame(() => rise(true));
    return () => cancelAnimationFrame(frame);
  }, []);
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
  const named = current;
  const hovered = players.find((p) => p.id === near);
  const radius = (p) => (p.id === current.id ? 9 : 4.5) * (narrow ? 0.8 : 1);
  const up0 = (p) => y(risen ? p.net : Math.max(y0, p.projection));
  const spot = (p) => ({
    key: p.id,
    name: p.name,
    x: x(p.projection),
    y: y(p.net),
    r: radius(p),
  });
  const dots = players.map(spot);
  /** The player whose dot is nearest to the pointer, within reach of a finger. */
  const nearest = (e) => {
    const box = svg.current.getBoundingClientRect();
    const scale = width / box.width;
    const [px, py] = [
      (e.clientX - box.left) * scale,
      (e.clientY - box.top) * scale,
    ];
    const far = (d) => Math.hypot(d.x - px, d.y - py);
    const best = dots.reduce((a, b) => (a && far(a) <= far(b) ? a : b), null);
    return best && far(best) < 22 * scale ? best.key : null;
  };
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
    <div className="plotted">
      <svg
        ref={svg}
        className="plot front"
        onPointerMove={(e) => e.pointerType === "mouse" && setNear(nearest(e))}
        onPointerLeave={() => setNear(null)}
        onClick={(e) => {
          const id =
            nearest(e) ?? (e.target.dataset.id && Number(e.target.dataset.id));
          if (id != null) select(id);
        }}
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
          {YEAR ? "Impact at the end" : "Season impact"}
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
        {players.map((p) => (
          <circle
            key={p.id}
            data-id={p.id}
            role="button"
            tabIndex="0"
            aria-label={p.name}
            aria-pressed={current.id === p.id}
            className={near === p.id ? "near" : undefined}
            cx={x(p.projection)}
            cy={up0(p)}
            r={narrow ? 3.6 : 4.5}
            onFocus={(e) => e.target.matches(":focus-visible") && setNear(p.id)}
            onBlur={() => setNear(null)}
            onKeyDown={(e) => {
              if (["Enter", " "].includes(e.key)) {
                e.preventDefault();
                select(p.id);
              }
            }}
          />
        ))}
        {named.projection != null &&
          ["halo", "marker"].map((part) => (
            <ellipse
              key={part}
              className={part}
              cx={x(named.projection)}
              cy={up0(named)}
              rx={(part === "halo" ? 15 : 9) * (narrow ? 0.8 : 1)}
              ry={(part === "halo" ? 15 : 9) * (narrow ? 0.8 : 1)}
            />
          ))}
        {[...others, ...main].map((l) => (
          <g key={`${l.key} ${l.at.x} ${l.at.y}`} className="label">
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
      {hovered && (
        <Hint
          p={hovered}
          x={x(hovered.projection) / width}
          y={y(hovered.net) / height}
        />
      )}
    </div>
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
      <Drawn p={p} />
      <h2>{p.name}</h2>
      <p className="who">
        {[p.team, position(p), p.type].filter(Boolean).join(" • ")}
      </p>
      <dl className="shift">
        {[
          ["Projected", p.projection],
          [YEAR ? "At the end" : "Now", p.net],
        ].map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{signed(value)}</dd>
          </div>
        ))}
      </dl>
      {p.change != null && <p className="delta">{against(p.change)}</p>}
      <p className="note">
        {p.games} games. The true value {YEAR ? "was" : "is"} likely within ±
        {(1.96 * p.net_sd).toFixed(1)} of the estimate.
        {p.debut &&
          ` The projection is from ${shortDay(p.debut)}, before this player’s first game.`}
        {p.projection == null &&
          " No projection, because this player had no rating to start from."}
      </p>
      <a href={to("/players/" + p.id)}>View profile →</a>
    </aside>
  );
}

/** A rating with a short bar from zero, on one scale for the whole table. */
function Meter({ value, low, high }) {
  const at = (v) => (100 * (v - low)) / (high - low);
  return (
    <span className="meter">
      <i aria-hidden="true" style={{ "--zero": `${at(0)}%` }}>
        <u
          className={value < 0 ? "minus" : "plus"}
          style={{
            left: `${at(Math.min(0, value))}%`,
            width: `${Math.abs(at(value) - at(0))}%`,
          }}
        />
      </i>
      <b>{signed(value)}</b>
    </span>
  );
}

const rating = ([key, title]) => ({
  key,
  title,
  show: (p) => signed(p[key]),
});
/** What the three ratings count. Rows hold both, as `net` and `net_game`. */
const UNITS = {
  _game: "per game",
  "": "per 100 possessions",
};
const SIDES = ["offense", "defense", "net"];
const inGames = (p) =>
  Object.fromEntries(SIDES.map((k) => [`${k}_game`, perGame(p[k], p)]));
const columnsFor = (unit, [low, high]) => [
  { key: "rank", title: "Rank", up: true },
  {
    key: "name",
    title: "Player",
    text: true,
    show: (p) => <button className="plain">{p.name}</button>,
  },
  { key: "team", title: "Team", text: true, show: (p) => p.team ?? "—" },
  ...["Offense", "Defense", "Impact"].map((title, i) => {
    const key = SIDES[i] + unit;
    return {
      ...rating([key, title]),
      help: `Points ${UNITS[unit]} against an average player`,
      ...(title === "Impact" && {
        show: (p) =>
          p[key] == null ? "—" : <Meter value={p[key]} low={low} high={high} />,
      }),
    };
  }),
  unit
    ? {
        ...rating(["net", "Per 100"]),
        help: "Impact per 100 possessions: how good a player is on the court, whatever the minutes",
      }
    : {
        ...rating(["net_game", "Per game"]),
        help: "Impact per game: the rating times the possessions a player usually plays",
      },
  {
    ...rating(["projection", "Projection"]),
    help: "Impact per 100 possessions expected before opening night",
  },
  {
    ...rating(["change", "Change"]),
    help: "Impact per 100 possessions against that projection",
  },
  {
    key: "war",
    title: "WAR",
    help: YEAR
      ? "Wins above a replacement player in the possessions really played, at the season’s last rating"
      : "Wins above a replacement player over 82 games, at today’s rating and expected playing time",
    show: (p) => (p.war == null ? "—" : signed(p.war)),
  },
  {
    key: "spark",
    title: YEAR ? "Opening night to end" : "Last 30 days",
    fixed: true,
    show: (p) => <Spark values={p.spark} />,
  },
];
const PAST_WAR =
  "Ratings are from the season's end. WAR is wins above replacement in the possessions really played.";
const NOW_WAR = "WAR is projected wins above replacement over 82 games.";
const FLOORS = YEAR ? [0, 500, 1000, 1500] : [0, 100, 300];
const PAGE = 50;

/** The middle 95% range of these ratings. */
const typical = (players) =>
  (
    1.96 *
    players.map((p) => p.net_sd).sort((a, b) => a - b)[players.length >> 1]
  ).toFixed(1);

function Notes() {
  return (
    <>
      <p className="note">
        Players above the dashed line are doing better than JALEN expected
        before opening night; 0 is the average of all players it rates. Impact
        is offense plus defense: JALEN’s best estimate before today’s games. It
        weighs this season’s play against earlier seasons, so it moves slowly.
        The projection is the same estimate from the morning of opening night,
        or of the first game of a player who started later.
      </p>
      <Scale />
      <PerGame />
      <p className="note">
        <b>WAR counts a season.</b> It turns the rating, the expected minutes
        and the expected share of games into wins above a replacement player
        over a full 82 games. That is a player rated −1.3, about what a team
        finds for minutes that nobody on its roster fills, and a point a game is
        worth about 2.5 wins. WAR is a forecast and not what a player has won so
        far; that is on the profile. A dash means that no playing time is
        expected.
      </p>
    </>
  );
}

function PerGame() {
  return (
    <p className="note">
      <b>The table ranks by impact per game.</b> That is the rating per 100
      possessions times the possessions in the player’s average game, so a
      reserve who is excellent for 20 minutes stands behind a star who does it
      for 35. Per 100 says who is best while on the court. Games missed count in
      neither; WAR has those.
    </p>
  );
}

function Scale() {
  return (
    <p className="note">
      <b>Ratings are shown closer to zero</b> than the model’s own: offense by
      7% and defense by 15%. In eight past seasons the model’s ratings were
      further apart than teams’ results, most of all on defense. Forecasts do
      not change.
    </p>
  );
}

function PastNotes({ day }) {
  return (
    <>
      <p className="note">
        Players above the dashed line ended the season better than JALEN
        expected before opening night; 0 is the average of all players it rated.
        Impact is offense plus defense: JALEN’s best estimate on the morning of{" "}
        {shortDay(day)}, the last day of the regular season. It weighs that
        season most but also knows the seasons before, and nothing after. A
        player who had no rating on opening night, such as a rookie, has no
        projection.
      </p>
      <Scale />
      <PerGame />
      <p className="note">
        <b>WAR counts a season.</b> It turns the last rating and the possessions
        a player really played into wins above a replacement player, who is
        rated −1.3. So a great player who missed half the season has a high
        impact and a modest WAR. Playoff games are not counted. Teams have
        today’s abbreviations, and a player who changed teams is listed with the
        last one.
      </p>
    </>
  );
}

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
    [unit, setUnit] = useState("_game"),
    [sort, setSort] = useState({ key: "net_game", dir: -1 });
  const wanted = query.trim().toLowerCase();
  const ranked = data.players
    .filter((p) => p.minutes >= floor)
    .map((p) => ({ ...p, ...inGames(p) }))
    .sort(
      (a, b) =>
        (b["net" + unit] ?? -99) - (a["net" + unit] ?? -99) || b.net - a.net,
    )
    .map((p, i) => ({
      ...p,
      rank: i + 1,
      change: p.projection == null ? null : p.net - p.projection,
    }));
  // The lead does not follow the filters below it; it is the day's.
  const [regular] = useState(floor);
  const regulars = data.players.filter((p) => p.minutes >= regular);
  const story = YEAR
    ? bestOf(regulars, seasonName(YEAR))
    : lead(data.players, regulars, edition.day);
  const about = data.players.find((p) => p.id === story?.id);
  const rows = sorted(
    ranked.filter(
      (p) =>
        (!spot || p.position?.split("-").includes(spot)) &&
        `${p.name} ${p.team} ${p.type}`.toLowerCase().includes(wanted),
    ),
    sort,
  );
  const plotted = rows.filter((p) => p.projection != null);
  const current = rows.find((p) => p.id === (id ?? story?.id)) ?? rows[0];
  const place = rows.indexOf(current);
  const nets = ranked.map((p) => p["net" + unit] ?? 0);
  /** The same column stays sorted, in the other unit. */
  const count = (next) => {
    const side = SIDES.find((k) => k + unit === sort.key);
    if (side) setSort({ ...sort, key: side + next });
    setUnit(next);
  };
  const columns = columnsFor(unit, [
    Math.min(0, ...nets),
    Math.max(1, ...nets),
  ]);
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
            {YEAR
              ? `${seasonName(YEAR)} regular season`
              : new Date(edition.day + "T12:00:00Z").toLocaleDateString(
                  "en-US",
                  {
                    weekday: "long",
                    month: "long",
                    day: "numeric",
                    timeZone: "UTC",
                  },
                )}
          </small>
          <h1>{story?.headline ?? "Who’s beating their projection?"}</h1>
          {about && (
            <p className="lede">
              {(YEAR ? finish : standing)(about)}
              {regular > 0 &&
                ` Counts players with ${regular.toLocaleString("en-US")}+ minutes.`}
            </p>
          )}
          {plotted.length ? (
            <Card
              title={`${YEAR ? `${seasonName(YEAR)}: impact at the end` : "Season impact"} against starting projection`}
              kind="estimate"
              range={`${plotted.length} players, points per 100 possessions. One player’s rating is typically within ±${typical(plotted)} (95% range). Projections are from the morning of opening night${YEAR ? "" : `, or for ${plotted.filter((p) => p.debut).length} of them from before a later first game`}.`}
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
      {YEAR ? (
        <PastStories players={data.players} />
      ) : (
        <Stories players={data.players} />
      )}
      <div className="heading">
        <h2>{YEAR ? `${seasonName(YEAR)} ratings` : "Player ratings"}</h2>
        <div className="controls">
          <span>
            Show{" "}
            <select
              aria-label="Position"
              value={spot}
              onChange={(e) => setSpot(e.target.value)}
            >
              <option value="">all positions</option>
              {Object.entries(POSITIONS).map(([key, name]) => (
                <option key={key} value={key}>
                  {name.toLowerCase()}s
                </option>
              ))}
            </select>{" "}
            with{" "}
            <select
              aria-label="Minutes played"
              value={floor}
              onChange={(e) => setFloor(Number(e.target.value))}
            >
              {FLOORS.map((f) => (
                <option key={f} value={f}>
                  {f ? `${f.toLocaleString("en-US")}+ minutes` : "any minutes"}
                </option>
              ))}
            </select>
            ,{" "}
            <select
              aria-label="Count"
              value={unit}
              onChange={(e) => count(e.target.value)}
            >
              {Object.entries(UNITS).map(([key, name]) => (
                <option key={key} value={key}>
                  {name}
                </option>
              ))}
            </select>
          </span>
          <input
            type="search"
            aria-label="Filter players"
            placeholder="Player, team or type"
            value={query}
            onChange={(e) => filter(e.target.value)}
          />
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
              title: `JALEN player ratings${YEAR ? `, ${seasonName(YEAR)}` : ""}`,
              kind: "estimate",
              note: `Offense, defense and impact are points ${UNITS[unit]}; projection and change are per 100 possessions. ${YEAR ? PAST_WAR : NOW_WAR}`,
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
          {YEAR ? <PastNotes day={data.day} /> : <Notes />}
        </>
      )}
    </>
  );
}

export function Profile({ id, data }) {
  const edition = useContext(About);
  const p = data.players.find((q) => String(q.id) === id);
  if (!p)
    return (
      <>
        <h1>No rating for this player{YEAR && ` in ${seasonName(YEAR)}`}</h1>
        {YEAR && (
          <p>
            <a href={"/players/" + id}>Look in this season</a> or choose another
            one above.
          </p>
        )}
      </>
    );
  return (
    <>
      <Load url={"/api/players/" + id}>
        {(d) => {
          const h = d.history;
          const column = (f) => h.map(f);
          return (
            <>
              <div className="hero">
                <div>
                  <small>
                    {[p.team ?? "—", position(p), YEAR && seasonName(YEAR)]
                      .filter(Boolean)
                      .join(" · ")}
                  </small>
                  <h1>{p.name}</h1>
                  <p className="lede">
                    {[
                      d.age && `${Math.round(d.age)} years old`,
                      d.height,
                      `${p.games} games`,
                      `${p.minutes.toLocaleString("en-US")} minutes${YEAR ? "" : " this season"}`,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </p>
                  <dl className="tiles">
                    {[
                      [YEAR ? "Impact at the end" : "Season impact", p.net],
                      ["Offense", p.offense],
                      ["Defense", p.defense],
                      ["Impact per game", perGame(p.net, p)],
                      [YEAR ? "WAR" : "Projected WAR", p.war],
                      ["Preseason projection", p.projection],
                    ].map(([label, value]) => (
                      <div key={label}>
                        <dt>{label}</dt>
                        <dd>{signed(value)}</dd>
                      </div>
                    ))}
                  </dl>
                  {!YEAR && (
                    <p className="copy">
                      <Copy text={() => profile(p, d, edition)}>
                        Copy for AI
                      </Copy>
                    </p>
                  )}
                </div>
                <Drawing name={p.name} team={p.team} skills={d.skills} />
              </div>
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
              <h2>
                {YEAR ? `Impact in ${seasonName(YEAR)}` : "Impact this season"}
              </h2>
              <Card
                title={`${p.name}: rating by day${YEAR ? `, ${seasonName(YEAR)}` : ""}`}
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
        <a href={to("/")}>← All players</a>
      </p>
    </>
  );
}
