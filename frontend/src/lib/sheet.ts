import Papa from "papaparse";

// Reads a CSV or Excel file in the browser, so only its rows are sent to the
// API, never the file. Every cell is a string; blank rows are left out.

const isCsv = (file: File) => file.name.toLowerCase().endsWith(".csv");

/** The header row alone, for mapping columns before anything is sent. */
export async function readHeaders(file: File): Promise<string[]> {
  if (!isCsv(file)) return (await excelRows(file))[0] ?? [];
  return new Promise((resolve, reject) =>
    Papa.parse<string[]>(file, {
      preview: 1,
      skipEmptyLines: "greedy",
      complete: (results) => resolve((results.data[0] ?? []).map((cell) => cell.trim())),
      error: reject,
    }),
  );
}

/** The rows after the header, `size` at a time, in file order. */
export async function* readRows(file: File, size: number): AsyncGenerator<string[][]> {
  if (!isCsv(file)) {
    const rows = (await excelRows(file)).slice(1);
    for (let i = 0; i < rows.length; i += size) yield rows.slice(i, i + size);
    return;
  }
  // CSV is streamed: Papa pauses after each piece of the file until its rows
  // are sent, so a big file never sits in memory whole.
  let parser: Papa.Parser | undefined;
  let piece!: Promise<{ rows: string[][]; done: boolean }>;
  let deliver!: (value: { rows: string[][]; done: boolean }) => void;
  let fail!: (error: unknown) => void;
  const waitForPiece = () => {
    piece = new Promise((resolve, reject) => ((deliver = resolve), (fail = reject)));
  };
  waitForPiece();
  Papa.parse<string[]>(file, {
    skipEmptyLines: "greedy",
    chunkSize: 1024 * 1024,
    chunk: (results, handle) => {
      parser = handle;
      handle.pause();
      deliver({ rows: results.data, done: false });
    },
    complete: () => deliver({ rows: [], done: true }),
    error: (error) => fail(error),
  });
  const pending: string[][] = [];
  let header = true;
  for (;;) {
    const { rows, done } = await piece;
    for (const row of rows) {
      if (header) header = false;
      else pending.push(row);
    }
    while (pending.length >= size) yield pending.splice(0, size);
    if (done) break;
    waitForPiece();
    parser?.resume();
  }
  if (pending.length) yield pending;
}

// ponytail: SheetJS reads a workbook whole, so a very big Excel file needs a
// lot of browser memory; CSV is streamed. Kept for the file the user picked,
// so the headers and then the rows don't parse it twice.
let excel: { file: File; rows: Promise<string[][]> } | null = null;

function excelRows(file: File): Promise<string[][]> {
  if (excel?.file !== file) excel = { file, rows: parseExcel(file) };
  return excel.rows;
}

async function parseExcel(file: File): Promise<string[][]> {
  // Loaded only when an Excel file is picked: it's the biggest library here.
  const XLSX = await import("xlsx");
  const workbook = XLSX.read(await file.arrayBuffer(), { dense: true });
  const sheet = workbook.Sheets[workbook.SheetNames[0]];
  if (!sheet) return [];
  // raw: a number stays a number, so a phone stored as one isn't shown as
  // 9.19877E+11; whole numbers lose their ".0", as the API's reader did.
  const rows = XLSX.utils.sheet_to_json<unknown[]>(sheet, { header: 1, raw: true, defval: "", blankrows: false });
  return rows.map((row) => row.map((cell) => String(cell ?? "").trim()));
}
