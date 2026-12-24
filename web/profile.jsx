import React, { useContext } from "react";
import { Card } from "./card.jsx";
import {
  percent,
  Seasons,
  seasonName,
  shortDay,
  signed,
  Table,
  YEAR,
} from "./lib.jsx";

const PARTS = {
  role: "Role and playing time",
  scoring: "Scoring",
  threes: "Three-point shooting",
  playmaking: "Passing and turnovers",
  rebounding: "Rebounding",
  defensive_plays: "Steals, blocks and fouls",
  team_results: "Box plus-minus and team results",
  minutes: "Minutes played",
  experience: "Age and experience",
  other: "Not split by skill",
  on_court: "Results with this player on court",
};
const FACTORS = {
  offense: {
    shooting: "Shooting",
    turnovers: "Avoiding turnovers",
    rebounding: "Offensive rebounds",
    free_throws: "Free throws",
  },
  defense: {
    shooting: "Opponents’ shooting",
    turnovers: "Forcing turnovers",
    rebounding: "Defensive rebounds",
    free_throws: "Opponents’ free throws",
  },
};

/** Bars left and right of zero on one shared scale. */
export function Bars({ rows, format = signed, label }) {
  const most = Math.max(...rows.map((r) => Math.abs(r.value)), 0.1);
  return (
    <ul className="bars" aria-label={label}>
      {rows.map((r) => (
        <li key={r.id ?? r.name}>
          <span>{r.name}</span>
          <i aria-hidden="true">
            <u />
            <b
              className={r.value < 0 ? "minus" : "plus"}
              style={{ width: `${(50 * Math.abs(r.value)) / most}%` }}
            />
          </i>
          <strong>{format(r.value)}</strong>
        </li>
      ))}
    </ul>
  );
}

function Factors({ factors, p }) {
  if (!factors) return null;
  return (
    <section>
      <h2>The four factors</h2>
      <Card
        title={`${p.name}: the rating as four factors`}
        kind="estimate"
        range="Points per 100 possessions, above or below the average player. The split is approximate and has no range."
        data={factors}
      >
        <div className="halves">
          {["offense", "defense"].map((side) => (
            <div key={side}>
              <h3>
                {side === "offense" ? "Offense" : "Defense"} {signed(p[side])}
              </h3>
              <Bars
                label={`Four factors of the ${side} rating`}
                rows={Object.entries(FACTORS[side]).map(([key, name]) => ({
                  name,
                  value: factors[side][key],
                }))}
              />
            </div>
          ))}
        </div>
      </Card>
      <p className="note">
        How the team’s shooting, turnovers, rebounding and free throws change
        with this player on court, for both teams. It counts what teammates do
        because of the player, so a passer earns credit for others’ shooting.
        The factors add up to the rating. To the right is always good.
      </p>
    </section>
  );
}

function Parts({ parts, p }) {
  if (!parts) return null;
  return (
    <section>
      <h2>What the rating is made of</h2>
      <Card
        title={`${p.name}: what the rating is made of`}
        kind="estimate"
        range={`Points per 100 possessions. The whole rating is likely within ±${(1.96 * p.net_sd).toFixed(1)} (95% range). The split into skills is approximate and has no range.`}
        data={parts}
      >
        <div className="halves">
          {["offense", "defense"].map((side) => (
            <div key={side}>
              <h3>
                {side === "offense" ? "Offense" : "Defense"} {signed(p[side])}
              </h3>
              <Bars
                label={`Parts of the ${side} rating`}
                rows={Object.entries(PARTS)
                  .filter(([key]) => key in parts[side])
                  .map(([key, name]) => ({ name, value: parts[side][key] }))}
              />
            </div>
          ))}
        </div>
      </Card>
      <p className="note">
        The parts add up to the rating, give or take rounding. All but the last
        come from the box score, and the split into skills is approximate: “Not
        split by skill” is what it misses. The last is what the box score does
        not explain: how the team does with this player on court, after counting
        the other nine. Box score numbers move together, so read each part as a
        share of the estimate and not as proof of what one skill is worth. On
        defense, minutes and offensive stats often cancel out, so they are shown
        together as “Role and playing time”.
      </p>
    </section>
  );
}

function Skills({ d }) {
  if (!d.skills.length) return null;
  return (
    <section>
      <h2>{YEAR ? `Skills in ${seasonName(YEAR)}` : "Skills this season"}</h2>
      <ul className="bars ranks">
        {d.skills.map((r) => (
          <li key={r.name}>
            <span>{r.name}</span>
            <i aria-hidden="true">
              <b style={{ width: `${r.percentile}%` }} />
            </i>
            <strong>{r.value.toFixed(1)}</strong>
            <em>{r.percentile}</em>
          </li>
        ))}
      </ul>
      <p className="note">
        The second number is the percentile among players with{" "}
        {d.regular_minutes}+ minutes {YEAR ? "that" : "this"} season; higher is
        better, also for turnovers and fouls.
        {!YEAR && " Raw rates, so early-season numbers jump around."}
      </p>
    </section>
  );
}

function Type({ d }) {
  const { seasons } = useContext(Seasons);
  if (!d.types.length)
    return (
      <section>
        <h2>Player type</h2>
        <p>Too few minutes{YEAR ? "" : " so far"} to name a type.</p>
      </section>
    );
  const [first, second] = d.types;
  return (
    <section>
      <h2>Player type: {first.name}</h2>
      <p className="lede">
        {first.about}. {percent(first.share)} {first.name.toLowerCase()},{" "}
        {percent(second.share)} {second.name.toLowerCase()}.
      </p>
      <Table
        columns={[
          {
            key: "name",
            title: "Most similar seasons",
            text: true,
            show: (r) =>
              seasons.includes(r.season) ? (
                <a href={`/players/${r.id}?season=${r.season}`}>{r.name}</a>
              ) : (
                r.name
              ),
          },
          { key: "season", title: "Season", show: (r) => seasonName(r.season) },
          { key: "age", title: "Age", show: (r) => r.age ?? "—" },
          { key: "similarity", title: "Similarity" },
          { key: "net", title: "Rating then", show: (r) => signed(r.net) },
        ]}
        rows={d.similar}
      />
      <p className="note">
        <a href={`/research/styles?player=${d.id}${YEAR ? `-${YEAR}` : ""}`}>
          See the map of styles →
        </a>{" "}
        Compared by style (what a player does and how often), height and age,
        not by how good the player is. 100 would be identical. Types and their
        names are ours, from every season since 2015–16.
        {!YEAR &&
          " Early in a season this player’s style also counts half of last season."}
      </p>
    </section>
  );
}

function PlayTypes({ d, last }) {
  const sides = Object.entries(d.play_types);
  if (!sides.length) return null;
  return (
    <section>
      <h2>Play types {YEAR ? `in ${seasonName(YEAR)}` : "last season"}</h2>
      <div className="halves">
        {sides.map(([side, list]) => (
          <div key={side}>
            <h3>{side === "offense" ? "With the ball" : "Defending"}</h3>
            <Table
              columns={[
                { key: "name", title: "Play", text: true },
                { key: "share", title: "Share", show: (r) => percent(r.share) },
                {
                  key: "points",
                  title: "Points",
                  show: (r) => r.points.toFixed(2),
                },
                {
                  key: "percentile",
                  title: "Pct.",
                  show: (r) => r.percentile ?? "—",
                },
              ]}
              rows={list.map((r) => ({ ...r, id: r.name }))}
            />
          </div>
        ))}
      </div>
      <p className="note">
        {!YEAR &&
          `${last}: this source has no play types for the current season. `}
        Points per possession; a higher percentile is better on both sides. No
        percentile under 20 possessions.
      </p>
    </section>
  );
}

function Matchups({ m, names }) {
  if (!m) return null;
  return (
    <section>
      <h2>Whom this player guards</h2>
      <p className="lede">
        The average opponent guarded this season has an offense rating of{" "}
        <b>{signed(m.faced)}</b>, tougher than {m.percentile}% of defenders
        face. {percent(m.positions.G)} guards, {percent(m.positions.F)}{" "}
        forwards, {percent(m.positions.C)} centers.
      </p>
      <Table
        columns={[
          {
            key: "id",
            title: "Guarded most",
            text: true,
            show: (r) =>
              names[r.id] ? (
                <a href={"/players/" + r.id}>{names[r.id]}</a>
              ) : (
                "Unrated player"
              ),
          },
          { key: "possessions", title: "Possessions" },
          { key: "points", title: "Points scored" },
        ]}
        rows={m.most}
      />
      <p className="note">
        From the NBA’s matchup tracking, over {m.possessions} partial
        possessions. Points scored are the opponent’s against this defender;
        help and switches make them a loose measure.
      </p>
    </section>
  );
}

function Happened({ h, name }) {
  if (!h) return null;
  const credit = h.credit;
  return (
    <section className="hindsight">
      <h2>What actually happened</h2>
      <p>
        Results so far, not a forecast. None of this feeds the rating above or
        any prediction.
      </p>
      <Card
        title={`${name}: what actually happened this season`}
        kind="hindsight"
        range={
          h.adjusted
            ? `Impact in points per 100 possessions, likely within ±${(1.96 * h.sd).toFixed(1)} (95% range). Credit has no range.`
            : "Credit has no range."
        }
        data={{
          ...h,
          ...(credit && { credit: { ...credit, log: undefined } }),
        }}
      >
        {h.adjusted && (
          <dl className="tiles">
            {[
              ["Impact on results", h.raw.net],
              ["From luck", h.luck.net],
              ["Without the luck", h.adjusted.net],
              ...(h.war ? [["WAR so far", h.war.raw]] : []),
            ].map(([label, value]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{signed(value)}</dd>
              </div>
            ))}
          </dl>
        )}
        {credit && (
          <>
            <h3>
              Credit for each play: {signed(credit.points)} points,{" "}
              {signed(credit.wpa, 2)} wins in {credit.games} games
            </h3>
            <Bars
              label="Points by kind of play"
              rows={credit.parts.map((r) => ({
                name: r.name,
                value: r.points,
              }))}
            />
          </>
        )}
      </Card>
      {h.adjusted && (
        <p className="note">
          Points per 100 possessions, counting teammates and opponents. Luck is
          mostly how well others shot threes and free throws. Likely within ±
          {(1.96 * h.sd).toFixed(1)}. Over{" "}
          {h.possessions.toLocaleString("en-US")} possessions, about{" "}
          {signed(h.points)} points on the scoreboard.
          {h.war &&
            ` WAR so far turns those results into wins above the same replacement player that the projected WAR uses. Without the luck it is ${signed(h.war.adjusted)}.`}
        </p>
      )}
      {credit && (
        <>
          <p className="note">
            Each game’s margin is shared out over its plays. About a point a
            game goes to no one, and games without complete play-by-play are
            left out. Defenders share the credit for a stop, and a passer shares
            an assisted shot. Shot quality is the look; shot making is hitting
            more or fewer than an average player would from there. Wins add up
            how much each play moved the chance to win.
          </p>
          <details>
            <summary>Game by game</summary>
            <Table
              columns={[
                {
                  key: "date",
                  title: "Game",
                  text: true,
                  show: (r) =>
                    `${shortDay(r.date)} ${r.where === "home" ? "vs" : "at"} ${r.opponent}`,
                },
                {
                  key: "margin",
                  title: "Team margin",
                  show: (r) => signed(r.margin, 0),
                },
                {
                  key: "points",
                  title: "Points",
                  show: (r) => signed(r.points),
                },
                { key: "wpa", title: "Wins", show: (r) => signed(r.wpa, 2) },
              ]}
              rows={[...credit.log]
                .reverse()
                .map((r) => ({ ...r, id: r.game_id }))}
            />
          </details>
        </>
      )}
    </section>
  );
}

export function Explained({ p, d, players, last }) {
  const names = Object.fromEntries(players.map((q) => [q.id, q.name]));
  return (
    <>
      <Factors factors={d.factors} p={p} />
      <Parts parts={d.parts} p={p} />
      <Skills d={d} />
      <Type d={d} />
      <PlayTypes d={d} last={last} />
      <Matchups m={d.matchups} names={names} />
      <Happened h={d.happened} name={p.name} />
    </>
  );
}
