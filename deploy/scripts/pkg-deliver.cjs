#!/usr/bin/env node
/**
 * deploy/deliver 交付目录维护工具
 * ==================================================================
 * 用法：
 *   node deploy/scripts/pkg-deliver.cjs list                 # 列出最新几个包 + 汇总
 *   node deploy/scripts/pkg-deliver.cjs prune [--keep 2]     # 每类只留最新 N 个
 *   node deploy/scripts/pkg-deliver.cjs prune --dry-run      # 只看会删什么
 *   node deploy/scripts/pkg-deliver.cjs clean                # 清 .build 里的 -alt-* / .trash-*
 *   node deploy/scripts/pkg-deliver.cjs clean --dry-run
 *
 * 为什么单独做一个脚本：
 *   1) build-classroom-app.bat 里的 `dir` 会按每个通配符各打一遍标题（三份重复），
 *      汇总行还过滤不掉（findstr 的 /c: 中文在高版本 cmd 下不稳定）。交给 node 输出最省事。
 *   2) 交付目录会随每次打包长胖（2026-11-30 实测已 1.3 GB / 11 个包），需要一个
 *      「按类型保留最新 N 个」的收敛动作，且必须先 dry-run 确认。
 *   3) .build 下被占用而删不掉的 -alt-* / .trash-* 需要能单独清理重试。
 *
 * 安全边界：
 *   - 只动 deploy/deliver/ 与 deploy/.build/ 两个目录，不碰源码、不碰 deploy/docker。
 *   - 只匹配白名单后缀与命名模式（*.zip / *.exe / *.apk；*-alt-* / *.trash-*）。
 *   - prune 默认保留 2 套，且要求 --keep >= 1。
 */
'use strict';

const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const DELIVER = path.join(ROOT, 'deploy', 'deliver');
const BUILD = path.join(ROOT, 'deploy', '.build');
const EXTS = ['.zip', '.exe', '.apk'];

function mb(n) { return (n / 1048576).toFixed(1) + ' MB'; }
function ts(ms) {
  const d = new Date(ms);
  const p = (x) => String(x).padStart(2, '0');
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate())
    + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}

/** 包的类型分组：apk / zip / exe（同名同戳视作一套） */
function groupOf(name) {
  const ext = path.extname(name).toLowerCase();
  return ext.replace('.', '');
}

/**
 * 从文件名里取批次号 YYYYMMDD-HHmm。
 * ⚠ 排序必须用它，不能用 mtime：Node 的 copyFileSync 在 Windows 上会**保留源文件时间**，
 * 同一份 app-debug.apk 复制出来的多个包 mtime 完全一样（2026-11-30 实测三个 apk 都是
 * 15:41:55），按 mtime 排序会把最新批次排到最后，prune 反过来删掉新的。
 */
function batchOf(name) {
  const m = name.match(/(\d{8}-\d{4})/);
  return m ? m[1] : '';
}

function listPackages(dir) {
  if (!fs.existsSync(dir)) return [];
  return fs.readdirSync(dir)
    .filter((f) => EXTS.includes(path.extname(f).toLowerCase()))
    .map((f) => {
      const p = path.join(dir, f);
      const st = fs.statSync(p);
      return {
        name: f, size: st.size, mtime: st.mtimeMs,
        group: groupOf(f), batch: batchOf(f)
      };
    })
    // 批次号倒序（字符串比较即时间序），无批次号的（手工放进去的）排最后
    .sort((a, b) => (b.batch || '0000').localeCompare(a.batch || '0000') || b.mtime - a.mtime);
}

/* ---------------- list ---------------- */
function cmdList() {
  const all = listPackages(DELIVER);
  if (!all.length) {
    console.log('deploy/deliver: no .zip / .exe / .apk found');
    return 0;
  }
  console.log('deploy/deliver - latest 8');
  console.log('  ' + 'BATCH'.padEnd(15) + 'SIZE'.padStart(9) + '  MTIME'.padEnd(10) + 'NAME');
  all.slice(0, 8).forEach((p) => {
    console.log('  ' + (p.batch || '-').padEnd(15) + mb(p.size).padStart(9)
      + '  ' + ts(p.mtime).slice(11).padEnd(9) + '  ' + p.name);
  });
  const total = all.reduce((s, p) => s + p.size, 0);
  const byGroup = {};
  all.forEach((p) => { byGroup[p.group] = (byGroup[p.group] || 0) + 1; });
  const summary = Object.keys(byGroup).map((k) => k + ' ' + byGroup[k]).join(' / ');
  console.log('');
  console.log('  total ' + all.length + ' packages / ' + mb(total) + '  (' + summary + ')');
  if (all.length > 3) {
    console.log('  to shrink: node deploy/scripts/pkg-deliver.cjs prune --keep 2');
  }
  return 0;
}

/* ---------------- prune ---------------- */
function cmdPrune(argv) {
  const dry = argv.includes('--dry-run');
  const kIdx = argv.indexOf('--keep');
  const keep = kIdx >= 0 ? parseInt(argv[kIdx + 1], 10) : 2;
  if (!Number.isFinite(keep) || keep < 1) {
    console.error('--keep needs an integer >= 1');
    return 1;
  }
  const all = listPackages(DELIVER);
  const groups = {};
  all.forEach((p) => { (groups[p.group] = groups[p.group] || []).push(p); });

  let removed = 0;
  let bytes = 0;
  for (const g of Object.keys(groups)) {
    const list = groups[g]; // 已按 mtime 倒序
    if (list.length <= keep) {
      console.log('  ' + g + ': ' + list.length + ' file(s), nothing to prune');
      continue;
    }
    console.log('  ' + g + ': keep newest ' + keep + ', remove ' + (list.length - keep));
    for (const p of list.slice(keep)) {
      if (dry) {
        console.log('    [dry] - ' + p.name + '  ' + mb(p.size));
        removed++; bytes += p.size;
        continue;
      }
      try {
        fs.rmSync(path.join(DELIVER, p.name));
        console.log('    - ' + p.name + '  ' + mb(p.size));
        removed++; bytes += p.size;
      } catch (e) {
        console.log('    ! cannot delete ' + p.name + ' (' + (e.code || e.message) + ')');
      }
    }
  }
  console.log('');
  console.log((dry ? '[dry-run] would remove ' : 'removed ') + removed + ' file(s) / ' + mb(bytes));
  return 0;
}

/* ---------------- clean ---------------- */
function cmdClean(argv) {
  const dry = argv.includes('--dry-run');
  if (!fs.existsSync(BUILD)) {
    console.log('deploy/.build does not exist, nothing to clean');
    return 0;
  }
  const targets = fs.readdirSync(BUILD)
    .filter((f) => f.indexOf('-alt-') >= 0 || f.indexOf('.trash-') >= 0)
    .map((f) => path.join(BUILD, f));

  if (!targets.length) {
    console.log('deploy/.build: no -alt-* / .trash-* leftovers');
    return 0;
  }
  let ok = 0;
  let left = 0;
  for (const t of targets) {
    const name = path.basename(t);
    if (dry) {
      console.log('  [dry] - ' + name);
      continue;
    }
    try {
      fs.rmSync(t, { recursive: true, force: true });
      console.log('  removed ' + name);
      ok++;
    } catch (e) {
      // 目录里仍被占用的文件会留残，属正常
      const rest = fs.existsSync(t) ? fs.readdirSync(t).length : 0;
      console.log('  partial ' + name + ' (' + (e.code || e.message) + ', ' + rest + ' item(s) left)');
      left++;
    }
  }
  if (dry) console.log('\n[dry-run] ' + targets.length + ' target(s)');
  else {
    console.log('\ndone: removed ' + ok + ', ' + left + ' still locked (close eclassroom.exe or reboot, then rerun)');
  }
  return 0;
}

/* ---------------- stamp ---------------- */
// 给 build-classroom-app.bat 用：cmd 里拼 YYYYMMDD-HHmm 要处理引号转义，很容易写错
// （2026-11-30 踩过：padStart 的填充字符与引号混在一起，产出 "2026…" 带双引号）。
// 交给 node 输出一行，bat 用 for /f 直接取，零转义。
function cmdStamp() {
  const d = new Date();
  const p = (x) => String(x).padStart(2, '0');
  process.stdout.write(d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate())
    + '-' + p(d.getHours()) + p(d.getMinutes()));
  return 0;
}

/* ---------------- 路由 ---------------- */
const [, , sub, ...rest] = process.argv;
switch (sub) {
  case 'stamp': process.exit(cmdStamp()); break;
  case 'list': process.exit(cmdList()); break;
  case 'prune': process.exit(cmdPrune(rest)); break;
  case 'clean': process.exit(cmdClean(rest)); break;
  default:
    console.log('usage: pkg-deliver.cjs <stamp | list | prune [--keep N] [--dry-run] | clean [--dry-run]>');
    process.exit(1);
}
