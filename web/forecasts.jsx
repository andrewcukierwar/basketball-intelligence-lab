import React, { useContext, useMemo, useState } from "react";
import { game, games } from "./ai.js";
import { Card } from "./card.jsx";
import {
  About,
  Copy,
  Edition,
  percent,
  signed,
  Table,
  useApi,
} from "./lib.jsx";

const clock = (iso) =>
  new Date(iso).toLocaleTimeString("en-US", {
    hour: "numeric",
    minute: "2-digit",
    timeZone: "America/New_York",
  }) + " ET";
const STATUS = {
  none: "Not listed",
  available: "Available",
  probable: "Probable",
  questionable: "Questionable",
  doubtful: "Doubtful",
  out: "Out",
};
/** "NYK by 3.5" */
export const edge = (g, margin = g.margin) =>
  Math.abs(margin) < 0.05
    ? "Even"
    : `${margin > 0 ? g.home : g.away} by ${Math.abs(margin).toFixed(1)}`;

function Chance({ g, chance = g.chance }) {
  return (
    <div
      className="chance"
      role="img"
      aria-label={`${g.away} ${percent(1 - chance)}, ${g.home} ${percent(chance)} to win`}
    >
      <span style={{ flexGrow: 1 - chance }}>
        {g.away} {percent(1 - chance)}
      </span>
      <span style={{ flexGrow: chance }}>
        {g.home} {percent(chance)}
      </span>
    </div>
  );
}

export const MADE = {
  before: "",
  after: " · Made after tip-off",
  unproven: " · Made by hand, so not proven to be from before tip-off",
};

const PROVEN = {
  before: "Forecast made before tip-off.",
  after: "REPLAY: made after tip-off, from information dated before it.",
  unproven: "Made by hand, so not proven to be from before tip-off.",
};
const gameDay = (iso) =>
  new Date(iso).toLocaleDateString("en-US", {
    dateStyle: "medium",
    timeZone: "America/New_York",
  });

function reportLine(g) {
  const missing = [
    [g.away, g.report.away_in],
    [g.home, g.report.home_in],
  ].flatMap(([team, sent]) => (sent ? [] : [team]));
  if (!g.report.published) return "No injury report for this game yet.";
  return (
    `Uses the injury report of ${clock(g.report.published)}.` +
    (missing.length
      ? ` ${missing.join(" and ")} had not reported; the forecast assumes usual minutes.`
      : "") +
    (g.report.current ? "" : " Newer reports may change this.")
  );
}

export function Forecasts({ data }) {
  const edition = useContext(About);
  return (
    <>
      <small>JALEN / Forecasts</small>
      <h1>Today’s games</h1>
      <p className="lede">
        What JALEN expects before tip-off, from player ratings, projected
        minutes and the injury report. No betting data is used.
      </p>
      <div className="cards">
        {data.games.map((g) => (
          <article key={g.id}>
            <small>
              {clock(g.tip)}
              {MADE[g.made]}
            </small>
            <h2>
              <a href={"/forecasts/" + g.id}>
                {g.away} {g.neutral ? "vs" : "at"} {g.home}
              </a>
            </h2>
            <Chance g={g} />
            <p>
              <b>{edge(g)}</b> · {g.away} {g.away_points.toFixed(0)}, {g.home}{" "}
              {g.home_points.toFixed(0)} · Total {g.total.toFixed(1)}
            </p>
            <p className="note">
              {reportLine(g)} <a href={"/forecasts/" + g.id}>What if…</a>
            </p>
          </article>
        ))}
      </div>
      <p className="copy">
        <Copy text={() => games(data, edition)}>Copy for AI</Copy>
      </p>
    </>
  );
}

function Range({ name, row, format }) {
  return (
    <tr>
      <td className="text">{name}</td>
      <td>{format(row.p10)}</td>
      <td>{format(row.p25)}</td>
      <td>
        <b>{format(row.p50)}</b>
      </td>
      <td>{format(row.p75)}</td>
      <td>{format(row.p90)}</td>
    </tr>
  );
}

function Squad({ g, side, squad, changes, change, before, after }) {
  const minutes = (made, p) => made?.[side].minutes[p.id] ?? 0;
  const rows = [...squad].sort(
    (a, b) => minutes(before, b) - minutes(before, a),
  );
  return (
    <div>
      <h3>{g[side]}</h3>
      <div className="scroll" tabIndex="0" role="region" aria-label={g[side]}>
        <table className="squad">
          <thead>
            <tr>
              <th className="text">Player</th>
              <th>Minutes</th>
              <th className="text">Status</th>
              <th>Limit</th>
              <th>Impact</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((p) => {
              const mine = changes[p.id] ?? {};
              const was = minutes(before, p),
                now = minutes(after, p);
              return (
                <tr
                  key={p.id}
                  className={changes[p.id] ? "selected" : undefined}
                >
                  <td className="text">{p.name ?? "Unknown"}</td>
                  <td>
                    {now.toFixed(1)}
                    {Math.abs(now - was) >= 0.05 && (
                      <em> {signed(now - was)}</em>
                    )}
                  </td>
                  <td className="text">
                    <select
                      aria-label={`Status of ${p.name}`}
                      value={mine.status ?? p.status}
                      onChange={(e) =>
                        change(p, {
                          ...mine,
                          status:
                            e.target.value === p.status
                              ? undefined
                              : e.target.value,
                        })
                      }
                    >
                      {Object.entries(STATUS).map(([key, label]) => (
                        <option key={key} value={key}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td>
                    <input
                      type="number"
                      min="0"
                      max="48"
                      aria-label={`Minute limit of ${p.name}`}
                      placeholder="—"
                      value={mine.cap ?? ""}
                      onChange={(e) =>
                        change(p, {
                          ...mine,
                          cap:
                            e.target.value === ""
                              ? undefined
                              : Math.min(48, Math.max(0, +e.target.value)),
                        })
                      }
                    />
                  </td>
                  <td>{signed(p.offense + p.defense)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function WhatIf({ g }) {
  const edition = useContext(Edition);
  const [changes, setChanges] = useState({});
  const change = (p, next) =>
    setChanges(({ [p.id]: _, ...rest }) =>
      next.status == null && next.cap == null
        ? rest
        : { ...rest, [p.id]: next },
    );
  const url = useMemo(() => {
    const q = new URLSearchParams();
    if (edition) q.set("edition", edition);
    for (const [id, c] of Object.entries(changes)) {
      if (c.status != null) q.append("status", `${id}:${c.status}`);
      if (c.cap != null) q.append("cap", `${id}:${c.cap}`);
    }
    return `/api/games/${g.id}/whatif?${q}`;
  }, [changes, edition, g.id]);
  const answer = useApi(url);
  const [last, setLast] = useState();
  if (answer.data && answer.data !== last) setLast(answer.data);
  const made = answer.data ?? last;
  const changed = Object.keys(changes).length > 0;
  return (
    <section id="whatif">
      <h2>What if…</h2>
      <p className="lede">
        Change a player’s status or limit their minutes. JALEN shares the
        missing minutes among teammates and redoes the forecast.
      </p>
      <div className="answer" aria-live="polite">
        {answer.error ? (
          <p role="alert">No forecast: {answer.error}.</p>
        ) : (
          made && (
            <>
              <Chance g={g} chance={made.after.home_win_probability} />
              <dl className="tiles">
                {[
                  [
                    "Margin",
                    edge(g, made.after.margin),
                    edge(g, made.before.margin),
                  ],
                  [
                    "Total",
                    made.after.total.toFixed(1),
                    made.before.total.toFixed(1),
                  ],
                  ...["away", "home"].map((s) => [
                    `${g[s]} offense / defense`,
                    `${signed(made.after[s].offense)} / ${signed(made.after[s].defense)}`,
                    `${signed(made.before[s].offense)} / ${signed(made.before[s].defense)}`,
                  ]),
                ].map(([label, now, was]) => (
                  <div key={label}>
                    <dt>{label}</dt>
                    <dd>{now}</dd>
                    {changed && <dt>was {was}</dt>}
                  </div>
                ))}
              </dl>
            </>
          )
        )}
        <button disabled={!changed} onClick={() => setChanges({})}>
          Undo all changes
        </button>
      </div>
      <div className="halves">
        {["away", "home"].map((side) => (
          <Squad
            key={side}
            g={g}
            side={side}
            squad={g.squads[side]}
            changes={changes}
            change={change}
            before={made?.before}
            after={made?.after}
          />
        ))}
      </div>
      <p className="note">
        Same minutes rules, ratings and coefficients as the forecast above.
        “Questionable” counts a player at the share of such players who have
        played. Minute limits are our addition: the model has never been tested
        on them. The margin ranges above are as wide after a change as before.
        {!(g.report.home_in && g.report.away_in) &&
          " Here “before” treats teams without a report as having nobody listed, so it can differ from the forecast."}
      </p>
    </section>
  );
}

export function Game({ g }) {
  const edition = useContext(About);
  const whole = (v) => v.toFixed(0);
  return (
    <>
      <small>
        {clock(g.tip)} · Forecast{MADE[g.made]}
      </small>
      <h1>
        {g.away} {g.neutral ? "vs" : "at"} {g.home}
      </h1>
      <Card
        title={`${g.away} ${g.neutral ? "vs" : "at"} ${g.home}, ${gameDay(g.tip)}`}
        kind="estimate"
        made={PROVEN[g.made]}
        range={`80% range of the margin: ${edge(g, g.ranges.margin.p10)} to ${edge(g, g.ranges.margin.p90)}. 80% range of the total: ${whole(g.ranges.total.p10)} to ${whole(g.ranges.total.p90)}. Each holds on its own.`}
        data={{ ...g, squads: undefined, players: undefined }}
      >
        <Chance g={g} />
        <dl className="tiles">
          {[
            ["Margin", edge(g)],
            ["Score", `${whole(g.away_points)}–${whole(g.home_points)}`],
            ["Total", g.total.toFixed(1)],
            ["Decided by 20+", percent(g.blowout)],
            ["Overtime", percent(g.overtime)],
          ].map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </Card>
      <p className="note">
        {reportLine(g)} The forecast uses nothing after {clock(g.report.cutoff)}
        , 30 minutes before tip-off, and no betting data.
      </p>
      <p className="copy">
        <Copy text={() => game(g, edition)}>Copy for AI</Copy>
      </p>
      <h2>How sure is it?</h2>
      <div className="scroll" tabIndex="0" role="region" aria-label="Ranges">
        <table>
          <thead>
            <tr>
              <th className="text">Range</th>
              <th>Low 10%</th>
              <th>25%</th>
              <th>Middle</th>
              <th>75%</th>
              <th>High 10%</th>
            </tr>
          </thead>
          <tbody>
            <Range
              name="Margin"
              row={g.ranges.margin}
              format={(v) => edge(g, v)}
            />
            <Range name="Total" row={g.ranges.total} format={whole} />
            <Range
              name={`${g.away} points`}
              row={g.ranges.away_points}
              format={whole}
            />
            <Range
              name={`${g.home} points`}
              row={g.ranges.home_points}
              format={whole}
            />
          </tbody>
        </table>
      </div>
      <p className="note">
        Estimated from how far earlier forecasts missed: about one game in ten
        should land below the first column, and one in ten above the last.
      </p>
      <WhatIf g={g} />
      <h2>Player forecasts</h2>
      {["away", "home"].map((side) => (
        <React.Fragment key={side}>
          <h3>{g[side]}</h3>
          <Table
            columns={[
              {
                key: "name",
                title: "Player",
                text: true,
                show: (p) => <a href={"/players/" + p.id}>{p.name}</a>,
              },
              {
                key: "minutes",
                title: "Min",
                show: (p) => p.minutes.toFixed(0),
              },
              ...[
                ["pts", "Points"],
                ["reb", "Rebounds"],
                ["ast", "Assists"],
                ["fg3m", "Threes"],
              ].map(([key, title]) => ({
                key,
                title,
                show: (p) => (
                  <>
                    {p.stats[key].mean.toFixed(1)}{" "}
                    <em>
                      {whole(p.stats[key].p10)}–{whole(p.stats[key].p90)}
                    </em>
                  </>
                ),
              })),
            ]}
            rows={g.players
              .filter((p) => p.team === side && p.minutes >= 5)
              .sort((a, b) => b.minutes - a.minutes)}
          />
        </React.Fragment>
      ))}
      <p className="note">
        Stats are averages if the player plays, with an estimated range for
        eight games in ten. Minutes also count the chance of not playing. They
        come from a separate minutes model, so they can differ a little from the
        what-if table. What-if changes do not reach this table.
      </p>
      <p>
        <a href="/forecasts">← All games</a>
      </p>
    </>
  );
}
