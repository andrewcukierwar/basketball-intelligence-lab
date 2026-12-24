import React, { useContext, useEffect, useState } from "react";
import {
  Edition,
  Load,
  percent,
  shortDay,
  signed,
  sorted,
  Table,
} from "./lib.jsx";
import { odds } from "./season.jsx";

const clock = (seconds) =>
  seconds < 60
    ? `${seconds.toFixed(1)}s`
    : `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
const period = (n) => (n <= 4 ? `Q${n}` : n === 5 ? "OT" : `${n - 4}OT`);

/** The game clock after this many seconds of play. */
function moment(played) {
  if (played < 2880) {
    const n = Math.floor(played / 720);
    if (n > 0 && played === n * 720) return `End of ${period(n)}`;
    return `${period(n + 1)} ${clock(720 - (played - n * 720))}`;
  }
  const extra = played - 2880;
  if (extra === 0) return "End of Q4";
  const n = Math.ceil(extra / 300);
  return extra % 300 === 0
    ? `End of ${period(n + 4)}`
    : `${period(n + 4)} ${clock(n * 300 - extra)}`;
}

/** The home team's win chance through a game. */
function Chance({ points, home, away, over, small }) {
  const [at, setAt] = useState(null);
  const narrow = small || window.innerWidth < 700;
  const width = narrow ? 380 : 900,
    height = 260,
    left = 44,
    right = 14,
    top = 14,
    bottom = 26;
  const last = points.length - 1,
    // A correction can shorten the game under the pointer.
    shown = Math.min(at ?? last, last);
  const end = Math.max(2880, points[last][0]);
  const x = (t) => left + (t * (width - left - right)) / end,
    y = (p) => top + (1 - p) * (height - top - bottom);
  // Quarters, then overtimes
  const breaks = [0, 720, 1440, 2160];
  for (let t = 2880; t < end; t += 300) breaks.push(t);
  const done = over && shown === last;
  const [played, us, them, win, margin, total] = points[shown];
  return (
    <figure>
      <svg
        className="chart"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`${home}’s chance to win against ${away}, through the game`}
        onPointerMove={(e) => {
          const box = e.currentTarget.getBoundingClientRect();
          const t =
            ((((e.clientX - box.left) / box.width) * width - left) /
              (width - left - right)) *
            end;
          let near = 0;
          points.forEach((p, i) => {
            if (Math.abs(p[0] - t) < Math.abs(points[near][0] - t)) near = i;
          });
          setAt(near);
        }}
        onPointerLeave={() => setAt(null)}
      >
        {[0, 0.25, 0.5, 0.75, 1].map((p) => (
          <g key={p}>
            <path
              className={p === 0.5 ? "reference" : "grid"}
              d={`M${left} ${y(p)}H${width - right}`}
            />
            <text x={left - 7} y={y(p) + 4} textAnchor="end">
              {percent(p)}
            </text>
          </g>
        ))}
        {breaks.map((t, i) => (
          <g key={t}>
            {t > 0 && <path className="grid" d={`M${x(t)} ${y(1)}V${y(0)}`} />}
            <text
              x={x(t + (i < 4 ? 360 : 150))}
              y={height - 7}
              textAnchor="middle"
            >
              {period(i + 1)}
            </text>
          </g>
        ))}
        <polyline
          className="line main"
          points={points.map((p) => `${x(p[0])},${y(p[3])}`).join(" ")}
        />
        {at != null && (
          <path className="reference" d={`M${x(played)} ${y(1)}V${y(0)}`} />
        )}
      </svg>
      <figcaption>
        <b>{done ? "Final" : moment(played)}</b>
        <span>
          {home} <b>{us}</b>, {away} <b>{them}</b>
        </span>
        {!done && (
          <>
            <span className="main">
              {home} to win <b>{odds(win)}</b>
            </span>
            <span>
              Expected at the end: {home} {signed(margin)}, {Math.round(total)}{" "}
              points in all
            </span>
          </>
        )}
      </figcaption>
    </figure>
  );
}

const ago = (seconds) =>
  seconds < 90
    ? `${Math.max(0, seconds)} seconds`
    : seconds < 5400
      ? `${Math.round(seconds / 60)} minutes`
      : `${Math.round(seconds / 3600)} hours`;

const STATUS = {
  live: () => "Live",
  final: () => "Final",
  quiet: (n) =>
    `No new play for ${ago(n.quiet)}: a long stoppage, or the feed is stuck`,
  delayed: (n) => `Out of date: no news for ${ago(n.age)}`,
  held: () =>
    "Paused: the feed does not add up. This is the last state that did",
  lost: () => "Out of date: this page cannot reach BILL",
};

function Now({ g, lost }) {
  const n = g.now;
  const status = lost && !n.over ? "lost" : n.status;
  const trusted = ["live", "final"].includes(status);
  const free = ["home", "away"].filter((s) => n.bonus[s]).map((s) => g[s]);
  return (
    <article>
      <h3>
        {g.away} at {g.home}
      </h3>
      <p className={trusted ? "" : "warn"} role="status">
        {STATUS[status](n)}
      </p>
      <p className="score">
        {g.away} {n.away}, {g.home} {n.home}
        {!n.over &&
          (n.left > 0
            ? ` · ${period(n.period)} ${clock(n.left)}`
            : ` · End of ${period(n.period)}`)}
      </p>
      {!n.over && (
        <>
          <p>
            <b>
              {g.home} {odds(n.win)}
            </b>{" "}
            to win. Expected final margin {signed(n.margin)} (
            {signed(n.margin_low, 0)} to {signed(n.margin_high, 0)}), total{" "}
            {Math.round(n.total)} ({Math.round(n.total_low)} to{" "}
            {Math.round(n.total_high)}).
          </p>
          {n.left > 0 && (
            <p className="note">
              {n.ball && `Probably ${g[n.ball]} ball. `}
              {free.length > 0 &&
                `A foul on ${free.join(" or ")} now means free throws.`}
            </p>
          )}
        </>
      )}
      {n.points.length > 1 && (
        <Chance
          points={n.points}
          home={g.home}
          away={g.away}
          over={n.over}
          small
        />
      )}
    </article>
  );
}

const span = (r, k, digits = 0) =>
  `${signed(r[k + "_low"], digits)} to ${signed(r[k + "_high"], digits)}`;
const whole = (r) =>
  `${Math.round(r.total_low)} to ${Math.round(r.total_high)}`;

function Before({ games }) {
  const part = (key, title) => [
    {
      key: key + "margin",
      title: title + " margin",
      show: (g) => (
        <>
          {signed(g[key].margin)} <em>{span(g[key], "margin")}</em>
        </>
      ),
    },
    {
      key: key + "total",
      title: "Points",
      show: (g) => (
        <>
          {Math.round(g[key].total)} <em>{whole(g[key])}</em>
        </>
      ),
    },
    {
      key: key + "lead",
      title: "Home ahead",
      show: (g) => percent(g[key].lead),
    },
  ];
  return (
    <Table
      columns={[
        {
          key: "id",
          title: "Game",
          text: true,
          show: (g) => (
            <a href={"/forecasts/" + g.id}>
              {g.away} at {g.home}
            </a>
          ),
        },
        ...part("first_quarter", "1st quarter"),
        ...part("first_half", "1st half"),
        {
          key: "clutch",
          title: "Close finish",
          help: "At most 5 points apart at some time in the last five minutes or in overtime",
          show: (g) => percent(g.clutch.chance),
        },
        {
          key: "winner",
          title: "Home wins it",
          help: "The home team’s chance to win if the finish is close",
          show: (g) => percent(g.clutch.win),
        },
      ]}
      rows={games}
    />
  );
}

const ORDERS = {
  date: ["Newest", -1],
  low: ["Biggest comebacks", 1],
  swings: ["Most back and forth", -1],
};

function Replays({ data }) {
  const [order, setOrder] = useState("date"),
    [team, setTeam] = useState(""),
    [picked, pick] = useState(data.replays[0].id),
    [all, setAll] = useState(false);
  const rows = sorted(
    data.replays.filter((r) => !team || r.home === team || r.away === team),
    { key: order, dir: ORDERS[order][1] },
  );
  const shown = rows.find((r) => r.id === picked) ?? rows[0];
  const teams = [...new Set(data.replays.flatMap((r) => [r.home, r.away]))];
  return (
    <>
      <div className="bar controls">
        <label>
          Show first{" "}
          <select value={order} onChange={(e) => setOrder(e.target.value)}>
            {Object.entries(ORDERS).map(([k, [name]]) => (
              <option key={k} value={k}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Team{" "}
          <select value={team} onChange={(e) => setTeam(e.target.value)}>
            <option value="">All</option>
            {teams.sort().map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
        </label>
      </div>
      <h3>
        {shown.away} {shown.away_points} at {shown.home} {shown.home_points},{" "}
        {shortDay(shown.date)}
      </h3>
      <Load key={shown.id} url={"/api/inplay/" + shown.id}>
        {(d) => (
          <Chance points={d.points} home={shown.home} away={shown.away} over />
        )}
      </Load>
      <Table
        selected={shown.id}
        select={pick}
        columns={[
          {
            key: "date",
            title: "Date",
            text: true,
            show: (r) => (
              <button className="more" onClick={() => pick(r.id)}>
                {shortDay(r.date)}
              </button>
            ),
          },
          {
            key: "game",
            title: "Game",
            text: true,
            show: (r) =>
              `${r.away} ${r.away_points} at ${r.home} ${r.home_points}`,
          },
          {
            key: "low",
            title: "Winner’s lowest chance",
            show: (r) => odds(r.low),
          },
          {
            key: "swings",
            title: "Movement",
            help: "All changes of the win chance added up. 1 is a move from 0% to 100%.",
            show: (r) => r.swings.toFixed(1),
          },
        ]}
        rows={all ? rows : rows.slice(0, 8)}
      />
      {rows.length > 8 && (
        <button className="more" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${rows.length}`}
        </button>
      )}
    </>
  );
}

const EVERY = 10_000,
  WAITING = 60_000;

export function InPlay() {
  const id = useContext(Edition);
  const [{ data, error }, set] = useState({});
  useEffect(() => {
    let current = true,
      timer;
    const ask = () =>
      fetch("/api/inplay" + (id ? `?edition=${id}` : ""), {
        signal: AbortSignal.timeout(EVERY),
      })
        .then(async (r) => {
          if (!r.ok) {
            const why = await r.json().catch(() => ({}));
            throw Error(why.detail ?? "The BILL API did not answer.");
          }
          const body = await r.json().catch(() => {
            throw Error("The BILL API sent half an answer.");
          });
          // A game can start at any time, and a final score can still be corrected.
          const going = body.games.some((g) => g.now && !g.now.over);
          if (!current) return;
          set({ data: body });
          timer = setTimeout(ask, going ? EVERY : WAITING);
        })
        .catch((e) => {
          if (!current) return;
          set((old) => ({ ...old, error: e.message }));
          timer = setTimeout(ask, EVERY);
        });
    ask();
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [id]);
  if (!data) return error ? <p role="alert">{error}</p> : <p>Loading…</p>;
  const now = data.games.filter((g) => g.now),
    check = data.check;
  return (
    <>
      <small>Research / During the game</small>
      <h1>Who is winning, really?</h1>
      <p className="lede">
        The chance to win after every play, from the forecast before the game,
        the score, the clock, who has the ball and team fouls.
      </p>
      {error && (
        <p role="alert">
          {error} What you see is from before that, and may be old.
        </p>
      )}
      {now.length > 0 && (
        <>
          <h2>Now</h2>
          <div className="cards wide">
            {now.map((g) => (
              <Now key={g.id} g={g} lost={Boolean(error)} />
            ))}
          </div>
        </>
      )}
      <h2>Before today’s games</h2>
      <Before games={data.games} />
      <p className="note">
        Margins are for the home team. The ranges held about 80% of real results
        in past seasons and this one. A finish is close if the teams are within
        5 points in the last five minutes. That chance hardly differs between
        games, and this season one number for all games would have done as well.{" "}
        {!now.length &&
          (data.watching
            ? "Games appear here when they start."
            : "No live feed is connected now, so nothing here moves during a game.")}
      </p>
      {data.games
        .filter((g) => g.unread)
        .map((g) => (
          <p key={g.id} className="warn">
            The live file of {g.away} at {g.home} cannot be read.
          </p>
        ))}
      <h2>This season’s games</h2>
      {data.replays.length ? (
        <Replays data={data} />
      ) : (
        <p>No finished games yet.</p>
      )}
      {data.replays.length < data.played && (
        <p className="note">
          {data.replays.length} of {data.played} finished games. The rest lack
          complete play-by-play or a forecast from before the game.
        </p>
      )}
      {check.parts.length > 0 && (
        <>
          <h2>Can the chances be trusted?</h2>
          <p>
            These are replays, not forecasts saved during the games. Learned
            from {data.seasons[0]}–{(data.seasons[0] + 1) % 100} to{" "}
            {data.seasons[1]}–{(data.seasons[1] + 1) % 100}, and checked once a
            minute on this season’s games.
          </p>
          <div className="split">
            <Table
              columns={[
                { key: "id", title: "When BILL said", text: true },
                {
                  key: "forecast",
                  title: "On average",
                  show: (r) => percent(r.forecast),
                },
                {
                  key: "happened",
                  title: "Home team won",
                  show: (r) => percent(r.happened),
                },
              ]}
              rows={check.groups.map((g) => {
                const low = Math.min(Math.floor(g.forecast * 10), 9) * 10;
                return { ...g, id: `${low}–${low + 10}%` };
              })}
            />
            <Table
              columns={[
                { key: "id", title: "Part of the game", text: true },
                {
                  key: "log_loss",
                  title: "Log loss",
                  help: "Lower is better. Always saying 50% scores 0.693.",
                  show: (r) => r.log_loss.toFixed(3),
                },
                {
                  key: "brier",
                  title: "Brier",
                  help: "Lower is better. Always saying 50% scores 0.250.",
                  show: (r) => r.brier.toFixed(3),
                },
              ]}
              rows={check.parts.map((p) => ({ ...p, id: p.part }))}
            />
          </div>
          <p className="note">
            In close finishes, the range for the final margin is too narrow,
            because the game may go to overtime.
          </p>
        </>
      )}
    </>
  );
}
