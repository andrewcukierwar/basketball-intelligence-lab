import "@fontsource-variable/libre-franklin";
import "@fontsource-variable/newsreader/opsz.css";
import "@fontsource-variable/newsreader/opsz-italic.css";
import React from "react";
import { createRoot } from "react-dom/client";
import { About, Edition, Load, shortDay, useApi } from "./lib.jsx";
import { Forecasts, Game } from "./forecasts.jsx";
import { Fantasy } from "./fantasy.jsx";
import { Roster } from "./roster.jsx";
import { InPlay } from "./inplay.jsx";
import { Season } from "./season.jsx";
import { Props } from "./props.jsx";
import { Movers } from "./movers.jsx";
import { Players, Profile } from "./players.jsx";
import { Team, Teams } from "./teams.jsx";
import { Explore } from "./explore.jsx";
import { Impact } from "./impact.jsx";
import { Record } from "./record.jsx";
import { Search } from "./search.jsx";
import { Styles } from "./styles.jsx";
import { Faces } from "./faces.jsx";
import "./style.css";

const routes = {
  "/": "Players",
  "/teams": "Teams",
  "/forecasts": "Forecasts",
  "/track-record": "Track Record",
  "/research": "Research",
};
const path = location.pathname;
const section = path.startsWith("/players/")
  ? "/"
  : path.startsWith("/teams/")
    ? "/teams"
    : path.startsWith("/forecasts/")
      ? "/forecasts"
      : path.startsWith("/research/") || path === "/explore"
        ? "/research"
        : path;

const tools = [
  [
    "/research/movers",
    "Movers and surprises",
    "Whose rating moved most, whose team does better than their box scores say, and the players tonight’s games depend on.",
  ],
  [
    "/explore",
    "Explore the numbers",
    "Draw, filter and sort every table yourself, or ask in SQL. It runs in your browser, and a link keeps what you made.",
  ],
  [
    "/research/styles",
    "Player styles",
    "A map of who plays like whom, in every season since 2001–02, and how the players most like someone aged.",
  ],
  [
    "/research/live",
    "During the game",
    "How each game’s win chance moved, the closest finishes and biggest comebacks, and forecasts of today’s first quarters and first halves.",
  ],
  [
    "/research/season",
    "Season outlook",
    "Win totals, playoff and title chances, the draft lottery and award races, from playing out the season 10,000 times.",
  ],
  [
    "/research/roster",
    "Trades, contracts and rest",
    "What a trade does to each team now and in five years, what a contract is worth, and which games to rest a player.",
  ],
  [
    "/research/props",
    "Player chances",
    "The chance of any stat line, alone or together with others in the same game, and the range of two or three players’ fantasy points.",
  ],
  [
    "/research/ratings",
    "Player ratings compared",
    "JALEN and other public player ratings on the same games, scored with the minutes really played.",
  ],
  [
    "/research/fantasy",
    "Fantasy",
    "Rest-of-season and daily stats, nine-category values with punting, points leagues, and who gains from injuries.",
  ],
];

function Hub() {
  return (
    <>
      <small>JALEN / Research</small>
      <h1>Tools</h1>
      <div className="cards">
        {tools.map(([url, name, about]) => (
          <article key={url}>
            <h2>
              <a href={url}>{name}</a>
            </h2>
            <p>{about}</p>
          </article>
        ))}
      </div>
    </>
  );
}

function Page({ edition }) {
  const profile = path.match(/^\/players\/(\d+)$/);
  if (path === "/" || profile)
    return (
      <Load url="/api/players">
        {(data) =>
          profile ? (
            <Profile id={profile[1]} data={data} />
          ) : (
            <Players data={data} />
          )
        }
      </Load>
    );
  const team = path.match(/^\/teams\/([A-Z0-9]+)$/);
  if (path === "/teams" || team)
    return (
      <Load url="/api/teams">
        {(data) =>
          team ? <Team data={data} id={team[1]} /> : <Teams data={data} />
        }
      </Load>
    );
  const game = path.match(/^\/forecasts\/(\d{10})$/);
  if (path === "/forecasts")
    return <Load url="/api/games">{(data) => <Forecasts data={data} />}</Load>;
  if (game)
    return (
      <Load url={"/api/games/" + game[1]}>{(data) => <Game g={data} />}</Load>
    );
  if (path === "/research") return <Hub />;
  if (path === "/explore")
    return (
      <Load url="/api/explore">
        {(data) => <Explore data={data} edition={edition} />}
      </Load>
    );
  if (path === "/research/fantasy")
    return <Load url="/api/fantasy">{(data) => <Fantasy data={data} />}</Load>;
  if (path === "/research/live") return <InPlay />;
  if (path === "/research/season")
    return <Load url="/api/season">{(data) => <Season data={data} />}</Load>;
  if (path === "/research/movers")
    return <Load url="/api/movers">{(data) => <Movers data={data} />}</Load>;
  if (path === "/research/styles")
    return <Load url="/api/styles">{(data) => <Styles data={data} />}</Load>;
  if (path === "/research/roster")
    return <Load url="/api/roster">{(data) => <Roster data={data} />}</Load>;
  if (path === "/research/props")
    return <Load url="/api/games">{(data) => <Props data={data} />}</Load>;
  if (path === "/research/ratings")
    return <Load url="/api/impact">{(data) => <Impact data={data} />}</Load>;
  if (path === "/track-record")
    return <Load url="/api/record">{(data) => <Record data={data} />}</Load>;
  return (
    <h1>{routes[path] ? `${routes[path]} · Coming soon` : "Page not found"}</h1>
  );
}

function Notice({ edition }) {
  const today = new Date().toLocaleDateString("en-CA", {
    timeZone: "America/New_York",
  });
  if (edition.synthetic)
    return (
      <p className="notice" role="note">
        Test data. Every name and number on this page is invented.
      </p>
    );
  if (edition.day !== today || edition.clock_given)
    return (
      <p className="stamp" role="note">
        {edition.day !== today &&
          `This is the ${shortDay(edition.day)} edition, not today’s. `}
        {edition.clock_given &&
          "This edition was made by hand, not by the nightly schedule."}
      </p>
    );
  return (
    <p className="stamp">Games through {shortDay(edition.data_through)}</p>
  );
}

const easternTime = (at) =>
  new Date(at).toLocaleString("en-US", {
    dateStyle: "long",
    timeStyle: "short",
    timeZone: "America/New_York",
  });

function App() {
  const { data: edition, error } = useApi("/api/edition");
  if (error)
    return (
      <main role="alert">
        <h1>No edition to show</h1>
        <p>{error}</p>
      </main>
    );
  if (!edition) return <p>Loading edition…</p>;
  const time = easternTime(edition.as_of);
  return (
    <>
      <header>
        <a className="logo" href="/">
          <span>Basketball Intelligence Learning Lab</span>
          <abbr title="Basketball Intelligence Learning Lab">BILL</abbr>
        </a>
        <nav aria-label="Main">
          {Object.entries(routes).map(([url, label]) => (
            <a
              key={url}
              href={url}
              aria-current={section === url ? "page" : undefined}
            >
              {label}
            </a>
          ))}
        </nav>
        <Search />
      </header>
      {edition.synthetic && <Notice edition={edition} />}
      <main>
        {!edition.synthetic && <Notice edition={edition} />}
        <Edition value={edition.id}>
          <About value={edition}>
            <Page edition={edition} />
          </About>
        </Edition>
      </main>
      {import.meta.env.DEV && <Faces />}
      <footer>
        <p>
          <b>JALEN</b> stands for Joint Adaptive Latent Estimation of Net
          Impact. Ratings are estimates from an experimental model, for private
          research.
        </p>
        <p>
          Information used up to {time} ET · Games through{" "}
          {shortDay(edition.data_through)} · {edition.model}, version{" "}
          {edition.version}
          {edition.signed &&
            ` · Timestamped by ${edition.signed.by} on ${easternTime(edition.signed.at)} ET`}
        </p>
        <p>Sources: {edition.sources}</p>
      </footer>
    </>
  );
}

createRoot(document.querySelector("#root")).render(<App />);
