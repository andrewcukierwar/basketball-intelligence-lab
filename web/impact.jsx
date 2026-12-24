import React, { useState } from "react";
import { shortDay, Table, WindowPicker, WINDOWS } from "./lib.jsx";

const BOARDS = {
  daily: {
    name: "Updated every morning",
    about:
      "Each game uses the ratings as they stood that morning, before any of the day’s games.",
    saved:
      "Its ratings were computed later with today’s model, each from games before that day only, while HIB saved most others on the morning itself.",
  },
  preseason: {
    name: "Before the season",
    about:
      "Every game uses the ratings from before opening night, which never change.",
    saved:
      "Its ratings were computed later with today’s model, from games before the season only. HIB also collected some of the others later, from archives or from the maker’s current model.",
  },
};

const range = (t, digits) => (
  <>
    {t.value.toFixed(digits)}{" "}
    <em>
      {t.interval[0].toFixed(digits)} to {t.interval[1].toFixed(digits)}
    </em>
  </>
);

/** Margin RMSE from HIB's per-game file, next to forecasts made before tip-off. */
function Margins({ held }) {
  const [period, setPeriod] = useState("season");
  if (!held.margins)
    return (
      <>
        <h2>Margin error, game by game</h2>
        <p className="note">
          Not available for this update
          {held.margins_why ? `: ${held.margins_why}` : ""}.
        </p>
      </>
    );
  const data = held.margins[period];
  const daily = held.boards.daily;
  const known = Object.fromEntries(
    [...daily.rows, ...daily.reference].map((r) => [r.id, r]),
  );
  const about = {
    jalen: { name: "JALEN*", ours: true },
    pregame: { name: "BILL full pregame (T−30)", early: true },
    close: { name: "Vegas close", early: true },
  };
  const rows = data.rows
    .map((r) => ({ ...known[r.id], ...about[r.id], ...r }))
    .sort((a, b) => a.rmse - b.rmse);
  const priced = data.rows.some((r) => r.id === "close");
  return (
    <>
      <h2>Margin error, game by game (daily ratings)</h2>
      <div className="disclosure">
        <b>Two kinds of rows, not one race.</b> The ratings are scored with the
        minutes players <b>really played</b>, known only after the game, and
        with a scale and home edge fitted to the season’s results. The rows in{" "}
        <i>italics</i> use only information from before the game: BILL’s
        forecast with what was known 30 minutes before tip-off, and the closing
        betting line. They have neither advantage.
      </div>
      <div className="leg">
        <WindowPicker value={period} choose={setPeriod} />
      </div>
      <p>
        <b>{WINDOWS[period]}:</b> {data.games} games
        {data.games > 0 &&
          `, ${shortDay(data.first)} to ${shortDay(data.last)}`}
        . Every row is scored on the same games.
        {data.left_out > 0 &&
          ` ${data.left_out} more on HIB ${data.left_out === 1 ? "is" : "are"} left out because a row lacks ${data.left_out === 1 ? "it" : "them"}.`}
        {!priced && " The closing line is not available here."}
        {period === "week" && " A week is few games: small gaps mean little."}
      </p>
      <Table
        copy={{
          title: `Margin RMSE on Hoop Impact Bench's games, ${WINDOWS[period].toLowerCase()}, ${data.games} games`,
          kind: "record",
          note: "Lower is better. Ratings use the minutes really played and a scale fitted to the season; BILL full pregame and Vegas close use pregame information only. Data: hoopimpactbench.org, LUMA Basketball Research, CC BY 4.0. JALEN is scored by BILL, not an official submission.",
        }}
        selected="jalen"
        rows={rows}
        columns={[
          {
            key: "name",
            title: "Rating or forecast",
            text: true,
            show: (r) =>
              r.ours ? (
                <b>{r.name}</b>
              ) : r.early ? (
                <i>{r.name}</i>
              ) : r.url ? (
                <a href={r.url} title={r.maker}>
                  {r.name}
                </a>
              ) : (
                <span title={r.description}>{r.name}</span>
              ),
          },
          {
            key: "rmse",
            title: "Margin RMSE",
            help: "Typical miss on the final margin, in points. Lower is better",
            show: (r) => r.rmse.toFixed(2),
          },
          {
            key: "minutes",
            title: "Minutes",
            text: true,
            show: (r) => (r.early ? <i>Pregame</i> : "Really played"),
          },
        ]}
      />
      <p className="note">
        This table always uses the daily ratings. Where BILL saved no forecast
        before tip-off, its pregame row is a replay, made later from information
        dated before the game; the <a href="/track-record">Track Record</a> says
        how many were saved. The scale is fitted once to all of the season’s
        games, as in HIB’s own file, also for the shorter periods. HIB leaves
        out games for which it saved no ratings before tip-off, so it can have
        fewer games than the <a href="/track-record">Track Record</a>.
      </p>
    </>
  );
}

export function Impact({ data }) {
  const [chosen, choose] = useState("daily");
  const held = data.board;
  const heading = (
    <>
      <small>Research / Player ratings compared</small>
      <h1>Which player rating explains games best?</h1>
    </>
  );
  if (!held)
    return (
      <>
        {heading}
        <p>
          No comparison yet. It appears once the results of{" "}
          <a href="https://hoopimpactbench.org/">Hoop Impact Bench</a> have been
          fetched.
        </p>
      </>
    );
  const board = held.boards[chosen];
  const net = (r) => r.tests.net_rmse_centered;
  const others = [
    ...board.rows,
    ...board.reference.map((r) => ({ ...r, reference: true })),
  ];
  const rows = [
    ...others,
    ...(board.jalen
      ? [{ ...board.jalen, id: "jalen", name: "JALEN", ours: true }]
      : []),
  ].sort((a, b) => net(a).value - net(b).value);
  return (
    <>
      {heading}
      <p className="lede">
        JALEN’s player ratings on the rules and games of{" "}
        <a href={held.url}>Hoop Impact Bench</a>, an open test by LUMA
        Basketball Research.
      </p>
      <div className="disclosure">
        <b>These are not forecasts.</b> After each game, every player’s rating
        counts for the minutes he really played. Nobody knows those minutes
        before tip-off, so do not compare these numbers with the{" "}
        <a href="/track-record">Track Record</a>, which scores forecasts made in
        advance.
      </div>
      <div className="leg">
        <label>
          Ratings{" "}
          <select value={chosen} onChange={(e) => choose(e.target.value)}>
            {Object.entries(BOARDS).map(([key, b]) => (
              <option key={key} value={key}>
                {b.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p>
        {BOARDS[chosen].about} {board.games} games, {shortDay(board.first_game)}{" "}
        to {shortDay(board.scored_through)}.
      </p>
      <Table
        copy={{
          title: `Player ratings on Hoop Impact Bench (${BOARDS[chosen].name.toLowerCase()})`,
          kind: "record",
          note: "Net error: lower is better. JALEN is scored by BILL on HIB's rules; it is not an official submission. Data: hoopimpactbench.org, LUMA Basketball Research, CC BY 4.0.",
        }}
        selected="jalen"
        rows={rows}
        columns={[
          {
            key: "name",
            title: "Rating",
            text: true,
            show: (r) =>
              r.ours ? (
                <b>JALEN*</b>
              ) : r.reference ? (
                <i title={r.description}>{r.name}</i>
              ) : (
                <a href={r.url} title={r.maker}>
                  {r.name}
                </a>
              ),
          },
          {
            key: "net",
            title: "Net error",
            help: "Average miss against each team’s margin, adjusted for opponents, per 100 possessions. Lower is better",
            show: (r) => range(net(r), 2),
          },
          {
            key: "rank",
            title: "Rank range",
            show: (r) => {
              const rank = !r.ours && !r.reference && net(r).rank;
              return rank
                ? rank[0] === rank[1]
                  ? rank[0]
                  : `${rank[0]}–${rank[1]}`
                : "–";
            },
          },
          {
            key: "r2",
            title: "Game R²",
            help: "Share of the variation in final margins that the ratings explain. Higher is better",
            show: (r) => range(r.tests.margin_r2, 3),
          },
          {
            key: "r",
            title: "Win % r",
            help: "Correlation between team ratings and win percentage. Higher is better",
            show: (r) => range(r.tests.winpct_r, 2),
          },
          {
            key: "record",
            title: "W–L",
            help: "How often the team with the higher rating won",
            show: (r) => (r.record ? `${r.record.w}–${r.record.l}` : "–"),
          },
        ]}
      />
      <p className="note">
        {board.jalen ? (
          <>
            <b>
              * JALEN is scored locally on HIB’s harness (not yet an official
              HIB submission).
            </b>{" "}
            {BOARDS[chosen].saved} The model was also chosen partly on this
            season’s games. Both can flatter JALEN. It rates players for{" "}
            {(100 * board.jalen.coverage).toFixed(2)}% of the minutes; HIB’s
            rule sets everyone else to −2.
          </>
        ) : (
          <b>JALEN’s row is missing today: {board.why}.</b>
        )}
      </p>
      <p className="note">
        <b>Net error</b> ranks the table: how far each team’s rating, built from
        its players, is from the team’s real margin per 100 possessions after
        adjusting for opponents. Each rating is first shifted so that the
        average team is zero. The small numbers are 90% ranges; where they
        overlap a lot, the games so far do not separate two ratings. HIB’s rank
        ranges leave out JALEN. Rows in <i>italics</i> are reference points.
      </p>
      <Margins held={held} />
      <p className="note">
        Results and game data: <a href={held.url}>Hoop Impact Bench</a>, LUMA
        Basketball Research,{" "}
        <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>.
        BILL added the JALEN and pregame rows and left out some columns. HIB
        last updated {shortDay(board.updated_utc.slice(0, 10))}.
        {held.fetch_failed &&
          " HIB could not be reached at the last update, so this is an older copy."}
      </p>
    </>
  );
}
