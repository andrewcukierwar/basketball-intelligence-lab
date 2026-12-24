import React, { useState } from "react";
import { Card } from "./card.jsx";
import { Lines } from "./charts.jsx";
import {
  percent,
  seasonName,
  shortDay,
  signed,
  Table,
  WindowPicker,
  WINDOWS,
} from "./lib.jsx";

const ARMS = {
  jalen: { name: "JALEN", className: "main" },
  elo: { name: "Simple Elo", className: "dark" },
  home: { name: "Home edge", className: "quiet" },
};
const NAMES = Object.fromEntries(
  Object.entries(ARMS).map(([key, arm]) => [key, arm.name]),
);
NAMES.joint = "BIL-Joint";
NAMES.close = "Closing line";

function Scores({ rows, title, games }) {
  const best = (key, dir) =>
    Math[dir > 0 ? "max" : "min"](...rows.map((r) => r[key]));
  const cell = (key, dir, show) => (r) =>
    show(r[key]) === show(best(key, dir)) ? (
      <b>{show(r[key])}</b>
    ) : (
      show(r[key])
    );
  return (
    <Table
      copy={{
        title,
        kind: "record",
        note: "Lower is better, except for winners picked.",
      }}
      rows={rows.map((r) => ({ ...r, id: r.key }))}
      columns={[
        {
          key: "key",
          title: "Forecast",
          text: true,
          show: (r) => NAMES[r.key],
        },
        {
          key: "rmse",
          title: "Margin RMSE",
          show: cell("rmse", -1, (v) => v.toFixed(2)),
        },
        {
          key: "log_loss",
          title: "Win log loss",
          show: cell("log_loss", -1, (v) => v.toFixed(3)),
        },
        {
          key: "brier",
          title: "Brier",
          show: cell("brier", -1, (v) => v.toFixed(3)),
        },
        {
          key: "winners",
          title: "Winners picked",
          show: cell("winners", 1, percent),
        },
        ...(rows.some((r) => r.right != null)
          ? [
              {
                key: "right",
                title: "W–L",
                help: "Games in which the forecast favored the winner, and the others",
                show: (r) => `${r.right}–${games - r.right}`,
              },
            ]
          : []),
      ]}
    />
  );
}

function Calibration({ bins }) {
  const width = 420,
    left = 44,
    height = 330,
    bottom = 38;
  const x = (v) => left + v * (width - left - 20),
    y = (v) => 10 + (1 - v) * (height - bottom - 10);
  return (
    <svg
      className="chart calibration"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label="Forecast against actual home win rates"
    >
      {[0, 0.25, 0.5, 0.75, 1].map((t) => (
        <g key={t}>
          <path
            className="grid"
            d={`M${left} ${y(t)}H${x(1)}M${x(t)} ${y(1)}V${y(0)}`}
          />
          <text x={left - 6} y={y(t) + 4} textAnchor="end">
            {percent(t)}
          </text>
          <text x={x(t)} y={height - 21} textAnchor="middle">
            {percent(t)}
          </text>
        </g>
      ))}
      <path className="reference" d={`M${x(0)} ${y(0)}L${x(1)} ${y(1)}`} />
      <text x={x(0.5)} y={height - 4} textAnchor="middle">
        Forecast chance of a home win
      </text>
      <text
        transform={`translate(10 ${y(0.5)}) rotate(-90)`}
        textAnchor="middle"
      >
        Home teams that won
      </text>
      {bins.map((b) => (
        <g key={b.from} className="main">
          <path
            className="error"
            d={`M${x(b.forecast)} ${y(b.low)}V${y(b.high)}`}
          />
          <circle
            className="mark"
            cx={x(b.forecast)}
            cy={y(b.actual)}
            r={3 + Math.sqrt(b.games) / 2.5}
          >
            <title>
              {b.games} games: forecast {percent(b.forecast)}, actual{" "}
              {percent(b.actual)}
            </title>
          </circle>
        </g>
      ))}
    </svg>
  );
}

function Market({ data }) {
  const priced = data?.windows && Object.values(data.windows);
  if (!data || !data.rows.length)
    return (
      <>
        <h2>Against the betting market</h2>
        <p className="note">
          No comparison yet: this section needs closing lines for at least 50
          finished games.
        </p>
      </>
    );
  const { gap } = data;
  return (
    <>
      <h2>Against the betting market</h2>
      <p>
        On the {data.games} games up to {shortDay(data.last)} that have a
        closing line, JALEN’s margin error is{" "}
        <b>
          {Math.abs(gap.rmse).toFixed(2)} points{" "}
          {gap.rmse > 0 ? "larger" : "smaller"}
        </b>{" "}
        than the line’s (95% range {signed(gap.low, 2)} to {signed(gap.high, 2)}
        ) over the whole season.
        {priced?.some((w) => w.rows.length)
          ? " The first table on this page has the line’s scores by period."
          : !priced &&
            " This comparison is from an earlier update than the rest of the page."}
      </p>
      <p className="note">
        This is not a fair race. JALEN uses injury reports from at least 30
        minutes before tip-off, while the closing line can use news up to the
        tip-off itself. The line is a yardstick only: it is looked up after the
        games, and no rating or forecast uses it. BILL shows totals over many
        games and never a single line.
        {data.without_line > 0 &&
          ` ${data.without_line} ${data.without_line === 1 ? "game has" : "games have"} no line and ${data.without_line === 1 ? "is" : "are"} left out for everyone.`}
      </p>
      <details>
        <summary>How often did the closing line’s chances come true?</summary>
        <section className="linked">
          <Calibration bins={data.calibration} />
          <p>
            The same chart as below, for the chances in the closing moneylines
            without the bookmaker’s cut. Groups of fewer than 10 games are not
            shown.
          </p>
        </section>
      </details>
    </>
  );
}

export function Record({ data }) {
  const [measure, setMeasure] = useState("rmse"),
    [all, setAll] = useState(false),
    [period, setPeriod] = useState("season");
  if (!data.games)
    return (
      <>
        <h1>Track Record</h1>
        <p>No finished games yet.</p>
      </>
    );
  const days =
    data.games > 100 ? data.running.filter((r) => r.games >= 50) : data.running;
  // Every row covers the same games. With the closing line, those are the games that have one.
  const own = data.windows?.[period] ?? data;
  const priced = data.market?.windows?.[period];
  const shown = priced?.rows.length ? priced : own;
  const without = new Set(shown === priced ? priced.unpriced : []);
  const listed = data.log.filter(
    (g) => g.date >= own.first && !without.has(g.game_id),
  );
  const log = all ? listed : listed.slice(0, 20);
  const left = data.played - data.games;
  const howMade = (sealed, games) =>
    sealed === games
      ? "All forecasts were saved before tip-off."
      : `${sealed} of ${games} forecasts were saved before tip-off. The others are REPLAYS, made later from information dated before each game.`;
  const made = howMade(data.sealed, data.games);
  const sealed = listed.filter((g) => g.sealed).length;
  return (
    <>
      <small>Track record · {seasonName(data.season)}</small>
      <h1>How good are the forecasts?</h1>
      <p className="lede">
        Every forecast of {data.games} games from {shortDay(data.first)} to{" "}
        {shortDay(data.last)}, scored against the final result.
      </p>
      <div className="disclosure">
        <b>
          {data.sealed
            ? `${data.sealed} of ${data.games} forecasts were saved before tip-off.`
            : "None of these forecasts were saved before tip-off."}
        </b>{" "}
        {data.sealed > 0 &&
          `Of those, ${data.signed} ${data.signed === 1 ? "has" : "have"} a timestamp from an outside service from before the scheduled tip-off, so any later change would show. `}
        {data.sealed < data.games &&
          `${data.sealed ? `The other ${data.games - data.sealed}` : "They"} ${data.games - data.sealed === 1 ? "was" : "were"} made later, using only ${data.past ? "information" : "games, ratings and injury reports"} dated before each game. `}
        {data.past
          ? "The model was built and tuned on past seasons, this one included, so its score here flatters it."
          : "The model was chosen partly on this season’s games, so its score here can flatter it a little."}
        {left > 0 &&
          ` ${left} finished ${left === 1 ? "game is" : "games are"} missing because the model has no forecast for ${left === 1 ? "it" : "them"}.`}
      </div>
      {data.windows && !data.past && (
        <div className="leg">
          <WindowPicker value={period} choose={setPeriod} />
        </div>
      )}
      <p>
        <b>{data.past ? "The whole season" : WINDOWS[period]}:</b> {shown.games}{" "}
        games, {shortDay(shown.first)} to {shortDay(shown.last)}. Every row is
        scored on the same games.
        {priced?.without_line > 0 &&
          shown === priced &&
          ` ${priced.without_line} without a closing line ${priced.without_line === 1 ? "is" : "are"} left out.`}
        {shown !== priced &&
          !data.past &&
          (priced
            ? " The closing line is left out here, because these totals could reveal the line of a few games."
            : " The closing line is not available for this update.")}
        {period === "week" && " A week is few games: small gaps mean little."}
      </p>
      <Card
        title={`Forecast errors in ${shown.games} games, ${shortDay(shown.first)} to ${shortDay(shown.last)}`}
        kind="record"
        made={howMade(sealed, listed.length)}
        range="Lower is better, except for winners picked. The errors have no range here."
        data={shown.rows}
      >
        <Scores
          title={`JALEN track record, ${WINDOWS[period].toLowerCase()}, ${shown.games} games, ${sealed} forecast before tip-off`}
          rows={shown.rows}
          games={shown.games}
        />
      </Card>
      <p className="note">
        Lower is better, except for winners picked. RMSE is the typical miss on
        the final margin, in points. Log loss and Brier punish confident win
        chances that turn out wrong. W–L counts the games in which a forecast
        favored the winner. <b>BIL-Joint</b> is JALEN’s simpler sister model,
        without game context. <b>Simple Elo</b> knows only past results.{" "}
        <b>Home edge</b> gives every home team the average margin of the last
        three seasons.{" "}
        {!data.past && (
          <>
            The <b>closing line</b> may use news up to tip-off.
          </>
        )}
      </p>
      {data.sealed_rows.length > 0 && (
        <>
          <h2>Only forecasts saved before tip-off</h2>
          <Scores
            title={`Forecasts saved before tip-off, ${data.sealed} games`}
            rows={data.sealed_rows}
          />
        </>
      )}
      {!data.past && (
        <>
          <Market data={data.market} />
          <p>
            How good are the player ratings themselves?{" "}
            <a href="/research/ratings">JALEN against other public ratings</a>{" "}
            is a separate test with different numbers.
          </p>
        </>
      )}
      <div className="bar">
        <h2>Error so far</h2>
        <label>
          Measure{" "}
          <select value={measure} onChange={(e) => setMeasure(e.target.value)}>
            <option value="rmse">Margin RMSE</option>
            <option value="log_loss">Win log loss</option>
          </select>
        </label>
      </div>
      <Card
        title={`${measure === "rmse" ? "Margin RMSE" : "Win log loss"} over all games so far`}
        kind="record"
        made={made}
        range="Lower is better. The errors have no range here."
        data={days}
      >
        <Lines
          label="Error over all games so far"
          days={days.map((r) => r.day)}
          format={(v, digits = measure === "rmse" ? 2 : 3) => v.toFixed(digits)}
          series={Object.entries(ARMS).map(([key, arm]) => ({
            key,
            ...arm,
            values: days.map((r) => r[measure][key]),
          }))}
        />
      </Card>
      <p className="note">
        Each point covers every game up to that day.{" "}
        {days.length < data.running.length &&
          "The chart starts after 50 games, because earlier averages jump around."}
      </p>
      <h2>When JALEN says 70%, does it happen 70% of the time?</h2>
      <section className="linked">
        <Card
          title="JALEN’s chances against what happened"
          kind="record"
          made={made}
          range="The bars are the 95% range for the true share of home wins in each group. Bigger dots hold more games."
          data={data.calibration}
        >
          <Calibration bins={data.calibration} />
        </Card>
        <p>
          Dots on the dashed line are perfect. Bigger dots hold more games. The
          bars are the 95% range for the true share of home wins in each group.
        </p>
      </section>
      <h2>
        Game by game
        {!data.past && `, ${WINDOWS[period].toLowerCase()}`}
      </h2>
      <Table
        rows={log.map((g) => ({ ...g, id: g.game_id }))}
        columns={[
          {
            key: "date",
            title: "Date",
            text: true,
            show: (g) => shortDay(g.date),
          },
          {
            key: "home",
            title: "Game",
            text: true,
            show: (g) => `${g.away} at ${g.home}`,
          },
          {
            key: "margin",
            title: "Home by, forecast",
            show: (g) => signed(g.margin),
          },
          {
            key: "chance",
            title: "Home win chance",
            show: (g) => percent(g.chance),
          },
          {
            key: "actual",
            title: "Home by, actual",
            show: (g) => signed(g.actual, 0),
          },
          {
            key: "sealed",
            title: "Saved before tip",
            show: (g) => (g.signed ? "Yes, signed" : g.sealed ? "Yes" : "No"),
          },
        ]}
      />
      {!all && listed.length > log.length && (
        <button className="more" onClick={() => setAll(true)}>
          Show all {listed.length} games
        </button>
      )}
    </>
  );
}
