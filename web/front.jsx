import React, { useContext } from "react";
import { Emblem } from "./emblem.jsx";
import { Edition, percent, shortDay, signed, useApi } from "./lib.jsx";
import { closest, riser, title } from "./stories.js";
import { MADE } from "./forecasts.jsx";

/** A page of this edition for a story that is left out when there is nothing to tell. */
function usePage(name) {
  const id = useContext(Edition);
  return useApi(`/api/${name}${id ? `?edition=${id}` : ""}`).data;
}

/** One hundred dots, as many of them filled as the chance in percent. */
function Hundred({ share }) {
  return (
    <svg className="hundred" viewBox="0 0 250 100" aria-hidden="true">
      {Array.from({ length: 100 }, (_, i) => (
        <circle
          key={i}
          className={i < share ? "main" : "rest"}
          cx={Math.floor(i / 8) * 19 + 8 + (i % 2) * 5}
          cy={(i % 8) * 12 + 8}
          r="4.6"
        />
      ))}
    </svg>
  );
}

function Close({ data }) {
  const story = data && closest(data.games);
  if (!story) return null;
  const { game: g, headline } = story;
  const [ahead, behind] = g.chance > 0.5 ? [g.home, g.away] : [g.away, g.home];
  const chance = Math.max(g.chance, 1 - g.chance);
  return (
    <article>
      <small>Closest game, {shortDay(data.day)}</small>
      <h3>
        <a href={"/forecasts/" + g.id}>{headline}</a>
      </h3>
      <Hundred share={Math.round(100 * chance)} />
      <p>
        {ahead} win {percent(chance)} of the time and {behind}{" "}
        {percent(1 - chance)}, by JALEN’s forecast.{MADE[g.made]}
      </p>
    </article>
  );
}

/** The rating of the last 30 days over dots that fade downwards. */
function Climb({ values }) {
  const known = values
    .map((v, i) => [i / (values.length - 1), v])
    .filter(([, v]) => v != null);
  if (known.length < 2) return null;
  const all = known.map(([, v]) => v);
  const low = Math.min(...all),
    span = Math.max(Math.max(...all) - low, 0.5);
  const at = known.map(([x, v]) => [6 + 232 * x, 76 - (62 * (v - low)) / span]);
  const line = at.map(([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`).join("L");
  const [x, y] = at.at(-1);
  return (
    <svg className="climb" viewBox="0 0 250 100" aria-hidden="true">
      <defs>
        <pattern
          id="climb-dots"
          width="6"
          height="6"
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(45)"
        >
          <circle cx="3" cy="3" r="1.5" />
        </pattern>
      </defs>
      <path
        d={`M${line}L${x} 98L${at[0][0]} 98Z`}
        fill="url(#climb-dots)"
        className="under"
      />
      <path d={`M${line}`} className="over" />
      <circle cx={x} cy={y} r="5.5" className="now" />
    </svg>
  );
}

function Riser({ data, players }) {
  const story = data && riser(data.moves["14"]);
  if (!story) return null;
  const spark = players.find((p) => p.id === story.id)?.spark ?? [];
  return (
    <article>
      <small>Biggest riser since {shortDay(story.since)}</small>
      <h3>
        <a href={"/players/" + story.id}>{story.headline}</a>
      </h3>
      <Climb values={spark} />
      <p>
        {story.name}, {story.team}: from {signed(story.before)} to{" "}
        {signed(story.net)}. The rating itself is only known to within ±
        {(1.96 * story.net_sd).toFixed(1)}.
      </p>
    </article>
  );
}

const BALL = 46;
/** A circle of dots; its area is the share. */
function Ball({ share }) {
  const r = BALL * Math.sqrt(share);
  return (
    <svg
      viewBox={`${-r - 1} ${-r - 1} ${2 * r + 2} ${2 * r + 2}`}
      width={2 * r + 2}
      height={2 * r + 2}
      aria-hidden="true"
    >
      <circle r={r} className="ball" />
      <circle r={r} fill="url(#ball-dots)" />
    </svg>
  );
}

function Race({ data }) {
  const story = data && title(data.teams);
  if (!story) return null;
  const most = story.rows[0].chance;
  return (
    <article className="race-story">
      <small>Title odds</small>
      <h3>
        <a href="/research/season">{story.headline}</a>
      </h3>
      <svg width="0" height="0" aria-hidden="true" className="defs">
        <pattern
          id="ball-dots"
          width="6"
          height="6"
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(45)"
        >
          <circle cx="3" cy="3" r="1.4" />
        </pattern>
      </svg>
      <ol className="odds">
        {story.rows.map((t) => (
          <li key={t.id}>
            <Ball share={t.chance / most} />
            <b>{percent(t.chance)}</b>
            <a href={"/teams/" + t.id}>{t.id}</a>
          </li>
        ))}
      </ol>
      <p>
        From playing out the rest of the season {data.draws.toLocaleString()}{" "}
        times. A circle’s area is the team’s chance.
      </p>
    </article>
  );
}

/** The smaller stories under the lead. */
export function Stories({ players }) {
  const [season, games, movers] = [
    usePage("season"),
    usePage("games"),
    usePage("movers"),
  ];
  return (
    <section className="stories" aria-label="More from this edition">
      <Race data={season} />
      <Close data={games} />
      <Riser data={movers} players={players} />
    </section>
  );
}

/** The emblem of one player. It keeps the last player's shape until the next one is here. */
export function Drawn({ p }) {
  const id = useContext(Edition);
  const { data, error } = useApi(
    `/api/players/${p.id}${id ? `?edition=${id}` : ""}`,
  );
  const mine = data?.id === p.id ? data : null;
  return (
    <figure className="drawn">
      <Emblem
        name={p.name}
        team={p.team}
        skills={mine?.skills ?? (error ? [] : undefined)}
      />
      <figcaption>
        {mine && !mine.skills.length
          ? "Too few minutes to draw this player’s skills yet."
          : "Drawn from the player’s skills. A longer petal is a higher percentile."}
      </figcaption>
    </figure>
  );
}
