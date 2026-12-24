import React, { useMemo, useState } from "react";
import { Card } from "./card.jsx";
import { ticks } from "./charts.jsx";
import { seasonName, signed, Table, YEAR } from "./lib.jsx";
import {
  aged,
  followed,
  isOpen,
  nearest,
  open,
  place,
  YEARS,
} from "./styles.js";

const FAMILY = ["#0a4fb3", "#e8690b", "#475569"];
const GRAY = "#8a7f69";
const RATING = ["#e8690b", "#f2b98a", "#b9b3a5", "#7fa9d3", "#0a4fb3"];
const AGES = ["#a9c6e4", "#6f9fcf", "#3a78b8", "#0a4fb3", "#0d1220"];
const COLORS = {
  type: { name: "Player type" },
  net: {
    name: "Rating",
    shades: RATING,
    edges: [-3, -1, 1, 3],
    says: ["under −3", "−3 to −1", "−1 to +1", "+1 to +3", "over +3"],
  },
  age: {
    name: "Age",
    shades: AGES,
    edges: [22, 25, 29, 33],
    says: ["under 22", "22–24", "25–28", "29–32", "33 or older"],
  },
};
const season = seasonName;
const RATED = 2016; // the first season with ratings, and with pages of its own
const bin = (edges, v) => edges.filter((e) => v >= e).length;
const feet = (v) => {
  const whole = Math.round(v);
  return `${Math.floor(whole / 12)}′${whole % 12}″`;
};

function colorOf(data, by) {
  if (by === "type") return (r) => FAMILY[data.families.indexOf(r.type.family)];
  const { edges, shades } = COLORS[by];
  return (r) => (r[by] == null ? GRAY : shades[bin(edges, r[by])]);
}

const ratedNote = (shown) =>
  shown.some((r) => r.net != null)
    ? " The colors are JALEN’s ratings; their uncertainty is not shown."
    : " None of the players shown has a rating.";

function Legend({ data, by, shown }) {
  const listed =
    by === "type"
      ? data.families.map((name, i) => [name, FAMILY[i]])
      : COLORS[by].says.map((name, i) => [name, COLORS[by].shades[i]]);
  if (by !== "type" && shown.some((r) => r[by] == null))
    listed.push([by === "net" ? "no rating" : "age not known", GRAY]);
  return (
    <figcaption className="legend">
      <b>{COLORS[by].name + (by === "net" ? ", points per 100" : "")}</b>
      {listed.map(([name, color]) => (
        <span key={name} style={{ "--series": color }}>
          {name}
        </span>
      ))}
    </figcaption>
  );
}

function StyleMap({ data, every, shown, color, target, near, choose, by }) {
  const [over, setOver] = useState(null);
  const narrow = window.innerWidth < 700;
  const width = narrow ? 380 : 640,
    height = narrow ? 400 : 500,
    pad = 24;
  const [left, right, low, high] = useMemo(() => {
    const xs = every.map((r) => r.x),
      ys = every.map((r) => r.y);
    return [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  }, [every]);
  const x = (v) => pad + ((v - left) * (width - 2 * pad)) / (right - left),
    y = (v) => pad + ((high - v) * (height - 2 * pad)) / (high - low);
  const close = new Set(near.map((r) => r.key));
  const named = shown.find((r) => r.key === over);
  const label = (r, className) => {
    const flip = x(r.x) > width * 0.65;
    return (
      <text
        className={className}
        x={x(r.x) + (flip ? -10 : 10)}
        y={y(r.y) + 4}
        textAnchor={flip ? "end" : "start"}
      >
        {r.name}
      </text>
    );
  };
  return (
    <figure>
      <svg
        className="plot styles"
        viewBox={`0 0 ${width} ${height}`}
        role="group"
        aria-label="Map of playing styles"
      >
        <path
          className="grid"
          d={`M${x(0)} ${pad}V${height - pad}M${pad} ${y(0)}H${width - pad}`}
        />
        <text x={x(0)} y={14} textAnchor="middle">
          ↑ Has the ball more
        </text>
        <text x={x(0)} y={height - 6} textAnchor="middle">
          ↓ less
        </text>
        <text x={2} y={height - 6}>
          ← Smaller, more threes
        </text>
        <text x={width - 2} y={height - 6} textAnchor="end">
          Bigger, more rebounds →
        </text>
        {target &&
          near.map((r) => (
            <path
              key={r.key}
              className="tie"
              d={`M${x(target.x)} ${y(target.y)}L${x(r.x)} ${y(r.y)}`}
            />
          ))}
        {shown.map((r) => (
          <circle
            key={r.key}
            role="button"
            tabIndex="0"
            aria-label={r.name}
            aria-pressed={target?.key === r.key}
            className={close.has(r.key) ? "close" : ""}
            style={{ fill: color(r) }}
            cx={x(r.x)}
            cy={y(r.y)}
            r={
              target?.key === r.key
                ? 7
                : close.has(r.key)
                  ? 5.5
                  : narrow
                    ? 3
                    : 4
            }
            onPointerEnter={() => setOver(r.key)}
            onPointerLeave={() => setOver(null)}
            onFocus={() => setOver(r.key)}
            onBlur={() => setOver(null)}
            onClick={() => choose(r)}
            onKeyDown={(e) => {
              if (["Enter", " "].includes(e.key)) {
                e.preventDefault();
                choose(r);
              }
            }}
          />
        ))}
        {by === "type" &&
          !narrow &&
          data.types.map((t) => (
            <text
              key={t.name}
              className="kind"
              x={x(t.x)}
              y={y(t.y)}
              textAnchor="middle"
            >
              {t.name}
            </text>
          ))}
        {target && (
          <path
            className="target"
            d={`M${x(target.x)} ${y(target.y) - 11}l11 11l-11 11l-11-11z`}
          />
        )}
        {target && label(target, "name")}
        {named && named.key !== target?.key && label(named, "name")}
      </svg>
      <Legend {...{ data, by, shown }} />
    </figure>
  );
}

function Dials({ data, wish, change }) {
  const range = useMemo(
    () =>
      data.style.map((_, i) => {
        const column = data.rows.z[i];
        let low = Infinity,
          high = -Infinity;
        for (const v of column) {
          low = Math.min(low, v);
          high = Math.max(high, v);
        }
        return [low / 100, high / 100];
      }),
    [data],
  );
  const says = (s, z) => {
    const v = Math.max(0, s.mean + z * s.sd);
    if (s.unit === "in") return feet(v);
    return v.toFixed(s.sd < 1 ? 1 : 0) + s.unit;
  };
  const dial = (name, value, text, low, high, step, set, start) => (
    <label key={name}>
      <span>
        {name} <b>{value == null ? "any" : text}</b>
      </span>
      <input
        type="range"
        aria-label={name}
        aria-valuetext={value == null ? "any" : text}
        className={value == null ? "any" : ""}
        min={low}
        max={high}
        step={step}
        value={value ?? start}
        onChange={(e) => set(Number(e.target.value))}
      />
      <button
        type="button"
        className="plain"
        disabled={value == null}
        aria-label={`Any ${name.toLowerCase()}`}
        onClick={() => set(null)}
      >
        any
      </button>
    </label>
  );
  return (
    <div className="dials">
      {data.style.map((s, i) =>
        dial(
          s.name,
          wish.style[i],
          wish.style[i] != null && says(s, wish.style[i]),
          ...range[i],
          0.05,
          (v) =>
            change({ ...wish, style: wish.style.with(i, v), from: undefined }),
          0,
        ),
      )}
      {dial(
        "Age",
        wish.age,
        wish.age != null && Math.floor(wish.age),
        18,
        42,
        0.5,
        (age) => change({ ...wish, age, from: undefined }),
        26,
      )}
    </div>
  );
}

function Later({ comps }) {
  const [over, setOver] = useState(null);
  const narrow = window.innerWidth < 700;
  const width = narrow ? 380 : 640,
    height = narrow ? 240 : 260,
    left = 40,
    right = narrow ? 110 : 150,
    top = 12,
    bottom = 34;
  const values = comps.flatMap((c) => c.later).filter((v) => v != null);
  const low = Math.min(0, ...values) - 0.5,
    high = Math.max(0, ...values) + 0.5;
  const x = (n) => left + (n * (width - left - right)) / YEARS,
    y = (v) => top + ((high - v) * (height - top - bottom)) / (high - low);
  const scale = ticks(low, high);
  const best = comps.find((c) => c.key === over) ?? comps[0];
  const end = best.later.findLastIndex((v) => v != null);
  return (
    <figure>
      <svg
        className="chart"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label="Ratings of similar players in the years after"
      >
        {scale.at.map((t) => (
          <g key={t}>
            <path className="grid" d={`M${left} ${y(t)}H${width - right}`} />
            <text x={left - 7} y={y(t) + 4} textAnchor="end">
              {signed(t, scale.digits)}
            </text>
          </g>
        ))}
        {Array.from({ length: YEARS + 1 }, (_, n) => (
          <text key={n} x={x(n)} y={height - 14} textAnchor="middle">
            {n === 0 ? "That season" : `+${n}`}
          </text>
        ))}
        {[...comps.filter((c) => c !== best), best].map((c) => {
          // A gap in the line is a season under 500 minutes.
          let pen = "M";
          const path = c.later
            .map((v, n) => {
              if (v == null) {
                pen = "M";
                return "";
              }
              const part = `${pen}${x(n)} ${y(v)}`;
              pen = "L";
              return part;
            })
            .join("");
          return (
            <g
              key={c.key}
              className={c === best ? "main" : "quiet faint"}
              onPointerEnter={() => setOver(c.key)}
            >
              <path className="reach" d={path} />
              <path className="line" d={path} />
              {c.later.map(
                (v, n) =>
                  v != null && (
                    <circle
                      key={n}
                      className="mark"
                      cx={x(n)}
                      cy={y(v)}
                      r={c === best ? 4 : 2.5}
                    />
                  ),
              )}
            </g>
          );
        })}
        <text className="end" x={x(end) + 9} y={y(best.later[end]) + 4}>
          {best.name}
        </text>
      </svg>
      <figcaption>
        <b>
          {best.name}, from {season(best.season)}
        </b>
        <span className="main">
          {best.later
            .map((v, n) =>
              v == null && best.played[n]
                ? "no rating"
                : v === undefined
                  ? null
                  : signed(v),
            )
            .filter(Boolean)
            .join(" → ")}
        </span>
      </figcaption>
    </figure>
  );
}

const who = (r, now) =>
  r.season === now ? (
    <a href={`/players/${r.id}`}>{r.name}</a>
  ) : r.season >= RATED ? (
    <a href={`/players/${r.id}?season=${r.season}`}>{r.name}</a>
  ) : (
    r.name
  );
const columns = (now, choose) => [
  {
    key: "name",
    title: "Player",
    text: true,
    show: (r) => who(r, now),
  },
  { key: "team", title: "Team", text: true, show: (r) => r.team ?? "—" },
  { key: "season", title: "Season", show: (r) => season(r.season) },
  {
    key: "age",
    title: "Age",
    show: (r) => (r.age == null ? "—" : Math.floor(r.age)),
  },
  { key: "type", title: "Type", text: true, show: (r) => r.type.name },
  { key: "similarity", title: "Similarity" },
  { key: "net", title: "Rating", show: (r) => signed(r.net) },
  {
    key: "use",
    title: "",
    fixed: true,
    show: (r) => (
      <button
        className="plain"
        aria-label={`Start from ${r.name}, ${season(r.season)}`}
        onClick={() => choose(r)}
      >
        Start here
      </button>
    ),
  },
];

const wishOf = (r) => ({ style: r.style, age: r.age, from: r.key });

export function Styles({ data }) {
  const now = data.season;
  const every = useMemo(() => open(data), [data]);
  const byKey = useMemo(() => new Map(every.map((r) => [r.key, r])), [every]);
  const nothing = { style: data.style.map(() => null), age: null };
  const asked = useMemo(
    () => new URLSearchParams(location.search).get("player"),
    [],
  );
  const wanted = byKey.get(
    /^\d+$/.test(asked ?? "") ? `${asked}-${now}` : asked,
  );
  const [missing, setMissing] = useState(asked != null && !wanted);
  const [wish, setWish] = useState(() => {
    if (missing) return nothing;
    const first =
      wanted ??
      every
        .filter((r) => r.season === (YEAR ?? now))
        .reduce((a, b) => ((b.net ?? -99) > (a?.net ?? -99) ? b : a), null);
    return first ? wishOf(first) : nothing;
  });
  const from = byKey.get(wish.from);
  const [year, setYear] = useState(from?.season ?? YEAR ?? now),
    [team, setTeam] = useState(""),
    [type, setType] = useState(""),
    [floor, setFloor] = useState(0),
    [by, setBy] = useState("type"),
    [query, setQuery] = useState("");
  const change = (next) => {
    setWish(next);
    setMissing(false);
    const at = next.from && byKey.get(next.from);
    history.replaceState(
      null,
      "",
      location.pathname +
        (at ? `?player=${at.season === now ? at.id : at.key}` : ""),
    );
  };
  const choose = (r) => {
    change(wishOf(r));
    setQuery("");
  };
  const fits = (r) =>
    (!team || r.team === team) &&
    (!type || r.type.name === type) &&
    r.minutes >= floor;
  const shown = every.filter((r) => r.season === year && fits(r));
  const [near, today, past, comps] = useMemo(
    () => [
      nearest(every, wish, {
        count: 5,
        without: from?.id,
        keep: (r) => r.season === year && fits(r),
      }),
      nearest(every, wish, {
        count: 5,
        without: from?.id,
        keep: (r) => r.season === now,
      }),
      nearest(every, wish, { without: from?.id, keep: (r) => r.season < now }),
      followed(every, wish, now, from?.id),
    ],
    [every, wish, year, team, type, floor],
  );
  const target =
    from ??
    (isOpen(wish)
      ? null
      : (([x, y]) => ({ x, y, name: "Your style" }))(place(data, wish.style)));
  const plain = (t) => t.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
  const matches =
    query.trim().length < 2
      ? []
      : every
          .filter(
            (r) =>
              r.season === year && plain(r.name).includes(plain(query.trim())),
          )
          .slice(0, 8);
  const teams = [
    ...new Set(every.filter((r) => r.season === year).map((r) => r.team)),
  ]
    .filter(Boolean)
    .sort();
  const table = columns(now, choose);
  const explained = Math.round(
    100 * data.axes.reduce((sum, a) => sum + a.share, 0),
  );
  const years = aged(comps);
  const title = from
    ? `${from.name}, ${season(from.season)}`
    : "Your own style";
  return (
    <>
      <small>Research / Player styles</small>
      <h1>Who plays like whom?</h1>
      <p className="lede">
        Players close together do the same things as often. Pick anyone, or set
        a style yourself, and see who fits since 2001–02 and how players like
        that aged. It says how someone plays, not how well.
      </p>
      <div className="bar controls">
        <div className="finder">
          <input
            type="search"
            aria-label="Find a player"
            placeholder="Find a player"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          {query.trim().length > 1 && (
            <ul className="plainlist">
              {matches.map((r) => (
                <li key={r.key}>
                  <button className="plain" onClick={() => choose(r)}>
                    {r.name}
                  </button>{" "}
                  <em>{r.team}</em>
                </li>
              ))}
              {!matches.length && <li>Nobody by that name on this map.</li>}
            </ul>
          )}
        </div>
        <label>
          Season{" "}
          <select
            value={year}
            onChange={(e) => {
              setYear(Number(e.target.value));
              setTeam("");
            }}
          >
            {[...new Set(every.map((r) => r.season))]
              .sort((a, b) => b - a)
              .map((y) => (
                <option key={y} value={y}>
                  {season(y)}
                </option>
              ))}
          </select>
        </label>
        <label>
          Team{" "}
          <select value={team} onChange={(e) => setTeam(e.target.value)}>
            <option value="">All</option>
            {teams.map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
        </label>
        <label>
          Type{" "}
          <select value={type} onChange={(e) => setType(e.target.value)}>
            <option value="">All</option>
            {data.types.map((t) => (
              <option key={t.name}>{t.name}</option>
            ))}
          </select>
        </label>
        <label>
          Minutes{" "}
          <select
            value={floor}
            onChange={(e) => setFloor(Number(e.target.value))}
          >
            <option value="0">All</option>
            {[300, 500, 1000, 2000].map((m) => (
              <option key={m} value={m}>
                {m}+
              </option>
            ))}
          </select>
        </label>
        <label>
          Color by{" "}
          <select value={by} onChange={(e) => setBy(e.target.value)}>
            {Object.entries(COLORS).map(([k, c]) => (
              <option key={k} value={k}>
                {c.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      {missing && (
        <p className="notice" role="alert">
          The player in this link is not on the map. A season needs 500 minutes,
          and this season 100. Pick someone else below.
        </p>
      )}
      <div className="linked">
        <Card
          title={`Map of playing styles, ${season(year)}`}
          kind="style"
          range={`${shown.length} players. The map keeps ${explained}% of the differences in style. A place on it says how someone plays, not how well.${by === "net" ? ratedNote(shown) : ""}`}
          data={shown.map((r) => ({
            id: r.id,
            name: r.name,
            type: r.type.name,
            ...(by !== "type" && { [by]: r[by] }),
            x: r.x,
            y: r.y,
          }))}
        >
          <StyleMap
            {...{ data, every, shown, target, near, choose, by }}
            color={colorOf(data, by)}
          />
        </Card>
        <aside aria-live="polite">
          {from && (
            <small>
              {from.team ?? "—"} · {season(from.season)} · {from.type.name}
            </small>
          )}
          <h2>{from ? from.name : title}</h2>
          {from && (
            <p>
              {from.type.about}. Age{" "}
              {from.age == null ? "—" : Math.floor(from.age)},{" "}
              {from.minutes.toLocaleString("en-US")} minutes, rating{" "}
              {signed(from.net)}.
            </p>
          )}
          <h3>
            Closest on this map{(team || type || floor > 0) && ", as filtered"}
          </h3>
          {near.length ? (
            <ol className="plainlist race">
              {near.map((r) => (
                <li key={r.key}>
                  <button className="plain" onClick={() => choose(r)}>
                    {r.name}
                  </button>{" "}
                  <em>{r.team}</em>
                  <strong>{r.similarity}</strong>
                </li>
              ))}
            </ol>
          ) : (
            <p>
              {isOpen(wish) ? "Pick a player or set a style below." : "Nobody."}
            </p>
          )}
          {from?.season === now && (
            <a href={`/players/${from.id}`}>View profile →</a>
          )}
        </aside>
      </div>
      <p className="note">
        {shown.length} players. A map has two directions and style has eleven
        numbers, so it keeps {explained}% of the differences. Similarity uses
        all numbers that are set, and age, so the closest players are not always
        the nearest dots. Past seasons need 500 minutes; this season needs 100
        and counts half of last season. Teams have today’s abbreviations.
      </p>
      <section>
        <h2>Set a style</h2>
        <p>
          Move any dial. Dials on “any” do not count.{" "}
          <button onClick={() => change(nothing)} disabled={isOpen(wish)}>
            Set all to any
          </button>
        </p>
        <Dials data={data} wish={wish} change={change} />
        <p className="note">
          Values are in {season(now - 1)} terms. Each season is compared with
          its own average, so a player who shot many threes for 2004 counts as a
          shooter today.
        </p>
      </section>
      {!isOpen(wish) && (
        <>
          {(year !== now || team || type || floor > 0) && (
            <section>
              <h2>Closest this season</h2>
              <Table columns={table} rows={today} />
            </section>
          )}
          <section>
            <h2>Closest past seasons</h2>
            <Table
              copy={{
                title: `Most similar past seasons: ${title}`,
                kind: "estimate",
                note: `Similarity compares only ${[
                  ...data.style.filter((_, i) => wish.style[i] != null),
                  ...(wish.age == null ? [] : [{ name: "Age" }]),
                ]
                  .map((s) => s.name.toLowerCase())
                  .join(
                    "; ",
                  )}. It says nothing about quality. 100 is the same or nearly the same in these.`,
              }}
              columns={table}
              rows={past}
            />
          </section>
          <section>
            <h2>How players like this aged</h2>
            {comps.length ? (
              <>
                <Card
                  title={`How players like ${from ? title : "this"} aged`}
                  kind="history"
                  range="Ten players are few, and those who dropped out are missing: no range is given."
                  data={comps.map((c) => ({
                    id: c.id,
                    name: c.name,
                    season: c.season,
                    similarity: c.similarity,
                    ratings: c.later.filter((v) => v !== undefined),
                  }))}
                >
                  <Later comps={comps} />
                </Card>
                <Table
                  columns={[
                    {
                      key: "year",
                      title: "Years later",
                      show: (r) => `+${r.year}`,
                    },
                    {
                      key: "played",
                      title: "Still 500+ minutes",
                      show: (r) =>
                        r.possible ? `${r.played} of ${r.possible}` : "—",
                    },
                    {
                      key: "change",
                      title: "Their average change",
                      show: (r) => signed(r.change),
                    },
                  ]}
                  rows={years.map((r) => ({ ...r, id: r.year }))}
                />
                <Table
                  columns={[
                    { key: "name", title: "Player", text: true },
                    {
                      key: "season",
                      title: "From",
                      show: (r) => season(r.season),
                    },
                    { key: "similarity", title: "Similarity" },
                    ...Array.from({ length: YEARS + 1 }, (_, n) => ({
                      key: n,
                      title: n ? `+${n}` : "Then",
                      show: (r) =>
                        r.later[n] === undefined
                          ? ""
                          : r.played[n] && r.later[n] == null
                            ? "no rating"
                            : signed(r.later[n]),
                    })),
                  ]}
                  rows={comps}
                />
              </>
            ) : (
              <p>No rated season has a later one to compare.</p>
            )}
            <p className="note">
              JALEN’s ratings at the end of each season. They start in 2016–17,
              so these are the ten closest seasons since then that have a later
              one, not the list above. A dash is a season under 500 minutes, and
              an empty cell one that has not finished. The average leaves out
              players who dropped out, often the ones who got worse, so it
              probably looks better than the truth. Ten players are few: this is
              history, not a forecast.
            </p>
          </section>
        </>
      )}
    </>
  );
}
