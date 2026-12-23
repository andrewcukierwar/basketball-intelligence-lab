import React, { useState } from "react";
import { percent, shortDay, signed, Table } from "./lib.jsx";
import { useQuestion } from "./props.jsx";

const MOST = 12;
const money = (v) => `$${v.toFixed(1)}M`;
const swing = (v) => `${v < 0 ? "−" : "+"}$${Math.abs(v).toFixed(1)}M`;
const LINES = {
  cap: "over the salary cap",
  tax: "over the luxury tax",
  first_apron: "over the first apron",
  second_apron: "over the second apron",
};

const label = (start, year) =>
  `${start + year}–${String((start + year + 1) % 100).padStart(2, "0")}`;

function Range({ r, show = signed }) {
  return (
    <>
      {show(r.wins)}{" "}
      <em>
        {show(r.low)} to {show(r.high)}
      </em>
    </>
  );
}

function Who({ players, value, change, name, without = [] }) {
  return (
    <select
      aria-label={name}
      value={value}
      onChange={(e) => change(Number(e.target.value))}
    >
      {[...players]
        .sort((a, b) => a.name.localeCompare(b.name))
        .filter((p) => p.id === value || !without.includes(p.id))
        .map((p) => (
          <option key={p.id} value={p.id}>
            {p.name} ({p.team})
          </option>
        ))}
    </select>
  );
}

function Answer({ url, parts, children }) {
  const { data, error } = useQuestion(url, parts);
  if (error) return <p role="alert">No answer: {error}.</p>;
  return data ? children(data) : <p className="note">Working it out…</p>;
}

function Trade({ data }) {
  const { players, teams, season } = data;
  const first = players[0];
  const other = players.find((p) => p.team !== first.team);
  const [moves, setMoves] = useState([
    { who: first.id, to: other.team },
    { who: other.id, to: first.team },
  ]);
  const from = (who) => players.find((p) => p.id === who).team;
  const set = (i, m) => setMoves(moves.map((x, j) => (i === j ? m : x)));
  const taken = moves.map((m) => m.who);
  const next = players.find((p) => !taken.includes(p.id));
  return (
    <>
      <h2>Trade or sign</h2>
      <ul className="plainlist legs">
        {moves.map((m, i) => (
          <li className="leg" key={m.who}>
            <Who
              name="Player to move"
              players={players}
              value={m.who}
              without={taken}
              change={(who) =>
                set(i, { who, to: m.to === from(who) ? "" : m.to })
              }
            />
            <span>to</span>
            <select
              aria-label="New team"
              value={m.to}
              onChange={(e) => set(i, { ...m, to: e.target.value })}
            >
              <option value="">no team</option>
              {teams
                .filter((t) => t !== from(m.who))
                .map((t) => (
                  <option key={t}>{t}</option>
                ))}
            </select>
            <button
              aria-label="Remove"
              onClick={() => setMoves(moves.filter((_, j) => j !== i))}
            >
              ×
            </button>
          </li>
        ))}
      </ul>
      {moves.length < MOST && next && (
        <button
          className="more"
          onClick={() => setMoves([...moves, { who: next.id, to: "" }])}
        >
          Move another player
        </button>
      )}
      {moves.length > 0 && (
        <Answer
          url="/api/roster/trade"
          parts={moves.map((m) => ["move", `${m.who}:${m.to}`])}
        >
          {(made) => (
            <>
              <Table
                columns={[
                  { key: "id", title: "Team", text: true },
                  {
                    key: "points",
                    title: "Points a game",
                    show: (r) => (
                      <Range
                        r={{
                          wins: r.points,
                          low: r.points_low,
                          high: r.points_high,
                        }}
                      />
                    ),
                  },
                  {
                    key: "offense",
                    title: "Offense",
                    show: (r) => signed(r.offense),
                  },
                  {
                    key: "defense",
                    title: "Defense",
                    show: (r) => signed(r.defense),
                  },
                  {
                    key: "now",
                    title: "Wins, rest of season",
                    show: (r) => <Range r={r.now} />,
                  },
                ]}
                rows={made.teams.map((t) => ({ id: t.team, ...t }))}
              />
              <h3>Wins in a full season, if everyone stayed</h3>
              <Table
                columns={[
                  { key: "id", title: "Team", text: true },
                  ...made.teams[0].years.map((_, y) => ({
                    key: `y${y}`,
                    title: label(season, y + 1),
                    show: (r) => (
                      <>
                        <Range r={r.years[y]} />
                        <br />
                        <em>
                          Off. {signed(r.years[y].offense)}, def.{" "}
                          {signed(r.years[y].defense)}
                        </em>
                      </>
                    ),
                  })),
                ]}
                rows={made.teams.map((t) => ({ id: t.team, ...t }))}
              />
              {made.payrolls.map((p) => (
                <p key={p.team}>
                  {p.team} payroll: {money(p.before)} to {money(p.after)}
                  {p.over ? `, ${LINES[p.over]}` : ""}.
                </p>
              ))}
            </>
          )}
        </Answer>
      )}
      <p className="note">
        Ranges cover about eight cases in ten. In real mid-season moves since
        2016, teams changed by about two-thirds of what the players’ ratings and
        minutes say, so the numbers are cut by a third. In the last three
        seasons it was less, and the evidence was weak. Players keep their
        minutes, and replacements fill the rest. To sign someone for next
        season, move them and read the second table.
      </p>
    </>
  );
}

function Contract({ data, who, change }) {
  const p = data.players.find((x) => x.id === who);
  const start = (x) =>
    (x.pay.length
      ? x.pay
      : [1, 1.05, 1.1].map((g) => (g * x.fair).toFixed(1))
    ).map(String);
  const [pay, setPay] = useState(() => start(p));
  const [spend, setSpend] = useState(110),
    [growth, setGrowth] = useState(7);
  return (
    <>
      <h2>Contract</h2>
      <div className="leg">
        <Who
          name="Player under contract"
          players={data.players}
          value={who}
          change={(id) => {
            change(id);
            setPay(start(data.players.find((x) => x.id === id)));
          }}
        />
      </div>
      <div className="leg">
        {pay.map((v, i) => (
          <label key={i}>
            {label(data.season, i)}
            <br />
            <input
              aria-label={`Salary ${label(data.season, i)}, millions`}
              type="number"
              min="0"
              step="0.1"
              value={v}
              onChange={(e) =>
                setPay(pay.map((x, j) => (i === j ? e.target.value : x)))
              }
            />
          </label>
        ))}
        {pay.length < 6 && (
          <button onClick={() => setPay([...pay, pay[pay.length - 1]])}>
            Add a year
          </button>
        )}
        {pay.length > 1 && (
          <button onClick={() => setPay(pay.slice(0, -1))}>Drop a year</button>
        )}
      </div>
      <Answer
        url="/api/roster/deal"
        parts={[
          ["player", who],
          ...pay.map((v) => ["pay", v || 0]),
          ["spend", (spend || 0) / 100],
          ["growth", (growth || 0) / 100],
        ]}
      >
        {(made) => (
          <>
            <p>
              <strong className="big">{swing(made.surplus)}</strong>{" "}
              {made.surplus < 0 ? "more pay than play" : "more play than pay"}{" "}
              over {made.years.length}{" "}
              {made.years.length === 1 ? "season" : "seasons"}
            </p>
            <Table
              columns={[
                { key: "id", title: "Season", text: true },
                {
                  key: "wins",
                  title: "Wins added",
                  help: "Above a replacement, in a full season with the usual absences",
                  show: (r) => <Range r={r} show={(v) => v.toFixed(1)} />,
                },
                { key: "fair", title: "Worth", show: (r) => money(r.fair) },
                {
                  key: "salary",
                  title: "Salary",
                  show: (r) => money(r.salary),
                },
                {
                  key: "surplus",
                  title: "Difference",
                  show: (r) => (
                    <Range
                      r={{
                        wins: r.surplus,
                        low: r.surplus_low,
                        high: r.surplus_high,
                      }}
                      show={swing}
                    />
                  ),
                },
                {
                  key: "per_win",
                  title: "Per win",
                  show: (r) => (r.per_win === null ? "–" : money(r.per_win)),
                },
                {
                  key: "of_cap",
                  title: "Of the cap",
                  show: (r) => percent(r.of_cap),
                },
              ]}
              rows={made.years.map((r) => ({
                id: label(data.season, r.year),
                ...r,
              }))}
            />
            <p className="note">
              A win costs {money(made.market)} this season if all teams together
              spend{" "}
              <input
                aria-label="Spending, percent of the cap"
                type="number"
                min="50"
                max="200"
                value={spend}
                onChange={(e) => setSpend(e.target.value)}
              />
              % of the cap, growing{" "}
              <input
                aria-label="Growth, percent a year"
                type="number"
                min="0"
                max="10"
                value={growth}
                onChange={(e) => setGrowth(e.target.value)}
              />
              % a year. Both are assumptions you can change.{" "}
              {data.salaries
                ? "Salaries come from your own file."
                : "BILL has no salary data: it starts from what the player is worth, up to the largest contract allowed. Type the real salaries."}{" "}
              Wins added are taken from the ratings in full, without the cut
              used for trades. A new contract for {p.name} could start at{" "}
              {money(made.largest)} at most at today’s cap, without award
              bonuses.
            </p>
          </>
        )}
      </Answer>
    </>
  );
}

function Rest({ data, who, change }) {
  const [days, setDays] = useState(5),
    [pairs, setPairs] = useState(false),
    [all, setAll] = useState(false);
  return (
    <>
      <h2>Rest days</h2>
      <div className="leg">
        <Who
          name="Player to rest"
          players={data.players}
          value={who}
          change={change}
        />
        <label>
          Games off{" "}
          <input
            aria-label="Games off"
            type="number"
            min="0"
            max="82"
            value={days}
            onChange={(e) => setDays(e.target.value)}
          />
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={pairs}
            onChange={(e) => setPairs(e.target.checked)}
          />{" "}
          One night of every back-to-back
        </label>
      </div>
      <Answer
        url="/api/roster/rest"
        parts={[
          ["player", who],
          ["days", days || 0],
          ["one_night", pairs],
        ]}
      >
        {(made) => (
          <>
            <p>
              Resting {made.rested} {made.rested === 1 ? "game" : "games"} costs
              about <strong>{made.cost.toFixed(2)} wins</strong>. Average games
              would cost {made.usual.toFixed(2)}, and the most important ones{" "}
              {made.worst.toFixed(2)}.
            </p>
            <Table
              columns={[
                {
                  key: "date",
                  title: "Game",
                  text: true,
                  show: (r) =>
                    `${shortDay(r.date)} ${r.home ? "vs" : "at"} ${r.opponent}`,
                },
                {
                  key: "rest",
                  title: "Rest",
                  text: true,
                  show: (r) => (r.rest ? <strong>Rest</strong> : ""),
                },
                { key: "win", title: "Win", show: (r) => percent(r.win) },
                {
                  key: "cost",
                  title: "Cost",
                  help: "Drop in the chance to win without the player",
                  show: (r) => `${(100 * r.cost).toFixed(1)} pts`,
                },
                {
                  key: "why",
                  title: "Schedule",
                  text: true,
                  show: (r) =>
                    [
                      r.second
                        ? "second night"
                        : r.first
                          ? "first of two nights"
                          : "",
                      r.dense ? "4 games in 6 days" : "",
                    ]
                      .filter(Boolean)
                      .join(", "),
                },
              ]}
              rows={made.games
                .filter((g) => all || g.rest)
                .map((g) => ({ id: g.game, ...g }))}
            />
            <button className="more" onClick={() => setAll(!all)}>
              {all
                ? "Show only the rest days"
                : `Show all ${made.games.length} games`}
            </button>
          </>
        )}
      </Answer>
      <p className="note">
        The plan picks the games where the player’s absence changes the chance
        to win least. It does not count any gain in health, because we have not
        measured one. The 65-game rule for awards is not considered.
      </p>
    </>
  );
}

function Picks({ data }) {
  const [all, setAll] = useState(false);
  const rows = data.picks.map((v, i) => ({
    id: i + 1,
    v,
    sum: v.reduce((a, b) => a + b, 0),
  }));
  return (
    <>
      <h2>First-round picks</h2>
      <Table
        columns={[
          { key: "id", title: "Pick", text: true },
          ...[0, 1, 2, 3].map((y) => ({
            key: `y${y}`,
            title: `Year ${y + 1}`,
            show: (r) => r.v[y].toFixed(1),
          })),
          { key: "sum", title: "Four years", show: (r) => r.sum.toFixed(1) },
        ]}
        rows={rows.filter((_, i) => all || i < 5 || i % 5 === 4)}
      />
      <button className="more" onClick={() => setAll(!all)}>
        {all ? "Show fewer" : "Show all 30"}
      </button>
      <p className="note">
        Average wins above a replacement of the {data.drafted.drafted}{" "}
        first-round picks of {data.drafted.from} to {data.drafted.to}, smoothed.
        Players who never played count as zero. Single picks differ widely from
        the average.
      </p>
    </>
  );
}

export function Roster({ data }) {
  const [who, setWho] = useState(data.players[0].id);
  return (
    <>
      <small>Research · Trades, contracts and rest</small>
      <h1>What is that player worth?</h1>
      <p className="lede">
        JALEN ratings and expected minutes, turned into wins, now and up to five
        years ahead.
      </p>
      <Trade data={data} />
      <Contract key="contract" data={data} who={who} change={setWho} />
      <Rest data={data} who={who} change={setWho} />
      <Picks data={data} />
    </>
  );
}
