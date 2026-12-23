import React, { useState } from "react";
import { Card } from "./card.jsx";
import { shortDay, signed, Table } from "./lib.jsx";

const player = {
  key: "name",
  title: "Player",
  text: true,
  show: (r) => <a href={`/players/${r.id}`}>{r.name}</a>,
};
const team = {
  key: "team",
  title: "Team",
  text: true,
  show: (r) => r.team ?? "—",
};
const number = (key, title, digits) => ({
  key,
  title,
  show: (r) => signed(r[key], digits),
});
const STATUS = {
  none: "Not listed",
  available: "Available",
  probable: "Probable",
  questionable: "Questionable",
  doubtful: "Doubtful",
  out: "Out",
};

function Two({ titles, lists, columns }) {
  return (
    <div className="halves">
      {titles.map((title, i) => (
        <div key={title}>
          <h3>{title}</h3>
          {lists[i].length ? (
            <Table columns={columns} rows={lists[i]} />
          ) : (
            <p>Nobody.</p>
          )}
        </div>
      ))}
    </div>
  );
}

const depends = [
  player,
  team,
  {
    key: "game",
    title: "Game",
    text: true,
    show: (r) => (
      <a href={`/forecasts/${r.game}`}>
        {r.away} – {r.home}
      </a>
    ),
  },
  {
    key: "status",
    title: "Injury report",
    text: true,
    show: (r) => STATUS[r.status],
  },
  number("margin", "Points"),
  {
    key: "chance",
    title: "Win chance",
    show: (r) => `${signed(100 * r.chance, 0)} pts`,
  },
];

export function Movers({ data }) {
  const [days, setDays] = useState("14");
  const { moves, box, swings, hindsight } = data;
  const now = moves[days];
  const early = Object.keys(moves).filter((d) => !moves[d].players);
  const replay = swings.most.some((r) => r.made === "after");
  return (
    <>
      <small>JALEN · {shortDay(data.day)}</small>
      <h1>Movers and surprises</h1>
      <p className="lede">
        What stands out in today’s edition. Only the {data.players} players with{" "}
        {data.regular}+ minutes and a rating about as certain as other regulars’
        count, except in tonight’s games.
      </p>
      <section>
        <div className="bar">
          <h2>Whose rating moved most</h2>
          <div role="group" aria-label="Window">
            {Object.keys(moves).map((d) => (
              <button
                key={d}
                aria-pressed={d === days}
                onClick={() => setDays(d)}
              >
                {d} days
              </button>
            ))}
          </div>
        </div>
        {early.includes(days) ? (
          <p>The season is not {days} days old yet.</p>
        ) : (
          <Card
            title={`Biggest rating changes since ${shortDay(now.since)}`}
            kind="estimate"
            range={`Points per 100 possessions. ${now.players} players with ${data.regular}+ minutes. “±” is the 95% range of today’s rating and not of the change.`}
            data={now}
          >
            <Two
              titles={["Up", "Down"]}
              lists={[now.up, now.down]}
              columns={[
                player,
                team,
                number("before", shortDay(now.since)),
                number("net", "Now"),
                {
                  key: "net_sd",
                  title: "±",
                  show: (r) => (1.96 * r.net_sd).toFixed(1),
                },
                {
                  key: "change",
                  title: "Change",
                  show: (r) => <b>{signed(r.change)}</b>,
                },
              ]}
            />
          </Card>
        )}
        <p className="note">
          <b>Looking ahead.</b> JALEN’s rating before today’s games against its
          rating that morning. Most changes are smaller than the doubt about the
          rating itself. Players without a rating back then are left out.
        </p>
      </section>
      <section>
        <h2>Better or worse than the box score</h2>
        <Card
          title="Players whose teams do better or worse than their box scores say"
          kind="estimate"
          range={`Points per 100 possessions. A rating is typically within ±${data.typical.rating} (95% range), so small gaps mean little.`}
          data={box}
        >
          <Two
            titles={["Better", "Worse"]}
            lists={[box.above, box.below]}
            columns={[
              player,
              team,
              number("box", "Box score"),
              {
                key: "on_court",
                title: "On court",
                show: (r) => <b>{signed(r.on_court)}</b>,
              },
              number("net", "Rating"),
            ]}
          />
        </Card>
        <p className="note">
          <b>Looking ahead.</b> “Box score” is what JALEN would say from stats
          alone. “On court” is what it adds because the team did better or worse
          with this player than the box scores of all ten explain. The two add
          up to the rating.
        </p>
      </section>
      <section>
        <h2>Who tonight’s games depend on</h2>
        {swings.most.length ? (
          <>
            <Card
              title={`Who the games of ${shortDay(data.day)} depend on`}
              kind="estimate"
              made={
                replay
                  ? "Some of these forecasts were made after tip-off (REPLAY)."
                  : swings.most.some((r) => r.made === "unproven")
                    ? "Made by hand, so not proven to be from before tip-off."
                    : "Forecasts made before tip-off."
              }
              range="The gap between two forecasts. The final margin itself misses the forecast by about 14 points."
              data={swings}
            >
              <Table columns={depends} rows={swings.most} />
            </Card>
            <h3>Still undecided</h3>
            {swings.undecided.length ? (
              <Table columns={depends} rows={swings.undecided} />
            ) : (
              <p>
                Nobody who is probable, questionable or doubtful would move a
                forecast.
              </p>
            )}
          </>
        ) : (
          <p>No games today.</p>
        )}
        <p className="note">
          <b>Looking ahead.</b> The team’s forecast margin and win chance if the
          player is available, less the same if they are out. Everyone else
          stays as listed. For someone who is out, it is what the absence costs.
          “Pts” are percentage points. Open the game to change more.
        </p>
      </section>
      <section className="hindsight">
        <h2>Hindsight: who had the most luck</h2>
        <p>
          What happened in finished games. It is not a rating or a forecast, and
          nothing above uses it.
        </p>
        <Card
          title="Most and least luck this season"
          kind="hindsight"
          range={`Points per 100 possessions. Impact on results is typically within ±${data.typical.impact} (95% range).`}
          data={hindsight}
        >
          <Two
            titles={["Lucky", "Unlucky"]}
            lists={[hindsight.lucky, hindsight.unlucky]}
            columns={[
              player,
              team,
              number("raw", "Results"),
              {
                key: "luck",
                title: "Luck",
                show: (r) => <b>{signed(r.luck)}</b>,
              },
              number("adjusted", "Without"),
            ]}
          />
        </Card>
        <p className="note">
          “Results” is the impact on results in points per 100 possessions, and
          “Without” is the same without the luck. Luck is mostly how well others
          shot threes and free throws while this player was on court.
        </p>
      </section>
    </>
  );
}
