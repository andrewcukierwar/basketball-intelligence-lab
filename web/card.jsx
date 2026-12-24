import sans from "@fontsource-variable/libre-franklin/files/libre-franklin-latin-wght-normal.woff2?url";
import sansExt from "@fontsource-variable/libre-franklin/files/libre-franklin-latin-ext-wght-normal.woff2?url";
import serif from "@fontsource-variable/newsreader/files/newsreader-latin-opsz-normal.woff2?url";
import serifExt from "@fontsource-variable/newsreader/files/newsreader-latin-ext-opsz-normal.woff2?url";
import React, { useContext, useRef, useState } from "react";
import { card, citation, fileName, png, receipt } from "./card.js";
import { About, Copy } from "./lib.jsx";

async function face(family, url) {
  const answer = await fetch(url);
  if (!answer.ok) throw Error("A font did not load");
  const data = await new Promise(async (done, failed) => {
    const reader = new FileReader();
    reader.onload = () => done(reader.result.split(",")[1]);
    reader.onerror = failed;
    reader.readAsDataURL(await answer.blob());
  });
  return `@font-face{font-family:"${family}";font-weight:100 900;src:url(data:font/woff2;base64,${data}) format("woff2")}`;
}

/** The fonts as CSS; names such as Jokić need the second pair. */
async function fonts(text) {
  const wide = /[\u0100-\u024f\u1e00-\u1eff]/.test(text);
  const faces = await Promise.all([
    face("Libre Franklin Variable", sans),
    face("Newsreader Variable", serif),
    ...(wide
      ? [
          face("Libre Franklin Variable Ext", sansExt),
          face("Newsreader Variable Ext", serifExt),
        ]
      : []),
  ]);
  return faces.join("");
}

function save(blob, name) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10_000);
}

/**
 * Something on the page that can leave it as a picture with its origin under it.
 * `kind` is one of `KINDS`, `range` says how sure the numbers are, `made` when a forecast was
 * made, and `data` goes into the receipt.
 */
export function Card({ title, kind, range, made, data, children }) {
  const held = useRef(null);
  const edition = useContext(About);
  const [said, say] = useState("");
  const about = {
    title,
    kind,
    range,
    made,
    data,
    path: location.pathname + location.search,
  };
  const out = async (type) => {
    say("Drawing…");
    try {
      // What is still fading in or moving would be caught halfway.
      for (const a of held.current.getAnimations({ subtree: true })) a.finish();
      const drawn = card(
        held.current,
        edition,
        about,
        await fonts(title + held.current.textContent),
      );
      save(
        type === "svg"
          ? new Blob([drawn.svg], { type: "image/svg+xml" })
          : await png(drawn),
        `${fileName(title, edition)}.${type}`,
      );
      say("Saved");
    } catch {
      say("The browser could not make the picture");
    }
  };
  return (
    <div className="card">
      <div ref={held}>{children}</div>
      <details className="save" data-no-card="">
        <summary>Save or cite</summary>
        <button onClick={() => out("png")}>PNG</button>
        <button onClick={() => out("svg")}>SVG</button>
        <Copy text={() => citation(edition, about)}>Copy citation</Copy>
        <Copy text={() => JSON.stringify(receipt(edition, about), null, 1)}>
          Copy receipt
        </Copy>
        <span role="status">{said}</span>
      </details>
    </div>
  );
}
