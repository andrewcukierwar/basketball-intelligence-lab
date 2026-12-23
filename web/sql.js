/** DuckDB in the browser. It holds copies of the edition's tables and cannot reach the network. */
import * as duckdb from "@duckdb/duckdb-wasm";
import wasm from "@duckdb/duckdb-wasm/dist/duckdb-eh.wasm?url";
import script from "@duckdb/duckdb-wasm/dist/duckdb-browser-eh.worker.js?url";
import { asks, create, csv } from "./explore.js";

const MOST = 5000,
  LIMIT = 15_000,
  LOADING = 60_000; // rows, milliseconds, milliseconds
let open = null,
  last = Promise.resolve();

/** `work`, or an error once the time is up. */
async function within(time, message, work) {
  let timer;
  const late = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Late(message)), time);
  });
  try {
    return await Promise.race([late, work]);
  } finally {
    clearTimeout(timer);
  }
}
class Late extends Error {}

async function start(tables, fetchTable) {
  const worker = new Worker(script);
  const failed = new Promise((_, reject) => {
    worker.addEventListener("error", () =>
      reject(Error("DuckDB could not start in this browser.")),
    );
  });
  try {
    return await within(
      LOADING,
      "DuckDB took more than a minute to load. Run the query to try again.",
      Promise.race([failed, load(worker, tables, fetchTable)]),
    );
  } catch (error) {
    worker.terminate();
    throw error;
  }
}

async function load(worker, tables, fetchTable) {
  const db = new duckdb.AsyncDuckDB(new duckdb.VoidLogger(), worker);
  const all = Promise.all(tables.map((t) => fetchTable(t.name)));
  await db.instantiate(new URL(wasm, location.href).href);
  await db.open({
    query: { castBigIntToDouble: true, castDecimalToDouble: true },
  });
  const link = await db.connect();
  // Never fetch extensions: everything needed is built in.
  await link.query("SET autoinstall_known_extensions = false");
  await link.query("SET autoload_known_extensions = false");
  for (const [i, data] of (await all).entries()) {
    const file = `${tables[i].name}.csv`;
    await db.registerFileText(file, csv(data));
    await link.query(create(tables[i]));
    await link.query(
      `COPY ${tables[i].name} FROM '${file}' (FORMAT csv, HEADER, QUOTE '"', NULLSTR '')`,
    );
    await db.dropFile(file);
  }
  await link.query("SET explain_output = 'all'");
  await link.query("SET enable_external_access = false");
  await link.query("SET lock_configuration = true");
  return { db, link, worker };
}

function plain(value, type) {
  if (value == null) return null;
  if (/^(Date|Timestamp)/.test(type)) {
    const at = new Date(Number(value)).toISOString();
    return type.startsWith("Date")
      ? at.slice(0, 10)
      : at.slice(0, 19).replace("T", " ");
  }
  if (typeof value === "bigint")
    return Number.isSafeInteger(Number(value)) ? Number(value) : String(value);
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  return String(value);
}

/** The query's plan as text without its drawing: it names every table, however the SQL does. */
async function planOf(link, sql) {
  try {
    const plan = await link.prepare(`EXPLAIN ${sql}`);
    try {
      return (await plan.query())
        .toArray()
        .map((r) => Object.values(r.toJSON()).join(" "))
        .join(" ")
        .replace(/[^\w.]/g, "");
    } finally {
      await plan.close();
    }
  } catch {
    return ""; // not every statement has a plan, and a wrong one says why when it runs
  }
}

async function ask({ link }, sql) {
  await link.query("BEGIN TRANSACTION READ ONLY");
  try {
    const rows = [];
    let fields = [];
    const statement = await link.prepare(sql); // takes a single statement
    try {
      const batches = await statement.send();
      const describe = (schema) =>
        (fields = schema.fields.map((f) => [f.name, String(f.type)]));
      if (batches.schema) describe(batches.schema);
      for await (const batch of batches) {
        describe(batch.schema);
        const columns = fields.map((_, k) => batch.getChildAt(k));
        for (let i = 0; i < batch.numRows && rows.length <= MOST; i++)
          rows.push(fields.map(([, t], k) => plain(columns[k]?.get(i), t)));
        if (rows.length > MOST) {
          await link.cancelSent();
          break;
        }
      }
    } finally {
      await statement.close();
    }
    return { fields, rows, plan: await planOf(link, sql) };
  } finally {
    await link.query("ROLLBACK").catch(() => {});
  }
}

/** One query at a time: they share a connection. */
export function run(...question) {
  const mine = last.then(() => answer(...question));
  last = mine.catch(() => {});
  return mine;
}

/** One read-only query: `{columns, rows, cut, reads}`. `key` is the edition; `fetchTable` gets a table. */
async function answer(sql, key, tables, fetchTable) {
  if (!asks(sql))
    throw Error("This page only answers questions. Start with SELECT or WITH.");
  if (open?.key !== key) {
    open?.engine.then((e) => e.worker.terminate()).catch(() => {});
    const mine = { key, engine: start(tables, fetchTable) };
    mine.engine.catch(() => open === mine && (open = null));
    open = mine;
  }
  const engine = await open.engine;
  let found;
  try {
    found = await within(
      LIMIT,
      `Stopped after ${LIMIT / 1000} seconds. Ask for less.`,
      ask(engine, sql.trim().replace(/;\s*$/, "")),
    );
  } catch (error) {
    if (error instanceof Late) {
      engine.worker.terminate();
      open = null;
    }
    throw error;
  }
  const { fields, rows, plan } = found;
  const names = [];
  for (const [n] of fields) {
    let name = n;
    for (let k = 2; names.includes(name); k++) name = `${n}_${k}`;
    names.push(name);
  }
  const kept = rows.slice(0, MOST);
  return {
    cut: rows.length > MOST,
    reads: tables.filter((x) => plan.includes(x.name)).map((x) => x.name),
    columns: names.map((name, k) => ({
      name,
      type: /^Date/.test(fields[k][1])
        ? "date"
        : kept.some((r) => r[k] != null) &&
            kept.every((r) => r[k] == null || typeof r[k] === "number")
          ? "number"
          : "text",
    })),
    rows: kept.map((r) => Object.fromEntries(names.map((n, k) => [n, r[k]]))),
  };
}
