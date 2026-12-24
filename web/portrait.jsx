import React from "react";

const HEAD =
  "M161 34c33 0 53 23 53 56 0 17-3 31-9 43-8 17-24 27-44 27s-36-10-44-27c-6-12-9-26-9-43 0-33 20-56 53-56z";
const EARS =
  "M109 98c-9-5-14 1-12 12 2 12 8 20 15 19zM213 98c9-5 14 1 12 12-2 12-8 20-15 19z";
const BODY =
  "M129 138c3 24 1 41-13 50-27 16-65 21-83 52-12 21-17 50-19 80h294c-2-30-7-59-19-80-18-31-56-36-83-52-14-9-16-26-13-50-9 14-20 21-32 21s-23-7-32-21z";
const JERSEY =
  "M105 194c13 14 33 21 56 21s43-7 56-21l27 12c-5 38 3 76 12 114H66c9-38 17-76 12-114z";

const Dots = ({ id, r }) => (
  <pattern
    id={id}
    width="5"
    height="5"
    patternUnits="userSpaceOnUse"
    patternTransform="rotate(45)"
  >
    <circle cx="2.5" cy="2.5" r={r} fill="#fff" />
  </pattern>
);

/**
 * A drawn player seen from behind on an orange disc, with the team on the jersey. It is nobody in
 * particular: there is no licensed source of player photos here.
 */
export function Portrait({ team }) {
  return (
    <svg className="portrait" viewBox="0 0 322 320" aria-hidden="true">
      <defs>
        <Dots id="dots-fine" r="0.8" />
        <Dots id="dots-mid" r="1.35" />
        <Dots id="dots-bold" r="1.95" />
        <linearGradient id="light" x1="0" y1="0.2" x2="1" y2="0.6">
          <stop offset="0" stopColor="#fff" />
          <stop offset="0.35" stopColor="#fff" stopOpacity="0.55" />
          <stop offset="0.75" stopColor="#fff" stopOpacity="0" />
        </linearGradient>
        <mask id="lit-body">
          <path d={BODY} fill="url(#light)" />
        </mask>
        <mask id="lit-head">
          <path d={HEAD} fill="url(#light)" />
        </mask>
        <mask id="lit-jersey">
          <path d={JERSEY} fill="url(#light)" />
        </mask>
        <clipPath id="shirt">
          <path d={JERSEY} />
        </clipPath>
      </defs>
      <circle className="disc" cx="161" cy="140" r="132" />
      <g className="figure">
        <path className="skin" d={BODY} />
        <path d={BODY} fill="url(#dots-mid)" />
        <rect
          width="322"
          height="320"
          fill="url(#dots-bold)"
          mask="url(#lit-body)"
        />
        <path
          className="shade"
          d="M130 146c8 20 54 20 62 0l5 28c-16 14-56 14-72 0z"
        />
        <path className="skin" d={EARS} />
        <path d={EARS} fill="url(#dots-mid)" />
        <path className="shade" d={HEAD} />
        <rect
          width="322"
          height="320"
          fill="url(#dots-fine)"
          mask="url(#lit-head)"
        />
        <path className="jersey" d={JERSEY} />
        <rect
          width="322"
          height="320"
          fill="url(#dots-fine)"
          mask="url(#lit-jersey)"
        />
        <g clipPath="url(#shirt)">
          <path
            className="piping"
            d="M105 194c13 14 33 21 56 21s43-7 56-21M78 206c5 38-3 76-12 114M244 206c-5 38 3 76 12 114"
          />
        </g>
        <text x="161" y="288" textAnchor="middle">
          {team}
        </text>
      </g>
    </svg>
  );
}
