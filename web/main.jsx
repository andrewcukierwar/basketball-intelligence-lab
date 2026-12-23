import React, { useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";
const routes = {
  "/": "Players",
  "/teams": "Teams",
  "/forecasts": "Forecasts",
  "/track-record": "Track Record",
  "/research": "Research",
};
const path = location.pathname;
const fmt = (n) => (n > 0 ? "+" : "") + n.toFixed(1);
function Spark({ history }) {
  const low = Math.min(...history),
    span = Math.max(...history) - low || 1;
  return (
    <svg width="94" height="26" aria-label="30-day impact">
      <polyline
        stroke="currentColor"
        strokeWidth="2"
        fill="none"
        points={history
          .map(
            (v, i) =>
              `${2 + (i * 90) / (history.length - 1)},${23 - (20 * (v - low)) / span}`,
          )
          .join(" ")}
      />
    </svg>
  );
}
function Plot({ players, current, select }) {
  const limit = Math.max(
    2,
    ...players.flatMap((p) => [Math.abs(p.projection), Math.abs(p.impact)]),
  );
  const bound = Math.ceil(limit / 2) * 2;
  const x = (v) => 190 + (145 * v) / bound,
    y = (v) => 119 - (100 * v) / bound;
  return (
    <svg
      className="plot"
      viewBox="0 0 360 264"
      aria-label="Season impact versus projection"
    >
      {[-bound, -bound / 2, 0, bound / 2, bound].map((t) => (
        <g key={t}>
          <path d={`M45 ${y(t)}H335 M${x(t)} 19V219`} stroke="var(--stone)" />
          <text x="36" y={y(t) + 4} textAnchor="end">
            {t}
          </text>
          <text x={x(t)} y="235" textAnchor="middle">
            {t}
          </text>
        </g>
      ))}
      <path d="M45 219L335 19" stroke="currentColor" strokeDasharray="4 4" />
      <text transform="translate(11 119) rotate(-90)" textAnchor="middle">
        Season impact
      </text>
      <text x="190" y="256" textAnchor="middle">
        Preseason projection
      </text>
      {players.map((p) => (
        <circle
          key={p.id}
          role="button"
          tabIndex="0"
          aria-label={p.name}
          aria-pressed={current === p}
          cx={x(p.projection)}
          cy={y(p.impact)}
          r={current === p ? 8 : 6}
          onClick={() => select(p)}
          onKeyDown={(e) => {
            if (["Enter", " "].includes(e.key)) {
              e.preventDefault();
              select(p);
            }
          }}
        >
          <title>
            {p.name} · {fmt(p.impact)}
          </title>
        </circle>
      ))}
    </svg>
  );
}
function Spotlight({ p, profile = false }) {
  return (
    <aside aria-live="polite">
      <small>
        {profile ? "Player profile" : "Player spotlight"} · {p.team} /{" "}
        {p.position}
      </small>
      <h2>{p.name}</h2>
      {[
        ["Preseason projection", p.projection],
        ["Season impact", p.impact],
        ["Change", p.change],
      ].map(([label, value]) => (
        <div key={label}>
          {label}
          <strong>{fmt(value)}</strong>
        </div>
      ))}
      {profile ? (
        <Spark history={p.history} />
      ) : (
        <a href={"/players/" + p.id}>View profile →</a>
      )}
    </aside>
  );
}
const columns = {
  rank: "Rank",
  name: "Player",
  team: "Team",
  offense: "Offense",
  defense: "Defense",
  impact: "Impact",
  projection: "Projection",
  change: "Change",
};
function Players({ players }) {
  const [id, setId] = useState(null),
    [query, filter] = useState(""),
    [[key, dir], sort] = useState(["impact", -1]);
  const rows = players
    .filter((p) =>
      `${p.name} ${p.team}`.toLowerCase().includes(query.trim().toLowerCase()),
    )
    .sort(
      (a, b) =>
        dir *
        (typeof a[key] === "string"
          ? a[key].localeCompare(b[key])
          : a[key] - b[key]),
    );
  const current = rows.find((p) => p.id === id) ?? rows[0];
  return (
    <>
      <small>JALEN / Player analysis</small>
      <h1>Who’s beating their projection?</h1>
      <p>
        Above the dashed line, players are outperforming expectations. Select a
        dot or row to compare points per 100 possessions.
      </p>
      {current && (
        <section>
          <Plot players={rows} current={current} select={(p) => setId(p.id)} />
          <Spotlight p={current} />
        </section>
      )}
      <div className="bar">
        <h2>JALEN Player Ratings</h2>
        <input
          type="search"
          aria-label="Filter players"
          placeholder="Player or team"
          value={query}
          onChange={(e) => filter(e.target.value)}
        />
      </div>
      {!current ? (
        <p>No matching players.</p>
      ) : (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                {Object.entries(columns).map(([k, title]) => (
                  <th
                    key={k}
                    aria-sort={
                      key === k
                        ? dir === 1
                          ? "ascending"
                          : "descending"
                        : "none"
                    }
                  >
                    <button
                      onClick={() =>
                        sort([
                          k,
                          key === k
                            ? -dir
                            : ["name", "team", "rank"].includes(k)
                              ? 1
                              : -1,
                        ])
                      }
                    >
                      {title}
                      {key === k ? (dir === 1 ? " ↑" : " ↓") : ""}
                    </button>
                  </th>
                ))}
                <th>30 days</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p) => (
                <tr
                  key={p.id}
                  className={current === p ? "selected" : ""}
                  onClick={() => setId(p.id)}
                >
                  {Object.keys(columns).map((k) => (
                    <td key={k}>
                      {k === "name" ? (
                        <button aria-pressed={current === p}>{p.name}</button>
                      ) : ["rank", "team"].includes(k) ? (
                        p[k]
                      ) : (
                        fmt(p[k])
                      )}
                    </td>
                  ))}
                  <td>
                    <Spark history={p.history} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
function Record({ record }) {
  return (
    <>
      <h1>Track Record</h1>
      <p>
        Illustrative only · {record.games} fictional games. No sealed forecasts
        have been scored here.
      </p>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>Model</th>
              <th>Margin RMSE</th>
              <th>Win log loss</th>
              <th>Predicted home wins</th>
              <th>Actual home wins</th>
            </tr>
          </thead>
          <tbody>
            {record.rows.map((r) => (
              <tr key={r.model}>
                <td>{r.model}</td>
                <td>{r.rmse}</td>
                <td>{r.loss}</td>
                <td>{r.expected}%</td>
                <td>{r.observed}%</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p>
        Lower errors are better. Compare predicted and observed home win rates
        for overall calibration. Home +2 always picks the home team by two
        points.
      </p>
    </>
  );
}
function App({ data }) {
  const players = [...data.players]
    .sort((a, b) => b.impact - a.impact)
    .map((p, i) => ({ ...p, rank: i + 1, change: p.impact - p.projection }));
  const profile = players.find((p) => path === `/players/${p.id}`);
  return (
    <>
      <header>
        <a className="logo" href="/">
          BILL
        </a>
        <b>Basketball Intelligence Learning Lab</b>
        <small>2026–27 season · JALEN · {data.source}</small>
      </header>
      <nav>
        {Object.entries(routes).map(([url, label]) => (
          <a
            key={url}
            aria-current={path === url ? "page" : undefined}
            href={url}
          >
            {label}
          </a>
        ))}
      </nav>
      <main>
        {path === "/" ? (
          <Players players={players} />
        ) : path === "/track-record" ? (
          <Record record={data.record} />
        ) : profile ? (
          <Spotlight profile p={profile} />
        ) : (
          <h1>
            {routes[path] ? routes[path] + " · Coming soon" : "Page not found"}
          </h1>
        )}
      </main>
      <footer>
        <b>JALEN</b> · Joint Adaptive Latent Estimation of Net Impact
        <br />
        Impact combines offense and defense per 100 possessions. Change is
        impact minus preseason projection.
        <p>
          Source: {data.source} · {data.version} · Snapshot: {data.updated}
        </p>
      </footer>
    </>
  );
}
const root = createRoot(document.querySelector("#root"));
root.render("Loading edition…");
fetch("/api/edition")
  .then((r) => {
    if (!r.ok) throw Error();
    return r.json();
  })
  .then((data) => root.render(<App data={data} />))
  .catch(() => root.render("Edition unavailable. Check the local BILL API."));
