#!/usr/bin/env node
/**
 * 构建输出目录预处理：让目录变干净；删不掉就整体改名让路。
 * ==================================================================
 * 为什么要这条后路（2026-11-30 实测）：
 *   `resources/app.asar` 这类文件偶尔会被别的进程以「不允许删除」的方式打开，
 *   表现为 node 的 rmSync / rename 单个文件报 EBUSY、rmSync 整个目录报 EPERM。
 *   但把**整个目录改名**是能成功的（改名不触碰已被打开的字节）。
 *   而 electron-builder 的 app-builder.exe 只会 EnsureEmptyDir，撞上就抛一屏 Go 堆栈。
 *
 * 所以：先按常规删干净；删不掉就 <dir> → <dir>.trash-<时间戳>，再建一个空的。
 *   .trash-* 目录由 gitignore 忽略，关闭占用程序后可手工删，或重启后自动可删。
 */
'use strict';

const fs = require('fs');
const path = require('path');

/**
 * 时间戳 YYYYMMDD-HHmm。
 * 优先用 PKG_STAMP：build-classroom-app.bat 在开跑时算一次并导出，
 * 这样同一轮打出的 APK / zip / exe 共享同一个时间戳（否则 apk 15:48、zip 15:50，
 * 看起来像两批货，实际是同一轮）。
 */
function stamp() {
  if (process.env.PKG_STAMP) return process.env.PKG_STAMP;
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  return '' + d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate())
    + '-' + p(d.getHours()) + p(d.getMinutes());
}

/** 尽力删掉同级目录里的历史遗留（.trash-* / -alt-*），删不掉就跳过 */
function pruneSiblings(dir) {
  const parent = path.dirname(dir);
  const base = path.basename(dir);
  if (!fs.existsSync(parent)) return;
  for (const f of fs.readdirSync(parent)) {
    if (f === base) continue;
    if (!f.startsWith(base + '-alt-') && f.indexOf(base + '.trash-') !== 0) continue;
    try { fs.rmSync(path.join(parent, f), { recursive: true, force: true }); } catch (e) { /* 占用中，留着 */ }
  }
}

/**
 * 让输出目录变干净，并返回**本次真正可以用的目录**。
 *
 * 三级降级（2026-11-30 实测本机三种情况都出现过）：
 *   ① 常规：逐个删干净                                    → 用原目录
 *   ② 删不掉但能改名：<dir> → <dir>.trash-<时间戳>，再建空的 → 仍用原目录
 *   ③ 连改名都失败（目录里有文件被进程占着，rename 报 EPERM）→ 改用 <dir>-alt-<时间戳>
 *      旧目录交给人清理：关闭占用程序（多为运行中的 eclassroom.exe）后删掉即可。
 *      换目录前先尽力清掉上一轮的 -alt-*，避免越攒越多。
 *
 * 为什么必须有 ③：占用解除前任何删除/改名都无解，硬失败会让「打包」整条链路不可用；
 * 而产物最终只取 zip / exe，中间目录叫什么名字并不影响交付。
 *
 * @param {string} dir 期望的输出目录
 * @param {{log?:Function}} [opts]
 * @returns {{dir:string, trash:string|null, fallback:boolean}}
 */
function prepareOutDir(dir, opts) {
  const log = (opts && opts.log) || console.log;
  fs.mkdirSync(dir, { recursive: true });
  try {
    for (const e of fs.readdirSync(dir)) {
      fs.rmSync(path.join(dir, e), { recursive: true, force: true });
    }
    return { dir, trash: null, fallback: false };
  } catch (e) {
    const trash = dir + '.trash-' + stamp();
    try {
      pruneSiblings(dir);
      fs.renameSync(dir, trash);
      fs.mkdirSync(dir, { recursive: true });
      log('  · 旧输出目录删不掉（' + (e.code || e.message) + '），已改名让路：' + path.basename(trash));
      log('    占用解除后删掉这些 *.trash-* 即可回收空间（不影响本次构建）');
      return { dir, trash, fallback: false };
    } catch (e2) {
      pruneSiblings(dir);
      const alt = dir + '-alt-' + stamp();
      fs.mkdirSync(alt, { recursive: true });
      log('  · 旧输出目录删不掉也改不了名（' + (e.code || '?') + ' / ' + (e2.code || '?') + '）');
      log('    里面还有文件被进程占着，本次改用：' + path.basename(alt));
      log('    关掉运行中的 eclassroom.exe 后，把 ' + path.basename(dir) + ' 删掉即可回收空间');
      return { dir: alt, trash: null, fallback: true };
    }
  }
}

/** 列出某个目录下遗留的 .trash-*（供构建结束时提示回收空间） */
function listTrash(parent) {
  if (!fs.existsSync(parent)) return [];
  return fs.readdirSync(parent)
    .filter((f) => f.indexOf('.trash-') >= 0)
    .map((f) => path.join(parent, f));
}

module.exports = { prepareOutDir, listTrash, stamp };
