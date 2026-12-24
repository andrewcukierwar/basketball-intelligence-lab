import React, { useContext, useState } from "react";
import { Edition, shortDay, signed, Table, useApi } from "./lib.jsx";
import { headline, ranked, SPANS } from "./sleeper.js";

const CLOSE = 1.5; // points between locking and waiting that are nearly a coin flip
const tipped = (g) =>
  g.tip
    ? new Date(g.tip).toLocaleString("en-US", {
        weekday: "short",
        hour: "numeric",
        minute: "2-digit",
        timeZone: "America/New_York",
      }) + " ET"
    : shortDay(g.day);
const one = (v) => (v == null ? "—" : v.toFixed(1));

function Who({ r }) {
  return (
    <>
      {r.player == null ? (
        r.name
      ) : (
        <a href={`/players/${r.player}`}>{r.name}</a>
      )}
      {r.tag && (
        <>
          {" "}
          <span className="tag">{r.tag === "DTD" ? "Day to day" : r.tag}</span>
        </>
      )}
    </>
  );
}

const named = (r) => r.name + (r.tag ? ` (${r.tag} now)` : "");

const SAYS = {
  locked: "Locked",
  playing: "Playing now",
  over: "No games left",
  ahead: "No score yet",
  unknown: "No projection",
};

function Advice({ r }) {
  if (r.advice !== "lock" && r.advice !== "wait")
    return (
      <span className="says">
        {r.advice === "ahead" && r.tag === "Out"
          ? "Sitting out"
          : SAYS[r.advice]}
      </span>
    );
  const close = Math.abs(r.edge) < CLOSE;
  return (
    <span
      className={`says ${r.advice}`}
      title={`Locking is ${signed(r.edge)} points against waiting`}
    >
      {r.advice === "lock" ? "Lock it in" : "Wait"}
      {close && <small> close call</small>}
    </span>
  );
}

const STARTERS = [
  { key: "name", title: "Player", text: true, show: (r) => <Who r={r} /> },
  {
    key: "advice",
    title: "Advice",
    text: true,
    show: (r) => <Advice r={r} />,
  },
  {
    key: "last",
    title: "Score",
    help: "The locked score, or the last game’s, which can still be locked",
    show: (r) => {
      const g = r.locked ?? r.last;
      return g?.points == null ? (
        "—"
      ) : (
        <span title={g.day ? `${shortDay(g.day)} ${g.opponent}` : undefined}>
          {g.points}
        </span>
      );
    },
  },
  {
    key: "waiting",
    title: "Waiting",
    help: "Expected points from the games left, with every lock chosen well",
    show: (r) => (r.locked || !r.left.length ? "—" : one(r.waiting)),
  },
  {
    key: "deadline",
    title: "Decide before",
    text: true,
    help: "The player’s next tip-off. After it the last score is gone.",
    show: (r) =>
      r.locked || !r.deadline
        ? "—"
        : `${tipped(r.deadline)}, ${r.deadline.opponent}`,
  },
  { key: "left", title: "Games left", show: (r) => r.left.length },
  { key: "slot", title: "Slot", text: true, show: (r) => r.where },
];
const BENCH = [
  { key: "name", title: "Player", text: true, show: (r) => <Who r={r} /> },
  {
    key: "positions",
    title: "Plays",
    text: true,
    show: (r) => r.positions.join(", "),
  },
  { key: "mean", title: "Per game", show: (r) => one(r.mean) },
  { key: "left", title: "Games left", show: (r) => r.left.length },
  { key: "waiting", title: "This week", show: (r) => one(r.waiting) },
  { key: "next", title: "Next week", show: (r) => one(r.next) },
  {
    key: "season",
    title: "Usual week",
    help: "An average week for the rest of the season, with games missed",
    show: (r) => one(r.season),
  },
];

function Pickups({ data }) {
  const { pickups } = data;
  const [span, setSpan] = useState("week"),
    [drop, setDrop] = useState("best"),
    [slot, setSlot] = useState(""),
    [all, setAll] = useState(false);
  const chosen = drop === "best" ? undefined : drop;
  const rows = ranked(pickups, span, chosen).filter(
    (p) => !slot || p.positions.includes(slot),
  );
  const leads = Object.keys(SPANS).map((k) => [k, ranked(pickups, k)[0]]);
  const gains = Object.entries(SPANS).map(([key, title]) => ({
    key,
    title,
    help: `Points a week that the pickup adds to your best lineup: ${title.toLowerCase()}`,
    show: (r) =>
      key === span ? <b>{signed(r.gain[key])}</b> : signed(r.gain[key]),
  }));
  return (
    <>
      <h2 id="pickups">Suggested pickups</h2>
      <div className="cards">
        {leads.map(([k, p]) => (
          <article key={k}>
            <p className="hint">{SPANS[k]}</p>
            {p && p.gain[k] > 0 ? (
              <>
                <h3>
                  {p.name}, {signed(p.gain[k])}
                </h3>
                <p>
                  {p.team}, {p.positions.join("/")}. {one(p.mean)} points a
                  game,{" "}
                  {k === "week"
                    ? `${p.left.length} left this week`
                    : `${p.next_games} next week`}
                  .{p.gain.drop && ` Drop ${p.gain.drop.name}.`}
                </p>
              </>
            ) : (
              <h3>Nobody beats your lineup</h3>
            )}
          </article>
        ))}
      </div>
      <div className="bar">
        <label>
          Best for{" "}
          <select value={span} onChange={(e) => setSpan(e.target.value)}>
            {Object.entries(SPANS).map(([k, name]) => (
              <option key={k} value={k}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Drop{" "}
          <select value={drop} onChange={(e) => setDrop(e.target.value)}>
            <option value="best">whoever costs least</option>
            {pickups.room && <option value="">nobody</option>}
            {pickups.drops.map((d) => (
              <option key={d.sid} value={d.sid}>
                {d.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Position{" "}
          <select value={slot} onChange={(e) => setSlot(e.target.value)}>
            <option value="">all</option>
            {["PG", "SG", "SF", "PF", "C"].map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
        </label>
      </div>
      {rows.length ? (
        <Table
          columns={[
            {
              key: "name",
              title: "Player",
              text: true,
              show: (r) => <Who r={r} />,
            },
            ...gains,
            { key: "team", title: "Team", text: true, show: (r) => r.team },
            {
              key: "positions",
              title: "Plays",
              text: true,
              show: (r) => r.positions.join(", "),
            },
            { key: "mean", title: "Per game", show: (r) => one(r.mean) },
            {
              key: "left",
              title: "Games",
              help: "Games left this week, and games next week",
              show: (r) => `${r.left.length} + ${r.next_games}`,
            },
            {
              key: "drop",
              title: "Drop",
              text: true,
              show: (r) => r.gain.drop?.name ?? "nobody",
            },
            {
              key: "added",
              title: "Added",
              help: "Sleeper leagues that added the player in the last day; empty below the top 100",
              show: (r) => (r.added ? r.added.toLocaleString("en-US") : ""),
            },
          ]}
          rows={rows.slice(0, all ? undefined : 12)}
        />
      ) : (
        <p>Nobody fits.</p>
      )}
      {rows.length > 12 && !all && (
        <button onClick={() => setAll(true)}>Show all {rows.length}</button>
      )}
      <p className="note">
        The three columns are points a week added to your <b>best lineup</b>,
        after the drop. A pickup who would sit on your bench adds nothing. This
        week counts only games still to come. The automatic drop never costs
        your average week more than a point, but it does not count the safety of
        a deep bench. Sleeper does not say here who is on waivers.
      </p>
    </>
  );
}

function Choose({ league = "", username = "" }) {
  return (
    <form className="bar" action="/research/sleeper">
      <label>
        League id{" "}
        <input
          name="league"
          defaultValue={league}
          inputMode="numeric"
          pattern="[0-9]+"
          required
        />
      </label>
      <label>
        Sleeper name <input name="username" defaultValue={username} required />
      </label>
      <button>Open</button>
    </form>
  );
}

function Week({ data }) {
  const { you, opponent: foe } = data;
  const squad = data.squad.map((r) => ({
    ...r,
    id: r.sid,
    player: r.id,
    where: data.slots[r.slot],
  }));
  const starters = squad.filter((r) => r.slot != null);
  const bench = squad.filter((r) => r.slot == null);
  return (
    <>
      <small>
        Research / Sleeper / {data.league}, week {data.week}
      </small>
      <h1>{headline(data)}</h1>
      <p className="lede">
        You are on course for {one(you.expected)} points
        {foe && `, ${foe.name} for ${one(foe.expected)}`}. You have locked{" "}
        {you.locks} of {you.starters} starters
        {foe && data.knows_locks && `, ${foe.name} ${foe.locks}`}.
      </p>
      {!data.knows_locks && (
        <p className="notice" role="note">
          <b>Locks are unknown.</b> Sleeper shows them only to a member whose
          key is on this computer. Check in the app what you already locked.
        </p>
      )}
      <h2>Lock in or wait</h2>
      <Table columns={STARTERS} rows={starters} />
      {data.moves.map((m) => (
        <p className="notice" role="note" key="move">
          <b>
            Start {m.in.map(named).join(" and ")}
            {m.out.length > 0 &&
              ` instead of ${m.out.map(named).join(" and ")}`}
            .
          </b>{" "}
          Worth {signed(m.gain)} points this week, if Sleeper still lets you
          change the slot.
        </p>
      ))}
      <Pickups data={data} />
      <h2>Your bench</h2>
      <Table columns={BENCH} rows={bench} />
      <details>
        <summary>How the advice works</summary>
        <p>
          One game a week counts for each starter. <b>Waiting</b> is what the
          games left should bring if you lock well later: JALEN’s stat lines in
          your league’s scoring, how widely single games scatter, and the chance
          that the player sits out. When the last score beats it, lock.
        </p>
        <p>
          Tested on every week of 2023–24 to 2025–26 with projections from that
          Monday, a player in a ten-team league averaged 33.3 points a week with
          this rule, 33.1 when locking anything above the player’s average, 25.2
          without ever locking, and 36.9 with perfect hindsight. So the big gain
          is in locking at all; the finer rule adds little.
        </p>
        <p>
          A player tagged Out misses the next game. Day to day counts as an even
          chance, which is our guess. The advice aims for the most points, not
          for the best chance against this week’s opponent.
          {data.unscored.length > 0 &&
            ` Your league also scores ${data.unscored.join(", ")}, which is not projected.`}
        </p>
      </details>
      <p className="note">
        Read from Sleeper at{" "}
        {new Date(data.checked).toLocaleTimeString("en-US", {
          hour: "numeric",
          minute: "2-digit",
          timeZone: "America/New_York",
        })}{" "}
        ET. Projections use games through {shortDay(data.through)}. This page
        never changes anything in Sleeper.
        {data.budget != null &&
          ` You have $${data.budget} left for waivers.`}{" "}
        <button onClick={() => location.reload()}>Check again</button>
      </p>
      <details>
        <summary>Another league</summary>
        <Choose />
      </details>
    </>
  );
}

export function Sleeper() {
  const asked = new URLSearchParams(location.search),
    q = new URLSearchParams();
  for (const k of ["league", "username"])
    if (asked.get(k)) q.set(k, asked.get(k));
  const edition = useContext(Edition);
  if (edition) q.set("edition", edition);
  const { data, error } = useApi(`/api/sleeper?${q}`);
  if (data) return <Week data={data} />;
  if (!error) return <p>Asking Sleeper…</p>;
  return (
    <>
      <small>Research / Sleeper</small>
      <h1>Your Sleeper league</h1>
      <p role="alert">{error}</p>
      <Choose
        league={asked.get("league") ?? ""}
        username={asked.get("username") ?? ""}
      />
    </>
  );
}
