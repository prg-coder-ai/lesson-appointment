import { readFileSync } from "node:fs";

const DATA = JSON.parse(readFileSync(
  "H:/2026/lesson-appointment_saas/.sheet-materials/20261215_135640/checklist.json",
  "utf8"
));

// 锚点：重建清单 = 第1行标题、第2行统计、第3行表头、第4~22行数据（19项）
const HEAD = 3;
const FIRST = 4;
const LAST = FIRST + DATA.items.length - 1;

const styles = {
  title: { bold: true, size: 14, fill: "#2F5597", color: "#FFFFFF", align: "center", valign: "center" },
  stats: { bold: true, fill: "#D9E2F3", align: "center", valign: "center", border: "thin" },
  pct: { bold: true, fill: "#D9E2F3", align: "center", valign: "center", border: "thin", format: "0%" },
  th: { bold: true, fill: "#4472C4", color: "#FFFFFF", align: "center", valign: "center", wrap: true, border: "thin" },
  idx: { align: "center", valign: "center", border: "thin" },
  stage: { align: "center", valign: "center", wrap: true, border: "thin", fill: "#FAFAFA" },
  item: { align: "left", valign: "center", wrap: true, border: "thin" },
  status: { align: "center", valign: "center", border: "thin" },
  cmd: { align: "left", valign: "top", wrap: true, border: "thin", font: "Consolas", size: 9 },
  done: { align: "left", valign: "top", wrap: true, border: "thin" },
  qaHead: { bold: true, fill: "#4472C4", color: "#FFFFFF", align: "center", valign: "center", border: "thin" },
  qaSymptom: { align: "left", valign: "center", wrap: true, border: "thin" },
  qaCheck: { align: "left", valign: "center", wrap: true, border: "thin" },
};

const checklistRows = [
  [{ v: "屏幕录制环境异地重建 · 照做勾选清单（2026-12-15）", style: "title" }],
  [
    { v: "总项数", style: "stats" },
    { f: `=COUNTA(C${FIRST}:C${LAST})`, style: "stats" },
    { v: "已完成", style: "stats" },
    { f: `=COUNTIF(D${FIRST}:D${LAST},"已完成")`, style: "stats" },
    { v: "完成率", style: "stats" },
    { f: `=IF(OR(B2="",B2=0),"",D2/B2)`, style: "pct" },
  ],
  [
    { v: "序号", style: "th" }, { v: "阶段", style: "th" }, { v: "勾选项", style: "th" },
    { v: "完成状态", style: "th" }, { v: "命令 / 操作要点", style: "th" }, { v: "怎么算完成", style: "th" },
  ],
  ...DATA.items.map((it) => [
    { v: it.id, style: "idx" },
    { v: it.stage, style: "stage" },
    { v: it.item, style: "item" },
    { v: it.status, style: "status" },
    { v: it.cmd, style: "cmd" },
    { v: it.done, style: "done" },
  ]),
];

const qaRows = [
  [{ v: "出问题快查表", style: "title" }],
  [{ v: "现象", style: "qaHead" }, { v: "先查什么", style: "qaHead" }],
  ...DATA.qa.map((q) => [
    { v: q.symptom, style: "qaSymptom" },
    { v: q.check, style: "qaCheck" },
  ]),
];

export default {
  sheets: [
    {
      name: "重建勾选清单",
      rows: checklistRows,
      styles,
      merges: ["A1:F1"],
      freeze: { rows: HEAD, cols: 0 },
      filter: `A${HEAD}:F${LAST}`,
      columns: { A: 6, B: 18, C: 38, D: 11, E: 52, F: 40 },
      validations: [{ range: `D${FIRST}:D${LAST}`, list: ["未开始", "已完成", "不适用"] }],
      conditionalFormats: [
        { range: `D${FIRST}:D${LAST}`, op: "==", value: "已完成", style: { fill: "#C6EFCE", color: "#006100", bold: true } },
        { range: `D${FIRST}:D${LAST}`, op: "==", value: "未开始", style: { fill: "#FFF2CC", color: "#7F6000" } },
        { range: "F2", op: ">=", value: 1, style: { fill: "#C6EFCE", color: "#006100", bold: true } },
      ],
    },
    {
      name: "出问题快查",
      rows: qaRows,
      styles,
      merges: ["A1:B1"],
      freeze: { rows: 2, cols: 0 },
      columns: { A: 34, B: 88 },
    },
  ],
};
