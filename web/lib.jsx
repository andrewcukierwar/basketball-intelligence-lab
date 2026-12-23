import React, { createContext, useContext, useEffect, useState } from "react";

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

/** One page of the edition that the masthead describes, even if a newer one appears. */
export function Load({ url, children }) {
  const id = useContext(Edition);
  const { data, error } = useApi(id ? `${url}?edition=${id}` : url);
  if (error) return <p role="alert">{error}</p>;
  return data ? children(data) : <p>Loading…</p>;
}

export function Table({ columns, rows, selected, select, sort, setSort }) {
  return (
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
