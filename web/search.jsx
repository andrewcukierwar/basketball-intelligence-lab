import React, { useEffect, useRef, useState } from "react";
import { to, useApi } from "./lib.jsx";

const plain = (text) =>
  text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();

function Finder({ close }) {
  const [query, setQuery] = useState("");
  const players = useApi(to("/api/players")),
    teams = useApi(to("/api/teams"));
  const wanted = plain(query.trim());
  const found = !wanted
    ? []
    : [
        ...(teams.data?.teams ?? []).map((t) => ({
          url: to(`/teams/${t.abbreviation}`),
          name: t.name,
          about: t.abbreviation,
          size: Infinity,
        })),
        ...(players.data?.players ?? []).map((p) => ({
          url: to(`/players/${p.id}`),
          name: p.name,
          about: [p.team, p.position].filter(Boolean).join(" · "),
          size: p.minutes,
        })),
      ]
        .filter((r) => plain(`${r.name} ${r.about}`).includes(wanted))
        .sort((a, b) => b.size - a.size)
        .slice(0, 8);
  const error = players.error ?? teams.error;
  return (
    <form
      role="search"
      className="search"
      onSubmit={(e) => {
        e.preventDefault();
        if (found[0]) location.href = found[0].url;
      }}
      onKeyDown={(e) => e.key === "Escape" && close(true)}
      onBlur={(e) =>
        e.relatedTarget &&
        !e.currentTarget.parentElement.contains(e.relatedTarget) &&
        close()
      }
    >
      <input
        autoFocus
        aria-label="Find a player or team"
        placeholder="Find a player or team"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
      {wanted && (
        <ul className="plainlist">
          {found.map((r) => (
            <li key={r.url}>
              <a href={r.url}>{r.name}</a> <em>{r.about}</em>
            </li>
          ))}
          {!found.length && (
            <li>
              {error ??
                (players.data && teams.data
                  ? "Nobody by that name"
                  : "Loading…")}
            </li>
          )}
        </ul>
      )}
    </form>
  );
}

/** Goes straight to a player's or team's page, from anywhere. */
export function Search() {
  const [open, setOpen] = useState(false);
  const button = useRef(null),
    back = useRef(false);
  useEffect(() => {
    if (!open && back.current) button.current.focus();
    back.current = false;
  }, [open]);
  return (
    <div className="finding">
      <button
        ref={button}
        aria-label="Search"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true">
          <circle cx="11" cy="11" r="8" />
          <path d="M17 17l7 7" />
        </svg>
      </button>
      {open && (
        <Finder
          close={(focus) => {
            back.current = Boolean(focus);
            setOpen(false);
          }}
        />
      )}
    </div>
  );
}
