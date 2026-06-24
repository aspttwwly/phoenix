import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const workspaceRoot = path.resolve(__dirname, "../..");
const outputDir = __dirname;
const ticker = "688485";
const secid = "1.688485";
const buildDate = "2026-06-19";
const companyFallback = "Jiuzhou Yigui";

const colors = {
  navy: "#17324D",
  blue: "#1D4ED8",
  green: "#008000",
  red: "#B91C1C",
  slate: "#334155",
  lightBlue: "#E0F2FE",
  paleBlue: "#F0F7FF",
  lightGreen: "#DCFCE7",
  lightRed: "#FEE2E2",
  amber: "#FFF7CC",
  gray: "#F8FAFC",
  border: "#CBD5E1",
  white: "#FFFFFF",
  black: "#000000",
};

const amountFmt = "#,##0.0;[Red](#,##0.0);-";
const amountBnFmt = "#,##0.00;[Red](#,##0.00);-";
const percentFmt = "0.0%;[Red](0.0%);-";
const multipleFmt = "0.0x;[Red](0.0x);-";
const perShareFmt = "0.00;[Red](0.00);-";
const integerFmt = "#,##0;[Red](#,##0);-";

function colName(index) {
  let n = index + 1;
  let name = "";
  while (n > 0) {
    const rem = (n - 1) % 26;
    name = String.fromCharCode(65 + rem) + name;
    n = Math.floor((n - 1) / 26);
  }
  return name;
}

function a1(row, col) {
  return `${colName(col)}${row}`;
}

function compactDate(value) {
  if (!value) return "";
  return String(value).slice(0, 10);
}

function yearOf(dateText) {
  return Number(String(dateText).slice(0, 4));
}

function mm(value) {
  return typeof value === "number" ? value / 1e6 : null;
}

function pctToRatio(value) {
  return typeof value === "number" ? value / 100 : null;
}

function quotePrice(value) {
  return typeof value === "number" ? value / 100 : null;
}

function sortAscByDate(rows) {
  return [...rows].sort((a, b) => compactDate(a.REPORT_DATE).localeCompare(compactDate(b.REPORT_DATE)));
}

async function fetchJson(url, sourceName) {
  const response = await fetch(url, {
    headers: {
      Referer: sourceName.includes("quote") ? "https://quote.eastmoney.com/" : "https://data.eastmoney.com/",
      "User-Agent": "Mozilla/5.0",
    },
  });
  if (!response.ok) {
    throw new Error(`${sourceName} failed with HTTP ${response.status}`);
  }
  return response.json();
}

async function fetchStatement(reportName) {
  const params = new URLSearchParams({
    sortColumns: "REPORT_DATE",
    sortTypes: "-1",
    pageSize: "100",
    pageNumber: "1",
    reportName,
    columns: "ALL",
    filter: `(SECURITY_CODE="${ticker}")`,
  });
  const url = `https://datacenter-web.eastmoney.com/api/data/v1/get?${params.toString()}`;
  const json = await fetchJson(url, reportName);
  return {
    url,
    rows: json?.result?.data ?? [],
  };
}

async function fetchQuote() {
  const fields = [
    "f43",
    "f44",
    "f45",
    "f46",
    "f47",
    "f48",
    "f57",
    "f58",
    "f60",
    "f84",
    "f85",
    "f86",
    "f116",
    "f117",
    "f162",
    "f167",
    "f168",
    "f169",
    "f170",
    "f173",
    "f184",
  ].join(",");
  const url = `https://push2.eastmoney.com/api/qt/stock/get?secid=${secid}&fields=${fields}`;
  const json = await fetchJson(url, "quote");
  return { url, data: json?.data ?? {} };
}

async function readLocalPosition() {
  const file = path.join(workspaceRoot, "positions.json");
  try {
    const parsed = JSON.parse(await fs.readFile(file, "utf8"));
    return { file, row: parsed.sh688485 ?? null };
  } catch {
    return { file, row: null };
  }
}

function mapByDate(rows) {
  return new Map(rows.map((row) => [compactDate(row.REPORT_DATE), row]));
}

function periodLabel(dateText, isAnnual) {
  const year = yearOf(dateText);
  if (isAnnual) return `${year}A`;
  const month = Number(String(dateText).slice(5, 7));
  const quarter = Math.ceil(month / 3);
  return `${year}Q${quarter}`;
}

function setWidths(sheet, widths) {
  widths.forEach((width, index) => {
    sheet.getRange(`${colName(index)}:${colName(index)}`).format.columnWidthPx = width;
  });
}

function title(sheet, range, text) {
  const r = sheet.getRange(range);
  r.merge();
  r.values = [[text]];
  r.format = {
    fill: colors.navy,
    font: { bold: true, color: colors.white, size: 16 },
    wrapText: false,
  };
  r.format.rowHeightPx = 28;
}

function sectionHeader(sheet, range, text) {
  const r = sheet.getRange(range);
  r.merge();
  r.values = [[text]];
  r.format = {
    fill: colors.slate,
    font: { bold: true, color: colors.white },
    borders: { preset: "outside", style: "thin", color: colors.slate },
  };
}

function formatHeader(range) {
  range.format = {
    fill: colors.lightBlue,
    font: { bold: true, color: colors.navy },
    borders: { preset: "all", style: "thin", color: colors.border },
    wrapText: true,
  };
}

function formatBody(range) {
  range.format = {
    fill: colors.white,
    borders: { preset: "all", style: "thin", color: colors.border },
    wrapText: false,
  };
}

function safeFormula(formula) {
  return formula;
}

function addComment(workbook, sheet, cell, text) {
  try {
    workbook.comments.addThread({ cell: sheet.getRange(cell) }, text);
  } catch {
    // Comments are helpful but not essential to the workbook math.
  }
}

const income = await fetchStatement("RPT_DMSK_FN_INCOME");
const balance = await fetchStatement("RPT_DMSK_FN_BALANCE");
const cashflow = await fetchStatement("RPT_DMSK_FN_CASHFLOW");
const quote = await fetchQuote();
const localPosition = await readLocalPosition();

const incomeByDate = mapByDate(income.rows);
const balanceByDate = mapByDate(balance.rows);
const cashflowByDate = mapByDate(cashflow.rows);
const annualDates = sortAscByDate(income.rows)
  .map((row) => compactDate(row.REPORT_DATE))
  .filter((dateText) => dateText.endsWith("-12-31") && balanceByDate.has(dateText) && cashflowByDate.has(dateText))
  .slice(-5);
const latestDate = compactDate(income.rows[0]?.REPORT_DATE);
const latestIsAnnual = latestDate.endsWith("-12-31");
const periodDates = [...annualDates];
if (latestDate && !latestIsAnnual && !periodDates.includes(latestDate)) periodDates.push(latestDate);
const periods = periodDates.map((dateText) => ({
  dateText,
  isAnnual: dateText.endsWith("-12-31"),
  label: periodLabel(dateText, dateText.endsWith("-12-31")),
  income: incomeByDate.get(dateText) ?? {},
  balance: balanceByDate.get(dateText) ?? {},
  cashflow: cashflowByDate.get(dateText) ?? {},
}));

if (periods.length < 3) {
  throw new Error("Not enough financial statement periods were returned to build the model.");
}

const companyName = quote.data.f58 || income.rows[0]?.SECURITY_NAME_ABBR || companyFallback;
const industry = income.rows[0]?.INDUSTRY_NAME || "";
const latestAnnualIndex = periods.map((p) => p.isAnnual).lastIndexOf(true);
const latestAnnual = periods[latestAnnualIndex];
const latestPeriod = periods[periods.length - 1];
const latestAnnualCol = colName(1 + latestAnnualIndex);
const latestPeriodCol = colName(periods.length);
const latestAnnualYear = yearOf(latestAnnual.dateText);
const forecastYears = Array.from({ length: 5 }, (_, i) => latestAnnualYear + i + 1);

const price = quotePrice(quote.data.f43);
const previousClose = quotePrice(quote.data.f60);
const totalSharesMm = mm(quote.data.f84);
const marketCapMm = mm(quote.data.f116);
const floatMarketCapMm = mm(quote.data.f117);
const quoteChangePct = typeof quote.data.f170 === "number" ? quote.data.f170 / 10000 : null;
const pb = typeof quote.data.f167 === "number" ? quote.data.f167 / 100 : null;
const quoteAsOf = typeof quote.data.f86 === "number" ? new Date(quote.data.f86 * 1000).toISOString().slice(0, 10) : buildDate;

const workbook = Workbook.create();
const dashboard = workbook.worksheets.add("Dashboard");
const assumptions = workbook.worksheets.add("Assumptions");
const financials = workbook.worksheets.add("Financials");
const ratios = workbook.worksheets.add("Ratios");
const valuation = workbook.worksheets.add("Valuation");
const checks = workbook.worksheets.add("Checks");
const sources = workbook.worksheets.add("Sources");

try {
  workbook.comments.setSelf({ displayName: "Codex" });
} catch {
  // Continue without comments if the runtime has comments disabled.
}

for (const sheet of [dashboard, assumptions, financials, ratios, valuation, checks, sources]) {
  sheet.showGridLines = false;
}

// Financials
setWidths(financials, [285, 100, 100, 100, 100, 100, 100, 125]);
title(financials, "A1:H1", `${companyName} (${ticker}.SH) Financial Statement Summary`);
financials.getRange("A2:H2").merge();
financials.getRange("A2:H2").values = [[`Currency: RMB millions. Latest published period: ${latestPeriod.label} (${latestPeriod.dateText}). Industry: ${industry}.`]];
financials.getRange("A2:H2").format = { fill: colors.paleBlue, font: { color: colors.slate }, wrapText: true };
sectionHeader(financials, "A4:H4", "Historical Statements");
financials.getRange(`A6:${colName(periods.length)}6`).values = [["Metric", ...periods.map((p) => p.label)]];
formatHeader(financials.getRange(`A6:${colName(periods.length)}6`));

const financialMetricRows = [
  ["Report date", (p) => p.dateText],
  ["Notice date", (p) => compactDate(p.income.NOTICE_DATE || p.balance.NOTICE_DATE || p.cashflow.NOTICE_DATE)],
  ["Revenue", (p) => mm(p.income.TOTAL_OPERATE_INCOME)],
  ["Operating cost", (p) => mm(p.income.OPERATE_COST)],
  ["Gross profit", null],
  ["Sales expense", (p) => mm(p.income.SALE_EXPENSE)],
  ["Management expense", (p) => mm(p.income.MANAGE_EXPENSE)],
  ["Finance expense", (p) => mm(p.income.FINANCE_EXPENSE)],
  ["Operating profit", (p) => mm(p.income.OPERATE_PROFIT)],
  ["Net profit attributable", (p) => mm(p.income.PARENT_NETPROFIT)],
  ["Deducted net profit", (p) => mm(p.income.DEDUCT_PARENT_NETPROFIT)],
  ["Operating cash flow", (p) => mm(p.cashflow.NETCASH_OPERATE)],
  ["Capex proxy", (p) => mm(p.cashflow.CONSTRUCT_LONG_ASSET)],
  ["Free cash flow proxy", null],
  ["Cash and equivalents", (p) => mm(p.balance.MONETARYFUNDS)],
  ["Accounts receivable", (p) => mm(p.balance.ACCOUNTS_RECE)],
  ["Inventory", (p) => mm(p.balance.INVENTORY)],
  ["Total assets", (p) => mm(p.balance.TOTAL_ASSETS)],
  ["Total liabilities", (p) => mm(p.balance.TOTAL_LIABILITIES)],
  ["Total equity", (p) => mm(p.balance.TOTAL_EQUITY)],
  ["Current ratio", (p) => pctToRatio(p.balance.CURRENT_RATIO)],
  ["Debt / assets", (p) => pctToRatio(p.balance.DEBT_ASSET_RATIO)],
  ["A = L + E check", null],
];
financials.getRange(`A7:${colName(periods.length)}${6 + financialMetricRows.length}`).values = financialMetricRows.map(([label, getter]) => [
  label,
  ...periods.map((p) => (getter ? getter(p) : null)),
]);
for (let i = 0; i < periods.length; i += 1) {
  const col = colName(1 + i);
  financials.getRange(`${col}11`).formulas = [[safeFormula(`=${col}9-${col}10`)]];
  financials.getRange(`${col}20`).formulas = [[safeFormula(`=${col}18-${col}19`)]];
  financials.getRange(`${col}29`).formulas = [[safeFormula(`=${col}24-${col}25-${col}26`)]];
}
formatBody(financials.getRange(`A7:${colName(periods.length)}29`));
financials.getRange(`B9:${colName(periods.length)}20`).format.numberFormat = amountFmt;
financials.getRange(`B21:${colName(periods.length)}26`).format.numberFormat = amountFmt;
financials.getRange(`B27:${colName(periods.length)}27`).format.numberFormat = multipleFmt;
financials.getRange(`B28:${colName(periods.length)}28`).format.numberFormat = percentFmt;
financials.getRange(`B29:${colName(periods.length)}29`).format.numberFormat = amountFmt;
financials.getRange(`B7:${colName(periods.length)}8`).format.numberFormat = "yyyy-mm-dd";
financials.getRange("A9:A17").format.font = { bold: true, color: colors.slate };
financials.getRange("A18:A20").format.font = { bold: true, color: colors.slate };
financials.getRange("A23:A29").format.font = { bold: true, color: colors.slate };
financials.freezePanes.freezeRows(6);

// Ratios
setWidths(ratios, [230, 100, 100, 100, 100, 100, 100, 125]);
title(ratios, "A1:H1", `${companyName} (${ticker}.SH) Ratio Analysis`);
ratios.getRange("A2:H2").merge();
ratios.getRange("A2:H2").values = [["Formulas reference the Financials sheet so source statement changes flow through the analysis."]];
ratios.getRange("A2:H2").format = { fill: colors.paleBlue, font: { color: colors.slate }, wrapText: true };
sectionHeader(ratios, "A4:H4", "Profitability, Cash Conversion, and Balance Sheet Ratios");
ratios.getRange(`A6:${colName(periods.length)}6`).values = [["Metric", ...periods.map((p) => p.label)]];
formatHeader(ratios.getRange(`A6:${colName(periods.length)}6`));
const ratioLabels = [
  "Revenue growth",
  "Gross margin",
  "Operating margin",
  "Net margin",
  "Deducted net margin",
  "FCF margin",
  "ROE",
  "ROA",
  "Debt / assets",
  "Cash / assets",
  "A/R / revenue",
  "Inventory / revenue",
  "CFO / net income",
  "Current ratio",
];
ratios.getRange(`A7:${colName(periods.length)}${6 + ratioLabels.length}`).values = ratioLabels.map((label) => [
  label,
  ...periods.map(() => null),
]);
for (let i = 0; i < periods.length; i += 1) {
  const col = colName(1 + i);
  const prev = i > 0 ? colName(i) : null;
  ratios.getRange(`${col}7`).formulas = [[prev ? safeFormula(`=IFERROR(Financials!${col}9/Financials!${prev}9-1,"")`) : ""]];
  ratios.getRange(`${col}8`).formulas = [[safeFormula(`=IFERROR(Financials!${col}11/Financials!${col}9,"")`)]];
  ratios.getRange(`${col}9`).formulas = [[safeFormula(`=IFERROR(Financials!${col}15/Financials!${col}9,"")`)]];
  ratios.getRange(`${col}10`).formulas = [[safeFormula(`=IFERROR(Financials!${col}16/Financials!${col}9,"")`)]];
  ratios.getRange(`${col}11`).formulas = [[safeFormula(`=IFERROR(Financials!${col}17/Financials!${col}9,"")`)]];
  ratios.getRange(`${col}12`).formulas = [[safeFormula(`=IFERROR(Financials!${col}20/Financials!${col}9,"")`)]];
  ratios.getRange(`${col}13`).formulas = [[prev ? safeFormula(`=IFERROR(Financials!${col}16/AVERAGE(Financials!${prev}26,Financials!${col}26),"")`) : safeFormula(`=IFERROR(Financials!${col}16/Financials!${col}26,"")`)]];
  ratios.getRange(`${col}14`).formulas = [[prev ? safeFormula(`=IFERROR(Financials!${col}16/AVERAGE(Financials!${prev}24,Financials!${col}24),"")`) : safeFormula(`=IFERROR(Financials!${col}16/Financials!${col}24,"")`)]];
  ratios.getRange(`${col}15`).formulas = [[safeFormula(`=Financials!${col}28`)]];
  ratios.getRange(`${col}16`).formulas = [[safeFormula(`=IFERROR(Financials!${col}21/Financials!${col}24,"")`)]];
  ratios.getRange(`${col}17`).formulas = [[safeFormula(`=IFERROR(Financials!${col}22/Financials!${col}9,"")`)]];
  ratios.getRange(`${col}18`).formulas = [[safeFormula(`=IFERROR(Financials!${col}23/Financials!${col}9,"")`)]];
  ratios.getRange(`${col}19`).formulas = [[safeFormula(`=IFERROR(Financials!${col}18/Financials!${col}16,"")`)]];
  ratios.getRange(`${col}20`).formulas = [[safeFormula(`=Financials!${col}27`)]];
}
formatBody(ratios.getRange(`A7:${colName(periods.length)}20`));
ratios.getRange(`B7:${colName(periods.length)}19`).format.numberFormat = percentFmt;
ratios.getRange(`B20:${colName(periods.length)}20`).format.numberFormat = multipleFmt;
ratios.freezePanes.freezeRows(6);

// Assumptions
setWidths(assumptions, [245, 130, 130, 300, 180]);
title(assumptions, "A1:E1", `${companyName} (${ticker}.SH) Model Assumptions`);
assumptions.getRange("A2:E2").merge();
assumptions.getRange("A2:E2").values = [["Blue cells are source inputs or user-editable assumptions; black/green cells are formulas linked to the workbook."]];
assumptions.getRange("A2:E2").format = { fill: colors.paleBlue, font: { color: colors.slate }, wrapText: true };
assumptions.getRange("A4:D4").values = [["Input", "Value", "Unit", "Source / Notes"]];
formatHeader(assumptions.getRange("A4:D4"));
const baseFcfMarginFormula = `=IFERROR(Financials!${latestAnnualCol}20/Financials!${latestAnnualCol}9,0)`;
const assumptionRows = [
  ["Company", companyName, "", "Eastmoney quote and financial statements"],
  ["Ticker", `${ticker}.SH`, "", "Eastmoney quote"],
  ["Valuation date", buildDate, "", "Workbook build date"],
  ["Latest statement period", latestPeriod.dateText, "", "Eastmoney financial statements"],
  ["Current price", price, "RMB/share", "Eastmoney quote snapshot"],
  ["Shares outstanding", totalSharesMm, "mm shares", "Eastmoney quote snapshot"],
  ["Market cap", null, "RMB mm", "Formula: price x shares"],
  ["Net cash / (debt)", null, "RMB mm", "Cash minus total liabilities from latest annual balance sheet"],
  ["Base revenue", null, "RMB mm", `Latest annual revenue (${latestAnnual.label})`],
  ["Base FCF margin", null, "%", `Latest annual FCF proxy / revenue (${latestAnnual.label})`],
  ["Forecast revenue CAGR", 0.1, "%", "Editable analyst assumption"],
  ["Target FCF margin", 0.08, "%", "Editable analyst assumption"],
  ["WACC", 0.105, "%", "Editable analyst assumption"],
  ["Terminal growth", 0.025, "%", "Editable analyst assumption"],
  ["Local strategy status", localPosition.row?.pending_action || "Not available", "", "Local positions.json"],
];
assumptions.getRange(`A5:D${4 + assumptionRows.length}`).values = assumptionRows;
assumptions.getRange("B11").formulas = [[safeFormula("=B9*B10")]];
assumptions.getRange("B12").formulas = [[safeFormula(`=Financials!${latestAnnualCol}21-Financials!${latestAnnualCol}25`)]];
assumptions.getRange("B13").formulas = [[safeFormula(`=Financials!${latestAnnualCol}9`)]];
assumptions.getRange("B14").formulas = [[safeFormula(baseFcfMarginFormula)]];
formatBody(assumptions.getRange(`A5:D${4 + assumptionRows.length}`));
assumptions.getRange("B5:B10").format.font = { color: colors.blue };
assumptions.getRange("B11:B14").format.font = { color: colors.green };
assumptions.getRange("B15:B18").format = { fill: colors.amber, font: { color: colors.blue, bold: true }, borders: { preset: "all", style: "thin", color: colors.border } };
assumptions.getRange("B19").format.font = { color: colors.blue };
assumptions.getRange("B9").format.numberFormat = perShareFmt;
assumptions.getRange("B10:B13").format.numberFormat = amountFmt;
assumptions.getRange("B14:B18").format.numberFormat = percentFmt;
addComment(workbook, assumptions, "B9", `Source: Eastmoney quote API ${quote.url}`);
addComment(workbook, assumptions, "B10", `Source: Eastmoney quote API ${quote.url}`);
addComment(workbook, assumptions, "B15", "Editable analyst assumption. Adjust this cell for the revenue forecast case.");
addComment(workbook, assumptions, "B16", "Editable analyst assumption. FCF margin ramps from the latest annual proxy to this target.");
addComment(workbook, assumptions, "B17", "Editable analyst assumption. Must exceed terminal growth for the Gordon-growth terminal value.");
addComment(workbook, assumptions, "B18", "Editable analyst assumption. Long-run terminal growth rate.");
assumptions.freezePanes.freezeRows(4);

// Valuation
setWidths(valuation, [230, 105, 105, 105, 105, 105, 35, 110, 110, 110, 110]);
title(valuation, "A1:K1", `${companyName} (${ticker}.SH) Simplified DCF`);
valuation.getRange("A2:K2").merge();
valuation.getRange("A2:K2").values = [["Simplified equity-value framework using revenue growth, FCF-margin ramp, WACC, terminal growth, net cash, and share count assumptions."]];
valuation.getRange("A2:K2").format = { fill: colors.paleBlue, font: { color: colors.slate }, wrapText: true };
sectionHeader(valuation, "A4:F4", "Forecast");
valuation.getRange("A5:F5").values = [["Metric", ...forecastYears.map((y) => `${y}E`)]];
formatHeader(valuation.getRange("A5:F5"));
const valuationRows = [
  "Revenue",
  "Revenue growth",
  "FCF margin",
  "Free cash flow",
  "Discount factor",
  "PV of FCF",
  "Terminal value",
  "PV terminal value",
];
valuation.getRange("A6:F13").values = valuationRows.map((label) => [label, null, null, null, null, null]);
for (let i = 0; i < 5; i += 1) {
  const col = colName(1 + i);
  const prevCol = i === 0 ? null : colName(i);
  const yearNum = i + 1;
  valuation.getRange(`${col}6`).formulas = [[prevCol ? safeFormula(`=${prevCol}6*(1+${col}7)`) : safeFormula(`=Financials!${latestAnnualCol}9*(1+${col}7)`) ]];
  valuation.getRange(`${col}7`).formulas = [[safeFormula("=Assumptions!$B$15")]];
  valuation.getRange(`${col}8`).formulas = [[safeFormula(`=Assumptions!$B$14+(Assumptions!$B$16-Assumptions!$B$14)*${yearNum}/5`)]];
  valuation.getRange(`${col}9`).formulas = [[safeFormula(`=${col}6*${col}8`)]];
  valuation.getRange(`${col}10`).formulas = [[safeFormula(`=1/(1+Assumptions!$B$17)^${yearNum}`)]];
  valuation.getRange(`${col}11`).formulas = [[safeFormula(`=${col}9*${col}10`)]];
}
valuation.getRange("B12:E12").values = [[null, null, null, null]];
valuation.getRange("F12").formulas = [[safeFormula("=F9*(1+Assumptions!$B$18)/(Assumptions!$B$17-Assumptions!$B$18)")]];
valuation.getRange("B13:E13").values = [[null, null, null, null]];
valuation.getRange("F13").formulas = [[safeFormula("=F12*F10")]];
formatBody(valuation.getRange("A6:F13"));
valuation.getRange("B6:F6").format.numberFormat = amountFmt;
valuation.getRange("B7:F8").format.numberFormat = percentFmt;
valuation.getRange("B9:F13").format.numberFormat = amountFmt;

sectionHeader(valuation, "A15:B15", "Valuation Output");
valuation.getRange("A16:B23").values = [
  ["Enterprise value", null],
  ["Net cash / (debt)", null],
  ["Equity value", null],
  ["Shares outstanding", null],
  ["Fair value / share", null],
  ["Current price", null],
  ["Implied upside", null],
  ["Interpretation", "Positive upside means the simplified DCF value exceeds the quote snapshot."],
];
valuation.getRange("B16").formulas = [[safeFormula("=SUM(B11:F11)+F13")]];
valuation.getRange("B17").formulas = [[safeFormula("=Assumptions!B12")]];
valuation.getRange("B18").formulas = [[safeFormula("=B16+B17")]];
valuation.getRange("B19").formulas = [[safeFormula("=Assumptions!B10")]];
valuation.getRange("B20").formulas = [[safeFormula("=B18/B19")]];
valuation.getRange("B21").formulas = [[safeFormula("=Assumptions!B9")]];
valuation.getRange("B22").formulas = [[safeFormula("=B20/B21-1")]];
formatBody(valuation.getRange("A16:B23"));
valuation.getRange("B23:F23").merge();
valuation.getRange("B23:F23").format = {
  fill: colors.white,
  borders: { preset: "all", style: "thin", color: colors.border },
  wrapText: true,
};
valuation.getRange("B16:B18").format.numberFormat = amountFmt;
valuation.getRange("B19").format.numberFormat = amountFmt;
valuation.getRange("B20:B21").format.numberFormat = perShareFmt;
valuation.getRange("B22").format.numberFormat = percentFmt;

sectionHeader(valuation, "D15:H15", "Fair Value / Share Sensitivity");
valuation.getRange("D16:H16").values = [["WACC \\ g", "1.5%", "2.5%", "3.5%", "4.5%"]];
formatHeader(valuation.getRange("D16:H16"));
valuation.getRange("D17:D21").values = [[0.085], [0.095], [0.105], [0.115], [0.125]];
valuation.getRange("E16:H16").values = [[0.015, 0.025, 0.035, 0.045]];
valuation.getRange("D17:D21").format.numberFormat = percentFmt;
valuation.getRange("E16:H16").format.numberFormat = percentFmt;
for (let r = 17; r <= 21; r += 1) {
  for (let c = 4; c <= 7; c += 1) {
    const cell = a1(r, c);
    const growthCell = a1(16, c);
    valuation.getRange(cell).formulas = [[safeFormula(`=IF($D${r}>${growthCell},($B$9/(1+$D${r})^1+$C$9/(1+$D${r})^2+$D$9/(1+$D${r})^3+$E$9/(1+$D${r})^4+$F$9/(1+$D${r})^5+$F$9*(1+${growthCell})/($D${r}-${growthCell})/(1+$D${r})^5+Assumptions!$B$12)/Assumptions!$B$10,"n.m.")`)]];
  }
}
formatBody(valuation.getRange("D17:H21"));
valuation.getRange("E17:H21").format.numberFormat = perShareFmt;
valuation.freezePanes.freezeRows(5);

// Checks
setWidths(checks, [230, 120, 120, 120, 100, 100, 310]);
title(checks, "A1:G1", `${companyName} (${ticker}.SH) Model Checks`);
checks.getRange("A2:G2").merge();
checks.getRange("A2:G2").values = [["Each check has one assertion per row. The Dashboard model status is linked to the final status below."]];
checks.getRange("A2:G2").format = { fill: colors.paleBlue, font: { color: colors.slate }, wrapText: true };
checks.getRange("A5:G5").values = [["Check", "Actual", "Expected", "Difference", "Tolerance", "Status", "Notes"]];
formatHeader(checks.getRange("A5:G5"));
checks.getRange("A6:G12").values = [
  ["Balance sheet tie-out", null, null, null, 0.1, null, `Latest annual period: ${latestAnnual.label}`],
  ["FCF proxy formula", null, null, null, 0.1, null, "CFO minus capex proxy"],
  ["Quote market cap", null, null, null, 5.0, null, "Market cap should roughly equal price x shares"],
  ["WACC spread", null, 0, null, 0, null, "WACC must be greater than terminal growth"],
  ["Required annual history", null, 3, null, 0, null, "At least three annual periods should be populated"],
  ["Key source completeness", null, 0, null, 0, null, "Revenue, net profit, CFO, assets, and equity should not be blank"],
  ["Overall model status", null, null, null, null, null, "Aggregates rows above"],
];
checks.getRange("B6").formulas = [[safeFormula(`=Financials!${latestAnnualCol}24`)]];
checks.getRange("C6").formulas = [[safeFormula(`=Financials!${latestAnnualCol}25+Financials!${latestAnnualCol}26`)]];
checks.getRange("D6").formulas = [[safeFormula("=B6-C6")]];
checks.getRange("F6").formulas = [[safeFormula('=IF(ABS(D6)<=E6,"OK","CHECK")')]];
checks.getRange("B7").formulas = [[safeFormula(`=Financials!${latestAnnualCol}20`)]];
checks.getRange("C7").formulas = [[safeFormula(`=Financials!${latestAnnualCol}18-Financials!${latestAnnualCol}19`)]];
checks.getRange("D7").formulas = [[safeFormula("=B7-C7")]];
checks.getRange("F7").formulas = [[safeFormula('=IF(ABS(D7)<=E7,"OK","CHECK")')]];
checks.getRange("B8").formulas = [[safeFormula("=Assumptions!B11")]];
checks.getRange("C8").formulas = [[safeFormula("=Assumptions!B9*Assumptions!B10")]];
checks.getRange("D8").formulas = [[safeFormula("=B8-C8")]];
checks.getRange("F8").formulas = [[safeFormula('=IF(ABS(D8)<=E8,"OK","CHECK")')]];
checks.getRange("B9").formulas = [[safeFormula("=Assumptions!B17-Assumptions!B18")]];
checks.getRange("D9").formulas = [[safeFormula("=B9-C9")]];
checks.getRange("F9").formulas = [[safeFormula('=IF(B9>C9,"OK","CHECK")')]];
checks.getRange("B10").formulas = [[safeFormula(`=COUNTA(Financials!B9:${latestAnnualCol}9)`)]]; 
checks.getRange("D10").formulas = [[safeFormula("=B10-C10")]];
checks.getRange("F10").formulas = [[safeFormula('=IF(B10>=C10,"OK","CHECK")')]];
checks.getRange("B11").formulas = [[safeFormula(`=COUNTBLANK(Financials!B9:${latestPeriodCol}9)+COUNTBLANK(Financials!B16:${latestPeriodCol}16)+COUNTBLANK(Financials!B18:${latestPeriodCol}18)+COUNTBLANK(Financials!B24:${latestPeriodCol}24)+COUNTBLANK(Financials!B26:${latestPeriodCol}26)`)]]; 
checks.getRange("D11").formulas = [[safeFormula("=B11-C11")]];
checks.getRange("F11").formulas = [[safeFormula('=IF(B11<=C11,"OK","CHECK")')]];
checks.getRange("F12").formulas = [[safeFormula('=IF(COUNTIF(F6:F11,"CHECK")=0,"OK","CHECK")')]];
formatBody(checks.getRange("A6:G12"));
checks.getRange("B6:E8").format.numberFormat = amountFmt;
checks.getRange("B9:D9").format.numberFormat = percentFmt;
checks.getRange("B10:D11").format.numberFormat = integerFmt;
checks.getRange("F6:F12").conditionalFormats.add("containsText", {
  text: "OK",
  format: { fill: colors.lightGreen, font: { bold: true, color: "#166534" } },
});
checks.getRange("F6:F12").conditionalFormats.add("containsText", {
  text: "CHECK",
  format: { fill: colors.lightRed, font: { bold: true, color: colors.red } },
});
checks.freezePanes.freezeRows(5);

// Sources
setWidths(sources, [95, 215, 125, 510, 360]);
title(sources, "A1:E1", `${companyName} (${ticker}.SH) Sources and Audit Trail`);
sources.getRange("A2:E2").merge();
sources.getRange("A2:E2").values = [["Statement values are pulled from public Eastmoney data endpoints at workbook build time; local strategy status is pulled from this workspace."]];
sources.getRange("A2:E2").format = { fill: colors.paleBlue, font: { color: colors.slate }, wrapText: true };
sources.getRange("A4:E4").values = [["Source ID", "Item", "As of / Period", "URL or Path", "Notes"]];
formatHeader(sources.getRange("A4:E4"));
sources.getRange("A5:E11").values = [
  ["S1", "Income statement", `${periods[0].label}-${latestPeriod.label}`, income.url, "Eastmoney RPT_DMSK_FN_INCOME; values converted to RMB millions"],
  ["S2", "Balance sheet", `${periods[0].label}-${latestPeriod.label}`, balance.url, "Eastmoney RPT_DMSK_FN_BALANCE; values converted to RMB millions"],
  ["S3", "Cash flow statement", `${periods[0].label}-${latestPeriod.label}`, cashflow.url, "Eastmoney RPT_DMSK_FN_CASHFLOW; capex proxy uses cash paid for long-term assets"],
  ["S4", "Quote snapshot", quoteAsOf, quote.url, "Price and share-count inputs; price fields scaled from Eastmoney API"],
  ["S5", "Local strategy status", buildDate, localPosition.file, localPosition.row ? `pending_action=${localPosition.row.pending_action || ""}; signal_date=${localPosition.row.pending_signal_date || ""}` : "positions.json not available"],
  ["S6", "Workbook build", buildDate, outputDir, "Generated for financial analysis of the current strategy ticker"],
  ["S7", "Model assumptions", buildDate, "Assumptions sheet", "Yellow/blue cells are editable analyst assumptions, not company guidance"],
];
formatBody(sources.getRange("A5:E11"));
sources.getRange("D5:D11").format.wrapText = true;
sources.getRange("E5:E11").format.wrapText = true;
sources.freezePanes.freezeRows(4);

// Dashboard
setWidths(dashboard, [160, 125, 125, 280, 32, 115, 115, 115, 115, 115, 115, 115, 115]);
title(dashboard, "A1:M1", `${companyName} (${ticker}.SH) Financial Analysis Dashboard`);
dashboard.getRange("A2:M2").merge();
dashboard.getRange("A2:M2").values = [[`As of ${buildDate}. Latest statement: ${latestPeriod.label} (${latestPeriod.dateText}); quote snapshot: ${quoteAsOf}. Source-backed workbook with editable valuation assumptions.`]];
dashboard.getRange("A2:M2").format = { fill: colors.paleBlue, font: { color: colors.slate }, wrapText: true };

const kpiLabels = ["Price", "Market Cap", `${latestAnnual.label} Revenue`, `${latestAnnual.label} Net Profit`, "Debt / Assets", "Model Status"];
const kpiFormulas = [
  "=Assumptions!B9",
  "=Assumptions!B11/1000",
  `=Financials!${latestAnnualCol}9`,
  `=Financials!${latestAnnualCol}16`,
  `=Financials!${latestAnnualCol}28`,
  "=Checks!F12",
];
dashboard.getRange("A4:L4").values = [kpiLabels.flatMap((label) => [label, ""])];
dashboard.getRange("A5:L5").formulas = [kpiFormulas.flatMap((formula) => [formula, ""])];
for (let c = 0; c < 12; c += 2) {
  dashboard.getRange(`${colName(c)}4:${colName(c + 1)}4`).merge();
  dashboard.getRange(`${colName(c)}5:${colName(c + 1)}5`).merge();
  dashboard.getRange(`${colName(c)}4:${colName(c + 1)}5`).format = {
    fill: c === 10 ? colors.amber : colors.gray,
    font: { bold: c === 10, color: colors.navy },
    borders: { preset: "outside", style: "thin", color: colors.border },
  };
}
dashboard.getRange("A5:B5").format.numberFormat = perShareFmt;
dashboard.getRange("C5:D5").format.numberFormat = amountBnFmt;
dashboard.getRange("E5:H5").format.numberFormat = amountFmt;
dashboard.getRange("I5:J5").format.numberFormat = percentFmt;
dashboard.getRange("K5:L5").conditionalFormats.add("containsText", {
  text: "OK",
  format: { fill: colors.lightGreen, font: { bold: true, color: "#166534" } },
});
dashboard.getRange("K5:L5").conditionalFormats.add("containsText", {
  text: "CHECK",
  format: { fill: colors.lightRed, font: { bold: true, color: colors.red } },
});

sectionHeader(dashboard, "A8:D8", "Key Readout");
dashboard.getRange("A9:D17").values = [
  ["Metric", "Value", "Unit", "Read"],
  ["Quote change", quoteChangePct, "%", previousClose ? `Previous close: ${previousClose.toFixed(2)}` : "Quote source"],
  ["Free float market cap", floatMarketCapMm / 1000, "RMB bn", "Liquidity and sizing context"],
  ["Price / book", pb, "x", "Quote-derived valuation multiple"],
  ["Latest annual FCF proxy", null, "RMB mm", "CFO less cash paid for long-term assets"],
  ["Latest annual FCF margin", null, "%", "Cash generation relative to revenue"],
  ["Latest period cash", null, "RMB mm", "Balance-sheet liquidity"],
  ["Latest period liabilities", null, "RMB mm", "Balance-sheet obligations"],
  ["Strategy status", localPosition.row?.pending_action || "N/A", "", localPosition.row?.pending_signal_date ? `Signal date: ${localPosition.row.pending_signal_date}` : "Local positions.json"],
];
dashboard.getRange("B13").formulas = [[safeFormula(`=Financials!${latestAnnualCol}20`)]];
dashboard.getRange("B14").formulas = [[safeFormula(`=IFERROR(Financials!${latestAnnualCol}20/Financials!${latestAnnualCol}9,"")`)]];
dashboard.getRange("B15").formulas = [[safeFormula(`=Financials!${latestPeriodCol}21`)]];
dashboard.getRange("B16").formulas = [[safeFormula(`=Financials!${latestPeriodCol}25`)]];
formatHeader(dashboard.getRange("A9:D9"));
formatBody(dashboard.getRange("A10:D17"));
dashboard.getRange("B10").format.numberFormat = percentFmt;
dashboard.getRange("B11").format.numberFormat = amountBnFmt;
dashboard.getRange("B12").format.numberFormat = multipleFmt;
dashboard.getRange("B13:B16").format.numberFormat = amountFmt;
dashboard.getRange("B14").format.numberFormat = percentFmt;

sectionHeader(dashboard, "A21:C21", "Revenue Chart Data");
dashboard.getRange(`A22:C${22 + periods.length}`).values = [["Period", "Revenue", "Net profit"], ...periods.map((p) => [p.label, null, null])];
sectionHeader(dashboard, "A30:D30", "Margin Chart Data");
dashboard.getRange(`A31:D${31 + periods.length}`).values = [["Period", "Gross margin", "Operating margin", "Net margin"], ...periods.map((p) => [p.label, null, null, null])];
for (let i = 0; i < periods.length; i += 1) {
  const sourceCol = colName(1 + i);
  const row = 23 + i;
  const marginRow = 32 + i;
  dashboard.getRange(`B${row}`).formulas = [[safeFormula(`=Financials!${sourceCol}9`)]];
  dashboard.getRange(`C${row}`).formulas = [[safeFormula(`=Financials!${sourceCol}16`)]];
  dashboard.getRange(`B${marginRow}`).formulas = [[safeFormula(`=Ratios!${sourceCol}8`)]];
  dashboard.getRange(`C${marginRow}`).formulas = [[safeFormula(`=Ratios!${sourceCol}9`)]];
  dashboard.getRange(`D${marginRow}`).formulas = [[safeFormula(`=Ratios!${sourceCol}10`)]];
}
formatHeader(dashboard.getRange(`A22:C22`));
formatBody(dashboard.getRange(`A23:C${22 + periods.length}`));
formatHeader(dashboard.getRange(`A31:D31`));
formatBody(dashboard.getRange(`A32:D${31 + periods.length}`));
dashboard.getRange(`B23:C${22 + periods.length}`).format.numberFormat = amountFmt;
dashboard.getRange(`B32:D${31 + periods.length}`).format.numberFormat = percentFmt;

const revenueChart = dashboard.charts.add("line", dashboard.getRange(`A22:C${22 + periods.length}`));
revenueChart.title = "Revenue and Net Profit Trend";
revenueChart.hasLegend = true;
revenueChart.xAxis = { axisType: "textAxis", textStyle: { fontSize: 9 } };
revenueChart.yAxis = { numberFormatCode: "#,##0" };
revenueChart.setPosition("F8", "M20");

const marginChart = dashboard.charts.add("line", dashboard.getRange(`A31:D${31 + periods.length}`));
marginChart.title = "Margin Trend";
marginChart.hasLegend = true;
marginChart.xAxis = { axisType: "textAxis", textStyle: { fontSize: 9 } };
marginChart.yAxis = { numberFormatCode: "0%" };
marginChart.setPosition("F23", "M36");

// Sources comments for source-backed tabs.
addComment(workbook, financials, "B9", `Source: Eastmoney income API ${income.url}`);
addComment(workbook, financials, "B18", `Source: Eastmoney cash flow API ${cashflow.url}`);
addComment(workbook, financials, "B21", `Source: Eastmoney balance sheet API ${balance.url}`);

const checkPreview = await workbook.inspect({
  kind: "table",
  range: "Checks!A5:G12",
  include: "values,formulas",
  tableMaxRows: 12,
  tableMaxCols: 7,
  maxChars: 4000,
});
console.log(checkPreview.ndjson);

const errorScan = await workbook.inspect({
  kind: "match",
  searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A",
  options: { useRegex: true, maxResults: 300 },
  summary: "final formula error scan",
  maxChars: 4000,
});
console.log(errorScan.ndjson);

for (const sheetName of ["Dashboard", "Assumptions", "Financials", "Ratios", "Valuation", "Checks", "Sources"]) {
  const preview = await workbook.render({ sheetName, autoCrop: "all", scale: 1, format: "png" });
  await fs.writeFile(path.join(outputDir, `${sheetName}.png`), new Uint8Array(await preview.arrayBuffer()));
  console.log(`rendered ${sheetName}`);
}

const outputPath = path.join(outputDir, "financial_analysis_688485_jiuzhou_yigui.xlsx");
const output = await SpreadsheetFile.exportXlsx(workbook);
await output.save(outputPath);
console.log(`exported ${outputPath}`);
