import React, { useState } from "react";
import { percent, sorted, Table } from "./lib.jsx";

const AWARDS = {
  mvp: "Most Valuable Player",
  dpoy: "Defensive Player of the Year",
  roy: "Rookie of the Year",
};

/** A chance for people: never a flat 0% or 100% for something that can still happen. */
export const odds = (p) =>
  p === 0 ? "–" : p < 0.01 ? "<1%" : p > 0.99 && p < 1 ? ">99%" : percent(p);

function Chance({ p }) {
  return (
    <span
      className="heat"
      style={{ "--heat": `${Math.round(70 * p)}%`, "--tone": "var(--blue)" }}
    >
      {odds(p)}
    </span>
  );
}

function Columns({ values, first, label }) {
  const top = Math.max(...values);
  return (
    <div className="columns" role="img" aria-label={label}>
      {values.map((v, i) => (
        <div key={i} title={`${first + i}: ${odds(v)}`}>
          <i style={{ height: `${(100 * v) / top}%` }} />
          <small>{first + i}</small>
        </div>
      ))}
    </div>
  );
}

const likeliest = (values) => values.indexOf(Math.max(...values));

function Team({ t }) {
  // Win totals with almost no chance only stretch the chart.
  const shown = t.win_spread.chances
    .map((v, i) => [t.win_spread.from + i, v])
    .filter(([, v]) => v >= 0.002);
  const low = shown[0][0],
    high = shown[shown.length - 1][0];
  const wins = t.win_spread.chances.slice(
    low - t.win_spread.from,
    high - t.win_spread.from + 1,
  );
  const lottery = t.picks.reduce((a, b) => a + b, 0);
  return (
    <div className="cards">
      <article>
        <h3>Wins</h3>
        <Columns
          values={wins}
          first={low}
          label={`Chance of each win total for ${t.name}`}
        />
        <p>
          Middle forecast {t.wins.p50}. Eight times in ten, between {t.wins.p10}{" "}
          and {t.wins.p90}.
        </p>
      </article>
      <article>
        <h3>Place in the {t.conference}</h3>
        <Columns
          values={t.seeds}
          first={1}
          label={`Chance of each place for ${t.name}`}
        />
        <p>
          Most likely: {likeliest(t.seeds) + 1}. Places 1 to 6 reach the
          playoffs, and 7 to 10 go to the play-in.
        </p>
      </article>
      {lottery >= 0.01 && (
        <article>
          <h3>Draft lottery</h3>
          <Columns
            values={t.picks}
            first={1}
            label={`Chance of each lottery pick for ${t.name}`}
          />
          <p>
            In the lottery: {odds(lottery)}. First pick: {odds(t.picks[0])}.
            This is the place of the team’s own pick, whoever owns it now.
          </p>
        </article>
      )}
    </div>
  );
}

function Race({ name, race }) {
  return (
    <article>
      <h3>{name}</h3>
      <ol className="plainlist race">
        {race.slice(0, 6).map((p) => (
          <li key={p.id}>
            <a href={"/players/" + p.id}>{p.name}</a> <em>{p.team}</em>
            <strong>{odds(p.chance)}</strong>
            {p.eligible < 0.8 && (
              <small>
                {percent(p.eligible)} chance to play enough games ({p.games} so
                far)
              </small>
            )}
          </li>
        ))}
      </ol>
    </article>
  );
}

export function Season({ data }) {
  const [view, setView] = useState("all"),
    [sort, setSort] = useState({ key: "mean", dir: -1 }),
    [picked, pick] = useState(data.teams[0].id);
  const rows = data.teams.map((t) => ({
    ...t,
    mean: t.wins.mean,
    record: t.won / (t.won + t.lost || 1),
    playoffs: t.reached[0],
    semis: t.reached[1],
    conf: t.reached[2],
    finals: t.reached[3],
    title: t.reached[4],
    first: t.picks[0],
  }));
  const chance = (key, title, help) => ({
    key,
    title,
    help,
    show: (r) => <Chance p={r[key]} />,
  });
  const shown = rows.filter((r) => view === "all" || r.conference === view);
  const team = rows.find((r) => r.id === picked);
  return (
    <>
      <small>Research · Season</small>
      <h1>How will the season end?</h1>
      <p className="lede">
        BILL plays the remaining {data.games_left.toLocaleString("en-US")} games
        and the playoffs {data.draws.toLocaleString("en-US")} times, with each
        team’s current players, and counts what happens.
      </p>
      <div className="bar">
        <div role="group" aria-label="Conference">
          {[
            ["all", "All"],
            ["East", "East"],
            ["West", "West"],
          ].map(([key, name]) => (
            <button
              key={key}
              aria-pressed={view === key}
              onClick={() => {
                setView(key);
                const first = rows.find(
                  (r) => key === "all" || r.conference === key,
                );
                if (key !== "all" && team.conference !== key) pick(first.id);
              }}
            >
              {name}
            </button>
          ))}
        </div>
      </div>
      <Table
        copy={{
          title: "JALEN season outlook, 10,000 simulated seasons",
          kind: "estimate",
        }}
        sort={sort}
        setSort={setSort}
        selected={picked}
        select={pick}
        columns={[
          {
            key: "id",
            title: "Team",
            text: true,
            show: (r) => <a href={"/teams/" + r.id}>{r.id}</a>,
          },
          { key: "record", title: "Now", show: (r) => `${r.won}–${r.lost}` },
          {
            key: "mean",
            title: "Wins",
            help: "Average final wins, and the range for eight seasons in ten",
            show: (r) => (
              <>
                {r.mean.toFixed(0)}{" "}
                <em>
                  {r.wins.p10}–{r.wins.p90}
                </em>
              </>
            ),
          },
          chance("top_six", "Top 6", "Goes straight to the playoffs"),
          chance("play_in", "Play-in", "Finishes 7th to 10th"),
          chance("playoffs", "Playoffs", "Including through the play-in"),
          chance("semis", "2nd round"),
          chance("conf", "Conf. finals"),
          chance("finals", "Finals"),
          chance("title", "Title"),
          chance("first", "1st pick", "The team’s own pick, whoever owns it"),
        ]}
        rows={sorted(shown, sort)}
      />
      <p className="note">
        Choose a row for more. In past seasons, forecasts made in December
        typically missed the final win total by about six games, and
        mid-February ones by about three. In the last three seasons, win totals
        and playoff chances were no better than from each team’s average margin
        alone; title chances were. Future trades and players who have not
        appeared this season are not in it.
      </p>
      <h2>
        {team.name}, {team.won}–{team.lost}
      </h2>
      <Team t={team} />
      <h2>Award races</h2>
      <div className="cards">
        {Object.entries(AWARDS).map(([key, name]) => (
          <Race key={key} name={name} race={data.awards[key]} />
        ))}
      </div>
      <p className="note">
        These follow how voters chose from 2017 to 2026: stats, team wins and
        BILL’s ratings, and the 65-game rule. Ten votes are little to learn
        from. The real winner was in the top three 96% of the time for MVP, 85%
        for rookies and 77% for defense. Voters also weigh stories and
        reputation, which are not here.
      </p>
      <p className="note">
        The lottery uses the 2027 rules: 16 teams and 37 balls, with the three
        worst teams never picking later than 12th. How the league draws the
        later places is not public in detail, so that part is our assumption.
      </p>
    </>
  );
}
