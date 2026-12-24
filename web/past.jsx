import React, { useContext } from "react";
import { Card } from "./card.jsx";
import { Climb } from "./front.jsx";
import {
  Seasons,
  seasonName,
  shortDay,
  signed,
  Table,
  to,
  useApi,
  YEAR,
} from "./lib.jsx";

/** Which season the page shows. Another choice opens the same page for that season. */
export function SeasonPicker({ now }) {
  const { seasons } = useContext(Seasons);
  if (!seasons.length) return null;
  const go = (e) => {
    const next = new URLSearchParams(location.search);
    if (e.target.value === String(now)) next.delete("season");
    else next.set("season", e.target.value);
    location.search = next.toString();
  };
  return (
    <label>
      Season{" "}
      <select value={YEAR ?? now} onChange={go}>
        {[now, ...seasons].map((y) => (
          <option key={y} value={y}>
            {seasonName(y)}
          </option>
        ))}
        {YEAR && YEAR !== now && !seasons.includes(YEAR) && (
          <option value={YEAR}>{seasonName(YEAR)}</option>
        )}
      </select>
    </label>
  );
}

const ELSEWHERE = [
  ["/", "Players"],
  ["/teams", "Teams"],
  ["/track-record", "Track record"],
  ["/research/movers", "Movers"],
  ["/research/fantasy", "Fantasy"],
  ["/research/styles", "Player styles"],
];

/** For a page that has nothing on the chosen season, and says so. */
export function NotThen({ name, why }) {
  const { seasons } = useContext(Seasons);
  return (
    <>
      <small>{seasonName(YEAR)}</small>
      <h1>
        {name}: nothing for {seasonName(YEAR)}
      </h1>
      <p className="lede">{why}</p>
      <p>
        <a href={location.pathname}>Show this season instead</a>
      </p>
      {seasons.includes(YEAR) && (
        <p>
          Pages with {seasonName(YEAR)}:{" "}
          {ELSEWHERE.map(([url, label], i) => (
            <React.Fragment key={url}>
              {i > 0 && ", "}
              <a href={to(url)}>{label}</a>
            </React.Fragment>
          ))}
        </p>
      )}
    </>
  );
}

const top = (rows, f, n = 5) =>
  [...rows].sort((a, b) => f(b) - f(a)).slice(0, n);

function Ranking({ rows }) {
  const most = Math.max(...rows.map((r) => Math.abs(r.value)), 0.1);
  return (
    <ol className="ranking">
      {rows.map((r) => (
        <li key={r.url}>
          <a href={to(r.url)}>{r.name}</a>
          <i
            aria-hidden="true"
            style={{ width: `${(100 * Math.max(r.value, 0)) / most}%` }}
          />
          <b>{r.text ?? signed(r.value)}</b>
        </li>
      ))}
    </ol>
  );
}

/** Under the lead of a finished season: most wins, biggest rise, best team. */
export function PastStories({ players }) {
  const teams = useApi(to("/api/teams")).data,
    movers = useApi(to("/api/movers")).data;
  const wins = top(players, (p) => p.war);
  const up = movers?.up[0];
  const best = teams && top(teams.teams, (t) => t.wins / (t.wins + t.losses));
  return (
    <section className="stories" aria-label="More from this season">
      <article className="race-story">
        <small>Wins above replacement</small>
        <h3>
          <a href={to("/players/" + wins[0].id)}>
            {wins[0].name} was worth the most wins
          </a>
        </h3>
        <Ranking
          rows={wins.map((p) => ({
            url: "/players/" + p.id,
            name: p.name,
            value: p.war,
          }))}
        />
        <p>
          WAR counts the possessions a player really played, so it rewards
          staying on the court. The regular season only.
        </p>
      </article>
      {up && (
        <article>
          <small>Biggest rise of the season</small>
          <h3>
            <a href={to("/players/" + up.id)}>
              {up.name} rose {up.change.toFixed(1)} points
            </a>
          </h3>
          <Climb values={players.find((p) => p.id === up.id)?.spark ?? []} />
          <p>
            From {signed(up.projection)} on opening night to {signed(up.net)} at
            the end, among players with {movers.regular.toLocaleString("en-US")}
            + minutes.
          </p>
        </article>
      )}
      {best && (
        <article>
          <small>Best records</small>
          <h3>
            <a href={to("/teams/" + best[0].abbreviation)}>
              {best[0].name} won the most
            </a>
          </h3>
          <Ranking
            rows={best.map((t) => ({
              url: "/teams/" + t.abbreviation,
              name: t.abbreviation,
              value: t.wins / (t.wins + t.losses),
              text: `${t.wins}–${t.losses}`,
            }))}
          />
          <p>Regular season. Teams have today’s names and abbreviations.</p>
        </article>
      )}
    </section>
  );
}

export function PastMovers({ data }) {
  const columns = [
    {
      key: "name",
      title: "Player",
      text: true,
      show: (r) => <a href={to("/players/" + r.id)}>{r.name}</a>,
    },
    { key: "team", title: "Team", text: true },
    { key: "projection", title: "Start", show: (r) => signed(r.projection) },
    { key: "net", title: "End", show: (r) => signed(r.net) },
    { key: "net_sd", title: "±", show: (r) => (1.96 * r.net_sd).toFixed(1) },
    {
      key: "change",
      title: "Change",
      show: (r) => <b>{signed(r.change)}</b>,
    },
  ];
  return (
    <>
      <small>{seasonName(YEAR)}</small>
      <h1>Who rose and who fell in {seasonName(YEAR)}</h1>
      <p className="lede">
        The change in rating from opening night to the season’s last day, among{" "}
        {data.players} players with {data.regular.toLocaleString("en-US")}+
        minutes who had a rating to start from.
      </p>
      <Card
        title={`Biggest rating changes in ${seasonName(YEAR)}`}
        kind="estimate"
        range="Points per 100 possessions. “±” is the 95% range of the last rating and not of the change."
        data={data}
      >
        <div className="halves">
          {[
            ["Up", data.up],
            ["Down", data.down],
          ].map(([title, rows]) => (
            <div key={title}>
              <h3>{title}</h3>
              <Table columns={columns} rows={rows} />
            </div>
          ))}
        </div>
      </Card>
      <p className="note">
        From {shortDay(data.since)} to {shortDay(data.day)}. A rating is JALEN’s
        best estimate of a player and moves slowly, so most changes are smaller
        than the doubt about the rating itself. Luck, tonight’s games and the
        box score comparison exist only for the season in progress.
      </p>
    </>
  );
}
