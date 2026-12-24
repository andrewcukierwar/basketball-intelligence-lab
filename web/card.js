/**
 * Evidence cards (#893): a part of the page as one SVG that says where it came from.
 * Everything happens in the browser. Text stays text, and the receipt travels inside the file.
 */

export const KINDS = {
  estimate: ["LOOKING AHEAD", "Model estimate, not a result"],
  hindsight: ["HINDSIGHT ONLY", "What happened. Not a rating, not a forecast"],
  record: ["TRACK RECORD", "Past forecasts against results"],
  history: ["HISTORY", "Ratings of past seasons, not a forecast"],
  style: ["PLAYING STYLES", "How often, not how well"],
  explore: ["MODEL NUMBERS", "Estimates and season totals"],
};
const SANS =
  '"Source Sans 3 Variable", "Source Sans 3 Variable Ext", Arial, sans-serif';
const SERIF =
  '"Source Serif 4 Variable", "Source Serif 4 Variable Ext", Georgia, serif';
const INK = "#0d1220",
  PAPER = "#faf8f4",
  PAD = 28;
const LEFT_OUT =
  "[data-no-card], .copy, button.more, select, input, details:not([open])";

export const escaped = (text) =>
  String(text).replace(
    /[&<>"]/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c],
  );

const day = (iso) =>
  new Date(iso + "T12:00:00Z").toLocaleDateString("en-US", {
    dateStyle: "long",
    timeZone: "UTC",
  });
const moment = (iso) =>
  new Date(iso).toLocaleString("en-US", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "America/New_York",
  }) + " ET";

/** The lines under a picture. */
export const footer = (edition, { range, made }) =>
  [
    `BILL · ${day(edition.day)} edition, ${edition.id || "no id"} · ${edition.model}, version ${edition.version}`,
    `Information up to ${moment(edition.as_of)}${edition.signed ? ` · Timestamped by ${edition.signed.by}, ${moment(edition.signed.at)}` : ""}`,
    made,
    range,
    `${edition.label}, for private research. Sources: ${edition.sources}`,
  ].filter(Boolean);

export const receipt = (edition, { title, kind, range, made, path, data }) => ({
  title,
  kind: KINDS[kind].join(": "),
  ...(made && { made }),
  uncertainty: range,
  page: path,
  edition: Object.fromEntries(
    [
      "id",
      "day",
      "as_of",
      "model",
      "version",
      "label",
      "synthetic",
      "signed",
      "manifest_sha256",
      "receipt_sha256",
      "files_sha256",
    ].map((k) => [k, edition[k] ?? null]),
  ),
  ...(data !== undefined && { data }),
});

export const citation = (edition, { title, kind, made }) =>
  [
    edition.synthetic && "INVENTED TEST DATA.",
    `BILL (Basketball Intelligence Learning Lab), “${title}”.`,
    `${edition.model}, version ${edition.version}, ${day(edition.day)} edition${edition.id ? ` ${edition.id}` : ""}, information up to ${moment(edition.as_of)}.`,
    `${KINDS[kind].join(": ")}.`,
    made && `${made.replace(/\.$/, "")}.`,
    `${edition.label}; private research.`,
    edition.manifest_sha256 &&
      `Export manifest SHA-256 ${edition.manifest_sha256}.`,
  ]
    .filter(Boolean)
    .join(" ");

export const fileName = (title, edition) =>
  `bill-${title
    .normalize("NFKD")
    .replace(/\p{M}|[’']/gu, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "")
    .slice(
      0,
      60,
    )}-${edition.synthetic ? "invented" : edition.id || edition.day}`;

const pen = () => document.createElement("canvas").getContext("2d");

function wrap(text, width, font) {
  const measure = pen();
  measure.font = font;
  const lines = [];
  for (const word of text.split(" ")) {
    const longer = lines.length ? `${lines.at(-1)} ${word}` : word;
    if (lines.length && measure.measureText(longer).width <= width)
      lines[lines.length - 1] = longer;
    else lines.push(word);
  }
  return lines;
}

const DRAWN = [
  "fill",
  "fill-opacity",
  "stroke",
  "stroke-width",
  "stroke-opacity",
  "stroke-dasharray",
  "stroke-linejoin",
  "opacity",
  "paint-order",
  "font-family",
  "font-size",
  "font-weight",
  "font-style",
  "text-anchor",
  "stop-color",
];
const KEPT = new Set(
  "viewBox x y x1 y1 x2 y2 cx cy r rx ry d points transform width height id offset preserveAspectRatio".split(
    " ",
  ),
);
const withExt = (family) =>
  family.replace(
    /"(Source Sans 3|Source Serif 4) Variable"/,
    '"$1 Variable", "$1 Variable Ext"',
  );

/** A copy of an SVG chart that needs no style sheet. */
function chart(svg, box) {
  const copy = svg.cloneNode(true);
  const originals = [svg, ...svg.querySelectorAll("*")];
  [copy, ...copy.querySelectorAll("*")].forEach((node, i) => {
    const style = getComputedStyle(originals[i]);
    for (const { name } of [...node.attributes])
      if (!KEPT.has(name)) node.removeAttribute(name);
    for (const name of DRAWN)
      node.setAttribute(name, withExt(style.getPropertyValue(name)));
  });
  for (const [k, v] of Object.entries(box)) copy.setAttribute(k, v);
  return new XMLSerializer().serializeToString(copy);
}

const seen = (color) =>
  color !== "transparent" && !/(, 0\)|\/ 0\))$/.test(color);

/** The lines of a text node as the browser broke them, each with its place. */
function lines(node, style) {
  const measure = pen();
  measure.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
  const { fontBoundingBoxAscent: up, fontBoundingBoxDescent: down } =
    measure.measureText("x");
  const found = [];
  for (const { index, 0: word } of node.data.matchAll(/\S+/g)) {
    const range = document.createRange();
    range.setStart(node, index);
    range.setEnd(node, index + word.length);
    // A word with a hyphen can itself be broken; its first box is close enough.
    const [box] = range.getClientRects();
    if (!box) continue;
    const last = found.at(-1);
    if (last && Math.abs(last.top - box.top) < 2) last.text += ` ${word}`;
    else
      found.push({
        text: word,
        top: box.top,
        x: box.left,
        y: box.top + (box.height - up - down) / 2 + up,
      });
  }
  return found;
}

/** An element of the page as SVG shapes, at the size it has on the screen. */
export function draw(root) {
  const start = root.getBoundingClientRect();
  const out = [];
  let width = start.width,
    height = start.height;
  const visit = (el, faded) => {
    if (el.matches(LEFT_OUT)) return;
    const style = getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") return;
    const box = el.getBoundingClientRect();
    const x = box.left - start.left,
      y = box.top - start.top;
    const opacity = faded * Number(style.opacity);
    const dim = opacity < 1 ? ` opacity="${opacity.toFixed(3)}"` : "";
    if (el instanceof SVGSVGElement) {
      out.push(chart(el, { x, y, width: box.width, height: box.height }));
      return;
    }
    width = Math.max(width, x + box.width);
    height = Math.max(height, y + box.height);
    if (seen(style.backgroundColor) && box.width && box.height)
      out.push(
        `<rect x="${x}" y="${y}" width="${box.width}" height="${box.height}" rx="${parseFloat(style.borderTopLeftRadius) || 0}" fill="${style.backgroundColor}"${dim}/>`,
      );
    for (const [side, at] of [
      ["Top", (w) => [x, y, box.width, w]],
      ["Bottom", (w) => [x, y + box.height - w, box.width, w]],
      ["Left", (w) => [x, y, w, box.height]],
      ["Right", (w) => [x + box.width - w, y, w, box.height]],
    ]) {
      const w = parseFloat(style[`border${side}Width`]);
      const color = style[`border${side}Color`];
      if (!w || style[`border${side}Style`] === "none" || !seen(color))
        continue;
      const [a, b, c, d] = at(w);
      out.push(
        `<rect x="${a}" y="${b}" width="${c}" height="${d}" fill="${color}"${dim}/>`,
      );
    }
    for (const child of el.childNodes) {
      if (child.nodeType === 1) visit(child, opacity);
      if (child.nodeType !== 3) continue;
      for (const line of lines(child, style)) {
        const text =
          style.textTransform === "uppercase"
            ? line.text.toUpperCase()
            : line.text;
        const spacing = parseFloat(style.letterSpacing);
        out.push(
          `<text x="${line.x - start.left}" y="${line.y - start.top}" fill="${style.color}" font-family="${escaped(withExt(style.fontFamily))}" font-size="${style.fontSize}" font-weight="${style.fontWeight}" font-style="${style.fontStyle}"${spacing ? ` letter-spacing="${spacing}"` : ""} style="font-variant-numeric:${style.fontVariantNumeric}"${dim}>${escaped(text)}</text>`,
        );
      }
    }
  };
  visit(root, 1);
  return { width, height, body: out.join("\n") };
}

/** The whole card. `fonts` is CSS with the fonts inside, so that it looks the same anywhere. */
export function card(root, edition, about, fonts = "") {
  // Tables side by side that are cut off on the page would run into each other here.
  const cut = [...root.querySelectorAll(".halves .scroll")].some(
    (el) => el.scrollWidth > el.clientWidth,
  );
  root.classList.toggle("stacked", cut);
  const drawn = draw(root);
  root.classList.remove("stacked");
  const inner = Math.max(drawn.width, 460),
    width = Math.ceil(inner + 2 * PAD);
  const out = [];
  const text = (x, y, size, value, more = "") =>
    out.push(
      `<text x="${x}" y="${y}" font-size="${size}" ${more}>${escaped(value)}</text>`,
    );
  const [stamp, meaning] = KINDS[about.kind];
  const strip = {
    hindsight: INK,
    estimate: "#0a4fb3",
    explore: "#0a4fb3",
    style: "#0a4fb3",
  }[about.kind];
  out.push(`<rect width="${width}" height="34" fill="${strip ?? "#6b6250"}"/>`);
  text(PAD, 22, 13, stamp, 'fill="#fff" font-weight="700" letter-spacing="1"');
  text(
    width - PAD,
    22,
    12,
    edition.synthetic ? "INVENTED TEST DATA" : meaning,
    `fill="#fff" text-anchor="end" font-weight="${edition.synthetic ? 700 : 400}"`,
  );
  let y = 66;
  for (const line of wrap(
    about.title,
    inner,
    `650 24px "Source Serif 4 Variable", Georgia, serif`,
  )) {
    text(
      PAD,
      y,
      24,
      line,
      `font-weight="650" font-family="${escaped(SERIF)}" letter-spacing="-0.4"`,
    );
    y += 28;
  }
  if (edition.synthetic) {
    text(PAD, y - 4, 12, meaning);
    y += 16;
  }
  out.push(`<g transform="translate(${PAD} ${y})">${drawn.body}</g>`);
  y += drawn.height + 18;
  out.push(
    `<path d="M${PAD} ${y}H${width - PAD}" stroke="${INK}" stroke-width="1"/>`,
  );
  y += 18;
  for (const part of footer(edition, about))
    for (const line of wrap(
      part,
      inner,
      '11.5px "Source Sans 3 Variable", Arial, sans-serif',
    )) {
      text(PAD, y, 11, line, 'fill="#46566b"');
      y += 15;
    }
  const height = Math.ceil(y + 8);
  if (edition.synthetic) {
    const size = Math.min(54, inner / 11);
    for (let at = 120; at < height + 100; at += 150)
      out.push(
        `<text class="watermark" x="${width / 2}" y="${at}" transform="rotate(-18 ${width / 2} ${at})" text-anchor="middle" font-size="${size}" font-weight="800" fill="#b3261e" opacity="0.2">INVENTED TEST DATA</text>`,
      );
  }
  const found = JSON.stringify(receipt(edition, about));
  return {
    width,
    height,
    svg: `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" font-family="${escaped(SANS)}" fill="${INK}">
<title>${escaped(about.title)}</title>
<metadata>${escaped(found)}</metadata>
<style>${fonts}</style>
<rect width="${width}" height="${height}" fill="${PAPER}"/>
${out.join("\n")}
</svg>
`,
  };
}

/** The picture at twice its size. */
export async function png({ svg, width, height }) {
  const url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" }));
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = 2 * width;
    canvas.height = 2 * height;
    canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((done) => canvas.toBlob(done, "image/png"));
    if (!blob) throw Error("The picture is too large");
    return blob;
  } finally {
    URL.revokeObjectURL(url);
  }
}
