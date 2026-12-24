import React from "react";
import { clubColor } from "./clubs.js";
import { captions, dots, petals, REACH, SIZE } from "./emblem.js";

/**
 * A player drawn from their own numbers, in place of a photo (there is no licensed source of
 * those here). `skills` is undefined while the player's page loads.
 */
export function Emblem({ name, team, skills, error }) {
  const found = petals(skills);
  const said = found.map((p) => `${p.label} ${p.percentile}`).join(", ");
  return (
    <svg
      className="emblem"
      viewBox={`-62 -6 ${SIZE + 124} ${SIZE + 6}`}
      role="img"
      aria-label={
        found.length
          ? `${name}’s skills as percentiles: ${said}`
          : `${name}: ${skills ? "too few minutes for skills" : error ? "skills did not load" : "loading"}`
      }
    >
      <defs>
        <pattern
          id="grain"
          width="7.6"
          height="7.6"
          patternUnits="userSpaceOnUse"
          patternTransform={`translate(${SIZE / 2} ${SIZE / 2}) rotate(45)`}
        >
          <circle className="grain" r="1.3" cx="3.8" cy="3.8" />
        </pattern>
      </defs>
      <circle className="disc" cx={SIZE / 2} cy={SIZE / 2} r={REACH + 4} />
      <circle cx={SIZE / 2} cy={SIZE / 2} r={REACH} fill="url(#grain)" />
      <g className="halftone">
        {dots(found).map((d) => (
          <circle key={`${d.x},${d.y}`} cx={d.x} cy={d.y} r={d.r} />
        ))}
      </g>
      <circle
        className="core"
        cx={SIZE / 2}
        cy={SIZE / 2}
        r="37"
        style={{ fill: clubColor(team) }}
      />
      <text className="club" x={SIZE / 2} y={SIZE / 2 + 8} textAnchor="middle">
        {team ?? "—"}
      </text>
      {captions(found).map((c) => (
        <text key={c.label} x={c.x} y={c.y} textAnchor={c.anchor}>
          {c.label}
          <tspan className="percentile" x={c.x} dy="17">
            {c.percentile}
          </tspan>
        </text>
      ))}
    </svg>
  );
}

/** The emblem with a line that says how to read it. */
export function Drawing({ skills, error, ...who }) {
  return (
    <figure className="drawn">
      <Emblem {...who} skills={skills} error={error} />
      <figcaption>
        {error
          ? "This player’s skills did not load."
          : skills && !petals(skills).length
            ? "Too few minutes to draw this player’s skills yet."
            : "Drawn from the player’s skills. A longer petal is a higher percentile."}
      </figcaption>
    </figure>
  );
}
