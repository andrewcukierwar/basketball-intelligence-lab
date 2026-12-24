import React, { useState } from "react";
import { shortDay } from "./lib.jsx";

export function Spark({ values }) {
  const known = values.filter((v) => v != null);
  if (known.length < 2) return null;
  const low = Math.min(...known),
    span = Math.max(Math.max(...known) - low, 0.5);
  return (
    <svg
      className="spark"
      viewBox="0 0 94 26"
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      <polyline
        points={values
          .map((v, i) =>
            v == null
              ? null
              : `${2 + (i * 90) / (values.length - 1)},${23 - (20 * (v - low)) / span}`,
          )
          .filter(Boolean)
          .join(" ")}
      />
    </svg>
  );
}

const steps = [0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10];
/** Round numbers between two values, and how many decimals tell them apart. */
export function ticks(low, high, count = 5) {
  const step =
    steps.find((s) => (high - low) / s <= count) ?? steps[steps.length - 1];
  const out = [];
  for (let t = Math.ceil(low / step); t * step <= high + 1e-9; t++)
    out.push(Number((t * step).toFixed(2)));
  return { at: out, digits: step < 0.1 ? 2 : step < 1 ? 1 : 0 };
}

/** Lines over days. `series` is `{key, name, className, values, low, high}`; the bounds are optional. */
export function Lines(props) {
  if (props.days.length < 2)
    return <p>The chart starts after the second day.</p>;
  return <Drawn {...props} />;
}

function Drawn({ days, series, label, format, reference }) {
  const [at, setAt] = useState(null);
  const narrow = window.innerWidth < 700;
  const width = narrow ? 380 : 640,
    height = narrow ? 230 : 250,
    left = 44,
    right = narrow ? 78 : 104,
    top = 12,
    bottom = 28;
  const all = series.flatMap((s) => [
    ...s.values,
    ...(s.low ?? []),
    ...(s.high ?? []),
  ]);
  if (reference != null) all.push(reference);
  const known = all.filter((v) => v != null);
  const pad = (Math.max(...known) - Math.min(...known)) * 0.06 || 1;
  const low = Math.min(...known) - pad,
    high = Math.max(...known) + pad;
  const x = (i) =>
      left + (i * (width - left - right)) / Math.max(1, days.length - 1),
    y = (v) => top + ((high - v) * (height - top - bottom)) / (high - low);
  const path = (values) =>
    values
      .map((v, i) => (v == null ? null : `${x(i)},${y(v)}`))
      .filter(Boolean)
      .join(" ");
  const scale = ticks(low, high);
  const last = days.length - 1,
    shown = at ?? last;
  // End labels, pushed apart so that they never overlap
  const ends = series
    .map((s) => ({ ...s, y: y(s.values[last]) }))
    .sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++)
    ends[i].y = Math.max(ends[i].y, ends[i - 1].y + 14);
  return (
    <figure>
      <svg
        className="chart"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={label}
        onPointerMove={(e) => {
          const box = e.currentTarget.getBoundingClientRect();
          const i = Math.round(
            ((((e.clientX - box.left) / box.width) * width - left) /
              (width - left - right)) *
              last,
          );
          setAt(Math.min(last, Math.max(0, i)));
        }}
        onPointerLeave={() => setAt(null)}
      >
        {scale.at.map((t) => (
          <g key={t}>
            <path className="grid" d={`M${left} ${y(t)}H${width - right}`} />
            <text x={left - 7} y={y(t) + 4} textAnchor="end">
              {format(t, scale.digits)}
            </text>
          </g>
        ))}
        {(last > 1 ? [0, Math.round(last / 2), last] : [0, last]).map(
          (i, n, all) => (
            <text
              key={n}
              x={x(i)}
              y={height - 8}
              textAnchor={
                n === 0 ? "start" : n === all.length - 1 ? "end" : "middle"
              }
            >
              {shortDay(days[i])}
            </text>
          ),
        )}
        {reference != null && (
          <path
            className="reference"
            d={`M${left} ${y(reference)}H${width - right}`}
          />
        )}
        {series.map(
          (s) =>
            s.low && (
              <polygon
                key={s.key}
                className={"band " + s.className}
                points={`${path(s.low)} ${path(s.high).split(" ").reverse().join(" ")}`}
              />
            ),
        )}
        {series.map((s) => (
          <polyline
            key={s.key}
            className={"line " + s.className}
            points={path(s.values)}
          />
        ))}
        {ends.map((s) => (
          <text
            key={s.key}
            className={"end " + s.className}
            x={width - right + 7}
            y={s.y + 4}
          >
            {s.name}
          </text>
        ))}
        {at != null && (
          <path
            className="reference"
            d={`M${x(at)} ${top}V${height - bottom}`}
          />
        )}
      </svg>
      <figcaption>
        <b>{shortDay(days[shown])}</b>
        {series.map((s) => (
          <span key={s.key} className={s.className}>
            {s.name} <b>{format(s.values[shown])}</b>
          </span>
        ))}
      </figcaption>
    </figure>
  );
}
