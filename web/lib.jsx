import React, { createContext, useContext, useEffect, useState } from "react";
import { markdown, page } from "./ai.js";

export const signed = (n, digits = 1) => {
  if (n == null) return "—";
  const text = Math.abs(n).toFixed(digits);
  return (Number(text) === 0 ? "" : n > 0 ? "+" : "−") + text;
};
export const percent = (n) => `${Math.round(100 * n)}%`;
export const shortDay = (day) =>
  new Date(day + "T12:00:00Z").toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });

/** Rolling windows, by the names that the site data uses. */
export const WINDOWS = {
  week: "Last 7 days",
  month: "Last 30 days",
  season: "Season to date",
};

export function WindowPicker({ value, choose }) {
  return (
    <label>
      Games{" "}
      <select value={value} onChange={(e) => choose(e.target.value)}>
        {Object.entries(WINDOWS).map(([key, name]) => (
          <option key={key} value={key}>
            {name}
          </option>
        ))}
      </select>
    </label>
  );
}

/** The answer of an API address: `{data}`, `{error}`, or neither while it loads. */
export function useApi(url) {
  const [answer, setAnswer] = useState({});
  useEffect(() => {
    let current = true;
    setAnswer({});
    fetch(url)
      .then(async (r) => {
        const body = await r.json().catch(() => ({}));
        if (!r.ok) throw Error(body.detail ?? "The BILL API did not answer.");
        if (current) setAnswer({ data: body });
      })
      .catch((e) => current && setAnswer({ error: e.message }));
    return () => {
      current = false;
    };
  }, [url]);
  return answer;
}

export const Edition = createContext("");
/** The whole edition.json, for the notes that leave with a copy. */
export const About = createContext(null);

export function Copy({ children, text }) {
  const [said, say] = useState("");
  return (
    <>
      <button
        onClick={() =>
          navigator.clipboard
            .writeText(text())
            .then(() => say("Copied"))
            .catch(() => say("The browser did not allow copying"))
        }
      >
        {children}
      </button>
      <span role="status">{said}</span>
    </>
  );
}

/** One page of the edition that the masthead describes, even if a newer one appears. */
export function Load({ url, children }) {
  const id = useContext(Edition);
  const { data, error } = useApi(id ? `${url}?edition=${id}` : url);
  if (error) return <p role="alert">{error}</p>;
  return data ? children(data) : <p>Loading…</p>;
}

export function Table({
  columns,
  rows,
  selected,
  select,
  sort,
  setSort,
  copy,
}) {
  const edition = useContext(About);
  return (
    <>
      <div className="scroll" tabIndex="0" role="region" aria-label="Table">
        <table>
          <thead>
            <tr>
              {columns.map((c) => (
                <th
                  key={c.key}
                  className={c.text ? "text" : ""}
                  title={c.help}
                  aria-sort={
                    sort?.key === c.key
                      ? sort.dir === 1
                        ? "ascending"
                        : "descending"
                      : undefined
                  }
                >
                  {setSort && !c.fixed ? (
                    <button
                      onClick={() =>
                        setSort({
                          key: c.key,
                          dir:
                            sort.key === c.key
                              ? -sort.dir
                              : c.text || c.up
                                ? 1
                                : -1,
                        })
                      }
                    >
                      {c.title}
                      {sort.key === c.key ? (sort.dir === 1 ? " ↑" : " ↓") : ""}
                    </button>
                  ) : (
                    c.title
                  )}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr
                key={r.id}
                className={selected === r.id ? "selected" : ""}
                onClick={select && (() => select(r.id))}
              >
                {columns.map((c) => (
                  <td key={c.key} className={c.text ? "text" : ""}>
                    {c.show ? c.show(r) : r[c.key]}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {copy && rows.length > 0 && (
        <p className="copy">
          <Copy
            text={() =>
              page(
                copy.title,
                edition,
                copy.kind,
                copy.note,
                markdown(columns, rows),
              )
            }
          >
            Copy for AI
          </Copy>
        </p>
      )}
    </>
  );
}

/** Sort by a column; missing values always come last. */
export const sorted = (rows, { key, dir }) =>
  [...rows].sort((a, b) => {
    if (a[key] == null || b[key] == null)
      return (a[key] == null) - (b[key] == null);
    return (
      dir *
      (typeof a[key] === "string"
        ? a[key].localeCompare(b[key])
        : a[key] - b[key])
    );
  });
