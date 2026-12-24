import React, { useEffect, useState } from "react";

const FACES = { newsreader: "Newsreader", fraunces: "Fraunces" };

/** Tries out two headline fonts, only while developing. Goes away once one is chosen (#924). */
export function Faces() {
  const [face, setFace] = useState(
    () => localStorage.getItem("headline") ?? "newsreader",
  );
  useEffect(() => {
    if (face === "fraunces") import("@fontsource-variable/fraunces/opsz.css");
    document.documentElement.dataset.headline = face;
    localStorage.setItem("headline", face);
  }, [face]);
  return (
    <div className="faces" role="group" aria-label="Headline font">
      Headlines
      {Object.entries(FACES).map(([key, name]) => (
        <button
          key={key}
          aria-pressed={face === key}
          onClick={() => setFace(key)}
        >
          {name}
        </button>
      ))}
    </div>
  );
}
