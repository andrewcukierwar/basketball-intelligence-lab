import React, { useMemo, useState } from "react";
import {
  CATEGORIES,
  line,
  nineCategory,
  PAST_SPANS,
  POINTS,
  pointsLeague,
  SPANS as NOW_SPANS,
} from "./fantasy.js";
import { seasonName, signed, Table, to, YEAR } from "./lib.jsx";

const ROSTER = 13;
const SPANS = YEAR ? PAST_SPANS : NOW_SPANS;

function Alerts({ alerts }) {
  if (!alerts.length)
    return (
      <p>No rotation player is listed out in a game with an injury report.</p>
    );
  const gone = (a) =>
    a.out.map((p) => `${p.name} (${p.minutes.toFixed(0)} min)`).join(", ");
  const quiet = alerts.filter((a) => !a.gains.length);
  return (
    <>
      <div className="cards">
        {alerts
          .filter((a) => a.gains.length)
          .map((a) => (
            <article key={a.team}>
              <h3>
                <a href={"/forecasts/" + a.game_id}>{a.team}</a>
              </h3>
              <p className="hint">Out: {gone(a)}</p>
              <table className="openings">
                <thead>
                  <tr>
                    <th className="text">Player</th>
                    {["Min", "Pts", "Reb", "Ast"].map((n) => (
                      <th key={n}>+{n}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {a.gains.slice(0, 5).map((p) => (
                    <tr key={p.id}>
                      <td className="text">{p.name}</td>
                      <td title={`To ${p.minutes.toFixed(0)} minutes`}>
                        {signed(p.more)}
                      </td>
                      {[
                        p.extra && p.extra.pts + p.role.pts,
                        p.extra && p.extra.reb,
                        p.extra && p.extra.ast + p.role.ast,
                      ].map((v, i) => (
                        <td key={i}>{signed(v)}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </article>
          ))}
      </div>
      {quiet.length > 0 && (
        <details>
          <summary>
            {quiet.length} {quiet.length === 1 ? "team" : "teams"} with someone
            out but no clear gain
          </summary>
          <ul className="plainlist">
            {quiet.map((a) => (
              <li key={a.team}>
                <a href={"/forecasts/" + a.game_id}>{a.team}</a>, out: {gone(a)}
              </li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
}

export function Fantasy({ data }) {
  const [span, setSpan] = useState("season"),
    [format, setFormat] = useState("nine"),
    [teams, setTeams] = useState(12),
    [weights, setWeights] = useState({}),
    [points, setPoints] = useState(POINTS),
    [query, filter] = useState(""),
    [all, setAll] = useState(false);
  const ranked = useMemo(() => {
    const lines = data.players.flatMap((p) => {
      const l = line(p, span);
      return l ? [{ ...l, id: p.id, p }] : [];
    });
    return (
      format === "nine"
        ? nineCategory(lines, teams * ROSTER, weights)
        : pointsLeague(lines, points)
    ).map((r, i) => ({ ...r, rank: i + 1 }));
  }, [data, span, format, teams, weights, points]);
  const wanted = query.trim().toLowerCase();
  const found = ranked.filter((r) =>
    `${r.p.name} ${r.p.team} ${r.p.position}`.toLowerCase().includes(wanted),
  );
  const digits = span === "season" ? 0 : 1;
  const cell = (key) => (r) => {
    const text =
      key === "fg" || key === "ft"
        ? ((100 * r[key + "m"]) / (r[key + "a"] || 1)).toFixed(1)
        : r[key].toFixed(digits);
    if (format !== "nine") return text;
    const z = r.z[key];
    return (
      <span
        className={"heat" + (weights[key] === 0 ? " punt" : "")}
        style={{
          "--heat": `${Math.min(60, Math.abs(z) * 20)}%`,
          "--tone": z > 0 ? "var(--blue)" : "var(--pick)",
        }}
        title={`${signed(z, 2)} against the average rostered player`}
      >
        {text}
      </span>
    );
  };
  return (
    <>
      <small>Research / Fantasy</small>
      <h1>
        {YEAR
          ? `Who helped fantasy teams most in ${seasonName(YEAR)}?`
          : "Who helps your team most?"}
      </h1>
      <p className="lede">
        {YEAR
          ? "What players really did in the regular season. Nothing here is a forecast."
          : "Expected stats from each player’s current skill, minutes and chance of playing, not season averages carried forward."}
      </p>
      {!YEAR && (
        <>
          <h2>Today’s openings</h2>
          <Alerts alerts={data.alerts} />
          <p className="note">
            Minutes in brackets are per team game over the last 10. Extra
            minutes compare with the same game if the rotation players who are
            out were playing. Extra stats are the extra minutes at the player’s
            usual rate, plus the shots and passes that absent teammates leave
            behind. The table below uses a second minutes model, so its minutes
            for today can differ. Someone who has been out for weeks still
            counts while the last 10 games include them.
          </p>
        </>
      )}
      <h2>Player values</h2>
      <div className="bar controls">
        <label>
          Stats for{" "}
          <select value={span} onChange={(e) => setSpan(e.target.value)}>
            {Object.entries(SPANS).map(([k, name]) => (
              <option key={k} value={k}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label>
          League{" "}
          <select value={format} onChange={(e) => setFormat(e.target.value)}>
            <option value="nine">Nine categories</option>
            <option value="points">Points</option>
          </select>
        </label>
        {format === "nine" && (
          <label>
            Teams{" "}
            <select
              value={teams}
              onChange={(e) => setTeams(Number(e.target.value))}
            >
              {[8, 10, 12, 14, 16].map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>
        )}
        <input
          type="search"
          aria-label="Filter players"
          placeholder="Player, team or position"
          value={query}
          onChange={(e) => filter(e.target.value)}
        />
      </div>
      <fieldset>
        <legend>
          {format === "nine"
            ? "How much each category counts"
            : "Points for each stat"}
        </legend>
        {CATEGORIES.filter(([k]) => format === "nine" || k in POINTS).map(
          ([k, name]) => (
            <label key={k}>
              {name}
              {format === "nine" ? (
                <select
                  aria-label={name}
                  value={weights[k] ?? 1}
                  onChange={(e) =>
                    setWeights({ ...weights, [k]: Number(e.target.value) })
                  }
                >
                  <option value="0">Punt</option>
                  <option value="0.5">Half</option>
                  <option value="1">Full</option>
                  <option value="1.5">Extra</option>
                </select>
              ) : (
                <input
                  aria-label={name}
                  type="number"
                  step="0.1"
                  value={points[k]}
                  onChange={(e) =>
                    setPoints({ ...points, [k]: e.target.value })
                  }
                />
              )}
            </label>
          ),
        )}
      </fieldset>
      {found.length ? (
        <Table
          copy={{
            title: YEAR
              ? `Fantasy rankings, ${seasonName(YEAR)}`
              : "Fantasy rankings from JALEN and DARKO+",
            kind: YEAR ? "hindsight" : "estimate",
            note: `${SPANS[span]}. ${
              format === "nine"
                ? `Nine categories, ${teams} teams; value is in standard deviations. Weights`
                : "Points league. Points for each stat"
            }: ${CATEGORIES.filter(([k]) => format === "nine" || k in POINTS)
              .map(
                ([k, name]) =>
                  `${name} ${format === "nine" ? (weights[k] ?? 1) : points[k]}`,
              )
              .join(", ")}.`,
          }}
          columns={[
            { key: "rank", title: "Rank" },
            {
              key: "name",
              title: "Player",
              text: true,
              show: (r) => <a href={to("/players/" + r.id)}>{r.p.name}</a>,
            },
            { key: "team", title: "Team", text: true, show: (r) => r.p.team },
            {
              key: "value",
              title: "Value",
              show: (r) => <b>{r.value.toFixed(format === "nine" ? 2 : 1)}</b>,
            },
            {
              key: "games",
              title: "Games",
              show: (r) => r.games.toFixed(span === "season" ? 0 : 1),
            },
            { key: "minutes", title: "Min", show: (r) => r.minutes.toFixed(1) },
            ...CATEGORIES.map(([key, , title]) => ({
              key,
              title,
              show: cell(key),
            })),
          ]}
          rows={all ? found : found.slice(0, 50)}
        />
      ) : (
        <p>No player matches.</p>
      )}
      {!all && found.length > 50 && (
        <button className="more" onClick={() => setAll(true)}>
          Show all {found.length} players
        </button>
      )}
      <p className="note">
        Nine-category value adds up how far a player is from the average
        rostered player in each category, in standard deviations ({ROSTER}{" "}
        players a team). Blue helps, orange hurts. FG% and FT% count by volume.
        “Punt” leaves a category out.
      </p>
      {YEAR ? (
        <p className="note">Players under 12 minutes a game are left out.</p>
      ) : (
        <p className="note">
          In 2023–24 to 2025–26 the typical (root-mean-square) error of
          rest-of-season totals was 15% to 27% smaller than with season
          averages, depending on the stat. It is still large: about 11 games
          played and 174 points. Players under 12 minutes a game, and anyone who
          has not played this season, are left out.
        </p>
      )}
    </>
  );
}
