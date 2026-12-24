import React, { useContext, useState } from "react";
import { Edition, Load, percent, Table, useApi } from "./lib.jsx";

const STATS = {
  pts: "points",
  reb: "rebounds",
  ast: "assists",
  fg3m: "threes",
  stl: "steals",
  blk: "blocks",
  tov: "turnovers",
  pf: "fouls",
  pra: "points + rebounds + assists",
  pr: "points + rebounds",
  pa: "points + assists",
  stocks: "steals + blocks",
  fantasy: "fantasy points",
};
const MOST = 5;

export function useQuestion(url, parts) {
  const id = useContext(Edition);
  const query = new URLSearchParams(parts);
  if (id) query.set("edition", id);
  return useApi(`${url}?${query}`);
}

function Leg({ leg, players, change, remove, sides }) {
  const pick = (who) => {
    if (who === "total") change({ who, over: leg.over, at: 225 });
    else {
      const stat = leg.stat ?? "pts";
      const p = players.find((x) => x.id === Number(who));
      change({ ...leg, who, stat, at: Math.max(1, Math.round(p[stat].p50)) });
    }
  };
  const p = players.find((x) => String(x.id) === leg.who);
  return (
    <li className="leg">
      <select
        aria-label="Who"
        value={leg.who}
        onChange={(e) => pick(e.target.value)}
      >
        {["away", "home"].map((side) => (
          <optgroup key={side} label={sides[side]}>
            {players
              .filter((x) => x.side === side)
              .map((x) => (
                <option key={x.id} value={x.id}>
                  {x.name}
                </option>
              ))}
          </optgroup>
        ))}
        <option value="total">Both teams together</option>
      </select>
      <select
        aria-label="More or fewer"
        value={leg.over ? "over" : "under"}
        onChange={(e) => change({ ...leg, over: e.target.value === "over" })}
      >
        <option value="over">at least</option>
        <option value="under">fewer than</option>
      </select>
      <input
        aria-label="Number"
        type="number"
        min="1"
        step={leg.stat === "fantasy" ? "0.5" : "1"}
        value={leg.at}
        onChange={(e) => change({ ...leg, at: e.target.value })}
      />
      {p ? (
        <select
          aria-label="Stat"
          value={leg.stat}
          onChange={(e) =>
            change({
              ...leg,
              stat: e.target.value,
              at: Math.max(1, Math.round(p[e.target.value].p50)),
            })
          }
        >
          {Object.entries(STATS).map(([key, name]) => (
            <option key={key} value={key}>
              {name}
            </option>
          ))}
        </select>
      ) : (
        <span>points</span>
      )}
      <button onClick={remove} aria-label="Remove">
        ×
      </button>
    </li>
  );
}

function Answer({ game, legs }) {
  const { data, error } = useQuestion(
    `/api/props/${game}/chance`,
    legs.map((l) => [
      "leg",
      [
        l.who,
        ...(l.who === "total" ? [] : [l.stat]),
        l.over ? "over" : "under",
        l.at || 0,
      ].join(":"),
    ]),
  );
  if (error) return <p role="alert">No answer: {error}.</p>;
  if (!data) return <p className="answer">Counting…</p>;
  const fine = (v) =>
    v > 0 && v < 0.1 ? `${(100 * v).toFixed(1)}%` : percent(v);
  return (
    <div className="answer" aria-live="polite">
      <p>
        <strong className="big">{fine(data.all)}</strong>{" "}
        {legs.length > 1 ? "chance that all of these happen" : "chance"}
      </p>
      {legs.length > 1 && (
        <p>
          One by one: {data.each.map(fine).join(", ")}.
          {Math.abs(data.unrelated - data.all) >= 0.0005 &&
            ` If they had nothing to do with each other, it would be ${fine(data.unrelated)}.`}
        </p>
      )}
    </div>
  );
}

function Stack({ game, players, sides }) {
  const best = [...players].sort((a, b) => b.fantasy.mean - a.fantasy.mean);
  const [picked, setPicked] = useState([best[0].id, best[1].id]);
  const { data, error } = useQuestion(
    `/api/props/${game}/stack`,
    picked.map((p) => ["player", p]),
  );
  const names = picked.map((i) => players.find((p) => p.id === i).name);
  return (
    <>
      <h2>Fantasy nights together</h2>
      <div className="bar controls">
        {[0, 1, 2].map((slot) => (
          <select
            key={slot}
            aria-label={`Fantasy player ${slot + 1}`}
            value={picked[slot] ?? ""}
            onChange={(e) => {
              const next = [...picked];
              if (e.target.value) next[slot] = Number(e.target.value);
              else next.splice(slot, 1);
              setPicked(next);
            }}
          >
            {slot === 2 && <option value="">No third player</option>}
            {best
              .filter((p) => p.id === picked[slot] || !picked.includes(p.id))
              .map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({sides[p.side]})
                </option>
              ))}
          </select>
        ))}
      </div>
      {error ? (
        <p role="alert">No answer: {error}.</p>
      ) : (
        data && (
          <Table
            columns={[
              { key: "id", title: names.join(" + "), text: true },
              { key: "p10", title: "Bad night" },
              { key: "p50", title: "Middle" },
              { key: "p90", title: "Good night" },
              { key: "p95", title: "Great night" },
            ].map((c) =>
              c.text ? c : { ...c, show: (r) => r[c.key].toFixed(1) },
            )}
            rows={[{ id: "Together", ...data }]}
          />
        )
      )}
      <p className="note">
        DraftKings scoring, if all of them play, with each player’s night on its
        own. One night in ten is below the first column, one in ten above “good”
        and one in twenty above “great”.
      </p>
    </>
  );
}

function Game({ held }) {
  const sides = { home: held.home, away: held.away };
  const players = [...held.players].sort((a, b) => b.pts.mean - a.pts.mean);
  const median = (p, stat) => Math.max(1, Math.round(p[stat].p50));
  const start = (p, stat) => ({
    who: String(p.id),
    stat,
    over: true,
    at: median(p, stat),
  });
  const [legs, setLegs] = useState([
    start(players[0], "pts"),
    start(players[0], "ast"),
  ]);
  const [side, setSide] = useState("away");
  const set = (i, leg) => setLegs(legs.map((l, j) => (j === i ? leg : l)));
  const add = (leg) => legs.length < MOST && setLegs([...legs, leg]);
  const next = players.find((p) => !legs.some((l) => l.who === String(p.id)));
  return (
    <>
      <ul className="plainlist legs">
        {legs.map((leg, i) => (
          <Leg
            key={i}
            leg={leg}
            players={players}
            sides={sides}
            change={(l) => set(i, l)}
            remove={() => setLegs(legs.filter((_, j) => j !== i))}
          />
        ))}
      </ul>
      {legs.length < MOST && next && (
        <button className="more" onClick={() => add(start(next, "pts"))}>
          Add another
        </button>
      )}
      {legs.length > 0 && <Answer game={held.id} legs={legs} />}
      <p className="note">
        Counted in {held.draws.toLocaleString("en-US")} simulated games, among
        those in which the player plays. One player’s stats are counted
        together, and so are a player and the game’s total points. Different
        players are treated as unrelated: linking them did no better in past
        seasons. We asked 2.2 million such questions about past games. In every
        group of 1,000 or more similar chances from the last three seasons, the
        forecast was within three points of what happened, counting “at least”
        and “fewer than” together. A single stat with a chance under 3% or over
        97% was not tested, so it is refused. The chance of reaching a low
        number of points + rebounds + assists was about three points too high.
      </p>
      <h2>Everyone’s range</h2>
      <div className="bar">
        <div role="group" aria-label="Team">
          {["away", "home"].map((s) => (
            <button
              key={s}
              aria-pressed={side === s}
              onClick={() => setSide(s)}
            >
              {sides[s]}
            </button>
          ))}
        </div>
      </div>
      <Table
        columns={[
          {
            key: "name",
            title: "Player",
            text: true,
            show: (p) =>
              p.linked ? <a href={"/players/" + p.id}>{p.name}</a> : p.name,
          },
          { key: "minutes", title: "Min", show: (p) => p.minutes.toFixed(0) },
          ...[
            ["pts", "Points"],
            ["reb", "Rebounds"],
            ["ast", "Assists"],
            ["fg3m", "Threes"],
            ["pra", "P+R+A"],
            ["fantasy", "Fantasy"],
          ].map(([key, title]) => ({
            key,
            title,
            show: (p) => (
              <button
                className="plain"
                title={`Ask about ${p.name}’s ${STATS[key]}`}
                onClick={() => add(start(p, key))}
              >
                {p[key].mean.toFixed(1)}{" "}
                <em>
                  {p[key].p10.toFixed(0)}–{p[key].p90.toFixed(0)}
                </em>
              </button>
            ),
          })),
        ]}
        rows={players
          .filter((p) => p.side === side)
          .sort((a, b) => b.minutes - a.minutes)}
      />
      <p className="note">
        Average if the player plays, and the range for about eight games in ten.
        Click a number to add it to the question. These come from the simulator,
        so they can differ by a fraction from the forecast page.
      </p>
      <Stack game={held.id} players={players} sides={sides} />
    </>
  );
}

export function Props({ data }) {
  const [game, setGame] = useState(
    new URLSearchParams(location.search).get("game") ?? data.games[0]?.id,
  );
  return (
    <>
      <small>Research / Player chances</small>
      <h1>How likely is that line?</h1>
      <p className="lede">
        Pick stats for players in one game. BILL counts how often they happen,
        alone and together. No betting data is used.
      </p>
      {data.games.length ? (
        <>
          <div className="bar controls">
            <label>
              Game{" "}
              <select value={game} onChange={(e) => setGame(e.target.value)}>
                {data.games.map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.away} at {g.home}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <Load key={game} url={"/api/props/" + game}>
            {(held) => <Game held={held} />}
          </Load>
        </>
      ) : (
        <p>No games today.</p>
      )}
    </>
  );
}
