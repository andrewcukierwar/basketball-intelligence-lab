import React, { useState } from "react";
import {
  seasonName,
  shortDay,
  signed,
  sorted,
  Table,
  to,
  YEAR,
} from "./lib.jsx";

const columns = [
  { key: "rank", title: "Rank", up: true },
  {
    key: "name",
    title: "Team",
    text: true,
    show: (t) => <a href={to("/teams/" + t.abbreviation)}>{t.name}</a>,
  },
  {
    key: "share",
    title: "Record",
    show: (t) => `${t.wins}–${t.losses}`,
  },
  { key: "margin", title: "Margin", show: (t) => signed(t.margin) },
  { key: "strength", title: "Strength", show: (t) => signed(t.strength) },
  {
    key: "rotation_recent",
    title: "Rotation",
    show: (t) => t.rotation_recent.toFixed(1),
  },
  {
    key: "order_cost_recent",
    title: "Order cost",
    up: true,
    show: (t) => t.order_cost_recent.toFixed(1),
  },
];

export function Teams({ data }) {
  const [sort, setSort] = useState({
    key: YEAR ? "share" : "strength",
    dir: -1,
  });
  const share = (t) => t.wins / (t.wins + t.losses);
  // A finished season has standings; this one is ranked by what teams are now.
  const order = YEAR
    ? [...data.teams].sort((a, b) => share(b) - share(a) || b.margin - a.margin)
    : data.teams;
  const rows = order.map((t, i) => ({ ...t, rank: i + 1, share: share(t) }));
  return (
    <>
      <small>{YEAR ? seasonName(YEAR) : "JALEN / Teams"}</small>
      <h1>
        {YEAR
          ? `The teams of ${seasonName(YEAR)}`
          : "Who plays their best players?"}
      </h1>
      <p className="lede">
        Strength adds up the ratings of the players a team has used in its last
        10 games, by minutes, and compares the sum with the average team. It
        says how good the team should be with that rotation; the margin says how
        it {YEAR ? "did" : "has done"} all season.
        {YEAR && " Everything here is from the regular season."}
      </p>
      <Table
        copy={{
          title: `NBA teams${YEAR ? ` in ${seasonName(YEAR)}` : ""}: results and JALEN strength`,
          kind: "estimate",
        }}
        columns={columns}
        rows={sorted(rows, sort)}
        sort={sort}
        setSort={setSort}
      />
      <p className="note">
        Strength and order cost are points per 100 possessions. Rotation is how
        many players got 10+ minutes per game. Order cost compares the minutes a
        team gave with the same minutes handed out in order of rating (from
        before each game): how much higher the ratings on court would add up. It
        is not points a team lost, and fouls, rest and matchups are good reasons
        for some of it, so 0 is not the goal. Both cover the last 10 games.
      </p>
    </>
  );
}

export function Team({ data, id }) {
  const t = data.teams.find((x) => x.abbreviation === id);
  if (!t) return <h1>No such team</h1>;
  const name = (p) =>
    p.name ? <a href={to("/players/" + p.id)}>{p.name}</a> : "Unrated player";
  return (
    <>
      <small>
        {t.wins}–{t.losses} · {YEAR ? seasonName(YEAR) : "Team profile"}
      </small>
      <h1>{t.name}</h1>
      <dl className="tiles">
        {[
          ["Strength, last 10", signed(t.strength)],
          ["Average margin", signed(t.margin)],
          ["Players per game", t.rotation_recent.toFixed(1)],
          ["Order cost", t.order_cost_recent.toFixed(1)],
        ].map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <h2>Rotation</h2>
      <Table
        columns={[
          { key: "name", title: "Player", text: true, show: name },
          { key: "net", title: "Impact", show: (p) => signed(p.net) },
          { key: "games", title: "Games" },
          {
            key: "minutes",
            title: "Min, season",
            show: (p) => p.minutes.toFixed(1),
          },
          {
            key: "recent",
            title: "Min, last 10",
            show: (p) => p.recent.toFixed(1),
          },
        ]}
        rows={t.players}
      />
      <p className="note">
        Season minutes are per game played. Last-10 minutes are per team game,
        so games missed count as 0.
      </p>
      <h2>Most used lineups</h2>
      {t.lineups.length ? (
        <Table
          columns={[
            {
              key: "names",
              title: "Lineup",
              text: true,
              show: (r) => r.names.join(", "),
            },
            { key: "possessions", title: "Poss." },
            {
              key: "offense",
              title: "Offense",
              show: (r) => r.offense.toFixed(1),
            },
            {
              key: "defense",
              title: "Defense",
              show: (r) => r.defense.toFixed(1),
            },
            { key: "net", title: "Net", show: (r) => signed(r.net) },
            {
              key: "expected",
              title: "Ratings say",
              show: (r) => signed(r.expected),
            },
          ]}
          rows={t.lineups.map((r) => ({ ...r, id: r.players.join("-") }))}
        />
      ) : (
        <p>
          {YEAR
            ? "No five played 60 possessions together."
            : "No five has played 60 possessions together yet."}
        </p>
      )}
      <p className="note">
        Points scored and allowed per 100 possessions, all season, in the{" "}
        {data.possession_games} of {data.games} games with usable play-by-play.
        “Ratings say” adds up the five players’ ratings, compared with the
        average team. A few hundred possessions are mostly noise, so trust it
        more than the net.
      </p>
      <h2>{YEAR ? "Last games of the season" : "Games"}</h2>
      <Table
        columns={[
          {
            key: "date",
            title: "Game",
            text: true,
            show: (g) =>
              `${shortDay(g.date)} ${g.where === "away" ? "at" : "vs"} ${g.opponent}`,
          },
          { key: "margin", title: "Margin", show: (g) => signed(g.margin, 0) },
        ]}
        rows={t.games.slice(0, 10).map((g) => ({ ...g, id: g.game_id }))}
      />
      <p>
        <a href={to("/teams")}>← All teams</a>
      </p>
    </>
  );
}
