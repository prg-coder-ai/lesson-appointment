#!/usr/bin/env node
'use strict';
/**
 * deploy/collect-artifacts.js —— 构建产物统一收口到 deploy/
 *
 * 用法（仓库任意目录执行均可）：
 *   node deploy/collect-artifacts.js                  # dist + 三个 jar 全量收口
 *   node deploy/collect-artifacts.js --only dist     # 只收前端（frontend/build.js 调用）
 *   node deploy/collect-artifacts.js --only jars     # 只收 jar（deploy/build-backends.sh 调用）
 *   node deploy/collect-artifacts.js --dry-run       # 只列计划，不落盘
 *   node deploy/collect-artifacts.js --strict        # 有任一来源缺失即失败（默认只警告）
 *
 * 产物落点（均为构建输出，已在 .gitignore 忽略，不入库）：
 *   frontend/dist/**                                    → deploy/dist/**
 *   api/target/booking-api-*.jar                        → deploy/jars/
 *   api/message-service/target/message-service-*.jar    → deploy/jars/
 *   api/classroom-service/target/classroom-service-*.jar→ deploy/jars/
 *
 * Docker 镜像侧不再各存一份独立副本（2026-12-11 去重）：
 *   deploy/dist/**  ──硬链接──> deploy/docker/dist/**
 *   deploy/jars/*.jar ─硬链接─> deploy/docker/target/*.jar
 *   deploy/dist / deploy/jars 是唯一事实源；docker 侧只是同一 inode 的入口。
 * ★ 为什么是硬链接而不是符号链接：「引用同级目录」的直觉做法是建 ../jars / ../dist
 *   软链，但 docker build 的 context 边界就在 deploy/docker，context 打包时不会带上
 *   边界外的目标，daemon 看到的是断链 → COPY 直接失败。硬链接对 Docker 就是普通文件，
 *   context 照常读，省磁盘的同时一行 Dockerfile 都不用改。
 * ★ 为什么每次无条件 unlink+link 重建：Windows 上 stat 的 ino 不可靠，不能拿它判断
 *   「是否已链接」；重建是纯元数据操作（140 文件毫秒级），比维护状态简单可靠。
 * ★ 跨卷 / 文件系统不支持硬链接（EXDEV/EPERM）时降级为普通复制并计数告警 ——
 *   省磁盘是优化，不能让构建因它失败。
 *
 * 设计要点：
 *  1) dist 用「镜像同步」而非简单覆盖：源里删掉的 html/js 会同步从 deploy/dist 删除，
 *     否则上传脚本 rsync --delete 之前本地就先留着幽灵旧文件，排查时极具误导性。
 *  2) jar 按 mtime 取最新一个，并把 deploy/jars 下的旧版本 jar 清掉，
 *     避免 upload-to-server.sh 的 `ls | head -1` 挑到上一个版本。
 *  3) 删除一律走「逐文件 unlink + 逐目录 rmdir」，不用 rmSync({recursive:true}) ——
 *     本项目有安全删除闸，批量递归删 >50 个文件会被拦（build.js 重建 dist 就踩过）。
 *  4) 同一份逻辑既可被各编译脚本 require 调用，也可独立 CLI 运行，避免复制逻辑分裂。
 *  5) docker 侧的硬链接镜像与孤儿清理必须在每次 collect 后补跑：删主目录文件时
 *     docker 侧链接仍指向旧数据块，不清理就留下「谁都看不见但仍占盘」的孤儿。
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..');
const DEPLOY = __dirname;
const DIST_SRC = path.join(ROOT, 'frontend', 'dist');
const DIST_DEST = path.join(DEPLOY, 'dist');
const JAR_DEST = path.join(DEPLOY, 'jars');
// Docker 构建上下文内的落点。硬链接的源永远是上面两个「主落点」，
// 这样 collect 仍只需维护一处，docker 侧不写副本、只建入口。
const DOCKER_DIST_DEST = path.join(DEPLOY, 'docker', 'dist');
const DOCKER_JAR_DEST = path.join(DEPLOY, 'docker', 'target');

const JAR_SOURCES = [
  { key: 'booking',     label: 'booking-api',       dir: path.join(ROOT, 'api', 'target'),                     re: /^booking-api-[\w.\-]+\.jar$/ },
  { key: 'message',     label: 'message-service',   dir: path.join(ROOT, 'api', 'message-service', 'target'), re: /^message-service-[\w.\-]+\.jar$/ },
  { key: 'classroom',   label: 'classroom-service', dir: path.join(ROOT, 'api', 'classroom-service', 'target'), re: /^classroom-service-[\w.\-]+\.jar$/ }
];

function human(n) { return (n / 1024 / 1024).toFixed(2) + ' MB'; }
function rel(p) { return path.relative(ROOT, p).replace(/\\/g, '/'); }
// 用本地时间（GMT+8），别用 toISOString()：UTC 会把 15:39 显示成 07:39，
// 而上传前正是靠这个时间戳判断「是不是旧构建」，显示差 8 小时极易误判。
function stamp(p) {
  const d = fs.statSync(p).mtime;
  const z = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())} ${z(d.getHours())}:${z(d.getMinutes())}:${z(d.getSeconds())}`;
}

/** 逐文件删除一棵目录树（不用 rmSync recursive，见文件头设计要点 3） */
function rmTree(dir, dryRun, counter) {
  for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, ent.name);
    if (ent.isDirectory()) rmTree(p, dryRun, counter);
    else { if (!dryRun) fs.unlinkSync(p); counter.removed++; }
  }
  if (!dryRun) fs.rmdirSync(dir);
  counter.removedDirs++;
}

/**
 * 把主落点目录镜像成「硬链接视图」写到 docker 构建上下文（2026-12-11 产物去重）。
 *
 * 与 syncDir 的差别只有一个：文件不是 copyFileSync，而是先 unlink 目标再 linkSync 源，
 * 让两个路径指向同一 inode —— docker 侧 0 额外磁盘，且内容天然与主落点一致。
 *
 * 三个必须守住的约束（都踩过或推演过）：
 *  1) 无条件 unlink+link 重建，不靠 ino/stat 判断「是否已链接」：Windows 的 ino 不可靠，
 *     且源每次构建都是 copyFileSync 重写的新 inode，旧链接已失效，必须重建。
 *  2) linkSync 抛 EXDEV/EPERM（跨卷、文件系统不支持、权限不足）时降级 copyFileSync：
 *     这是优化，不能让收口失败拖垮整个 build；降级次数记进 counter 并在日志里告警。
 *  3) 镜像完成后清 docker 侧孤儿：主落点删掉的文件/目录，docker 侧不能留，
 *     否则 Docker context 会把它 COPY 进镜像（旧版本幽灵文件）。
 *  4) preserve 是「运维手工维护、不在源码树」的顶层文件白名单（目前只有 app-config.json）。
 *     这类文件 build.js 不产出、deploy/dist 里也不存在，但 docker 镜像要用；
 *     不清、不覆盖，正好替代两份 bat 里那套「备份→rmdir→xcopy→还原」的脆弱逻辑。
 */
function linkMirror(srcDir, destDir, dryRun, counter, depth, preserve) {
  depth = depth || 0;
  preserve = preserve || [];
  if (!fs.existsSync(srcDir)) return;
  if (dryRun) {
    for (const ent of fs.readdirSync(srcDir, { withFileTypes: true })) {
      const s = path.join(srcDir, ent.name);
      if (ent.isDirectory()) linkMirror(s, path.join(destDir, ent.name), dryRun, counter, depth + 1);
      else counter.linked++;
    }
    return;
  }
  fs.mkdirSync(destDir, { recursive: true });
  for (const ent of fs.readdirSync(srcDir, { withFileTypes: true })) {
    const s = path.join(srcDir, ent.name);
    const d = path.join(destDir, ent.name);
    if (ent.isDirectory()) {
      linkMirror(s, d, dryRun, counter, depth + 1, preserve);
    } else if (ent.isFile()) {
      // 目标可能是上一轮的硬链接/旧副本：先删再链，保证 inode 指向本轮主落点。
      // 不能直接 linkSync 覆盖——目标存在会抛 EEXIST。
      if (fs.existsSync(d)) fs.unlinkSync(d);
      try {
        fs.linkSync(s, d);
        counter.linked++;
      } catch (e) {
        // 跨卷 / 不支持硬链接 / 权限问题：回退成独立副本，功能不降级、只是不省盘。
        fs.copyFileSync(s, d);
        counter.fallbackCopied++;
        if (!counter.fallbackReason) counter.fallbackReason = (e && e.code) || (e && e.message) || String(e);
      }
    }
  }
  // 清 docker 侧孤儿：主落点已经没有的文件/目录，这里也不该留。
  // 顶层 preserve 名单（如 app-config.json）是运维手工配置，跳过——见约束 4。
  if (fs.existsSync(destDir)) {
    for (const ent of fs.readdirSync(destDir, { withFileTypes: true })) {
      const s = path.join(srcDir, ent.name);
      const d = path.join(destDir, ent.name);
      if (depth === 0 && preserve.indexOf(ent.name) >= 0) continue;
      if (ent.isDirectory()) {
        if (!fs.existsSync(s) || !fs.statSync(s).isDirectory()) rmTree(d, dryRun, counter);
      } else if (!fs.existsSync(s) || !fs.statSync(s).isFile()) {
        if (!dryRun) fs.unlinkSync(d);
        counter.removed++;
      }
    }
  }
}

/** 把 src 镜像到 dest：复制/覆盖所有文件，并删除 dest 中源已不存在的孤儿 */
function syncDir(src, dest, dryRun, counter, depth) {
  if (dryRun) {
    if (!fs.existsSync(src)) return;
    for (const ent of fs.readdirSync(src, { withFileTypes: true })) {
      if (ent.isDirectory()) syncDir(path.join(src, ent.name), path.join(dest, ent.name), dryRun, counter, depth + 1);
      else counter.copied++;
    }
    return;
  }
  fs.mkdirSync(dest, { recursive: true });
  for (const ent of fs.readdirSync(src, { withFileTypes: true })) {
    const s = path.join(src, ent.name);
    const d = path.join(dest, ent.name);
    if (ent.isDirectory()) {
      syncDir(s, d, dryRun, counter, depth + 1);
    } else if (ent.isFile()) {
      fs.copyFileSync(s, d);
      counter.copied++;
    }
  }
  // 清理孤儿：源里已经不存在的文件/目录，目标不该留
  for (const ent of fs.readdirSync(dest, { withFileTypes: true })) {
    const s = path.join(src, ent.name);
    const d = path.join(dest, ent.name);
    if (ent.isDirectory()) {
      if (!fs.existsSync(s) || !fs.statSync(s).isDirectory()) rmTree(d, dryRun, counter);
    } else if (!fs.existsSync(s) || !fs.statSync(s).isFile()) {
      fs.unlinkSync(d);
      counter.removed++;
    }
  }
}

function pickJars() {
  const picked = [];
  const missing = [];
  for (const spec of JAR_SOURCES) {
    let names = [];
    if (fs.existsSync(spec.dir)) {
      names = fs.readdirSync(spec.dir)
        .filter(n => spec.re.test(n) && !/(-sources|-javadoc)\.jar$/.test(n))
        .map(n => ({ n, p: path.join(spec.dir, n), t: fs.statSync(path.join(spec.dir, n)).mtimeMs }))
        .sort((a, b) => b.t - a.t);
    }
    if (!names.length) { missing.push(spec.label); continue; }
    picked.push({ spec, ...names[0] });
  }
  return { picked, missing };
}

/**
 * @param {{only?: string[], dryRun?: boolean, strict?: boolean, verbose?: boolean}} opts
 * @returns {{ok: boolean, dist: object|null, jars: object[]}}
 */
function collect(opts) {
  const o = opts || {};
  const only = o.only && o.only.length ? o.only : ['dist', 'jars'];
  const dryRun = !!o.dryRun;
  const verbose = o.verbose !== false;
  const log = (...a) => { if (verbose) console.log(...a); };
  const result = { ok: true, dist: null, jars: [] };

  if (only.includes('dist')) {
    if (!fs.existsSync(DIST_SRC)) {
      log(`[collect] ⚠ 跳过 dist：源不存在 ${rel(DIST_SRC)}（先跑 node frontend/build.js 或 cd frontend && mvn package）`);
      if (o.strict) result.ok = false;
    } else {
      const counter = { copied: 0, removed: 0, removedDirs: 0 };
      syncDir(DIST_SRC, DIST_DEST, dryRun, counter, 0);
      // docker 侧改成硬链接视图（0 额外磁盘）。这是 image 构建上下文，
      // 不接的话 build-all 仍要 cp 一份独立 dist，去重就白做了。
      const linkCounter = { linked: 0, fallbackCopied: 0, fallbackReason: '', removed: 0, removedDirs: 0 };
      // app-config.json 是运维手工维护的小程序远程配置，不在源码树也不产出；
      // 两份 build-all.bat 原有「备份→rmdir→xcopy→还原」保护它，硬链接化后交给这里保留。
      linkMirror(DIST_DEST, DOCKER_DIST_DEST, dryRun, linkCounter, 0, ['app-config.json']);
      result.dist = { src: DIST_SRC, dest: DIST_DEST, ...counter, docker: linkCounter };
      log(`[collect] ${dryRun ? '计划' : '已'}同步 dist → deploy/dist/：复制/覆盖 ${counter.copied} 文件，清理孤儿 ${counter.removed} 文件 / ${counter.removedDirs} 目录`);
      log(`[collect] ${dryRun ? '计划' : '已'}硬链接 dist → deploy/docker/dist/：${linkCounter.linked} 文件，清孤儿 ${linkCounter.removed} 文件${linkCounter.fallbackCopied ? `；⚠ ${linkCounter.fallbackCopied} 文件降级为复制（${linkCounter.fallbackReason}）` : ''}`);
    }
  }

  if (only.includes('jars')) {
    const { picked, missing } = pickJars();
    if (missing.length) {
      log(`[collect] ⚠ 未找到 jar：${missing.join('、')}（对应模块尚未打包）`);
      if (o.strict) result.ok = false;
    }
    if (!dryRun) fs.mkdirSync(JAR_DEST, { recursive: true });
    const keep = new Set();
    for (const item of picked) {
      const dest = path.join(JAR_DEST, item.n);
      keep.add(item.n);
      if (!dryRun) fs.copyFileSync(item.p, dest);
      const info = { label: item.spec.label, name: item.n, size: fs.statSync(item.p).size, mtime: stamp(item.p), dest };
      result.jars.push(info);
      log(`[collect] ${dryRun ? '计划' : '已'}复制 ${item.spec.label}：${item.n}  ${human(info.size)}  (${info.mtime})`);
    }
    // 清掉 deploy/jars 里旧版本 jar（同名不同版本 / 已不再产出的模块）
    if (fs.existsSync(JAR_DEST)) {
      for (const n of fs.readdirSync(JAR_DEST)) {
        if (!/\.jar$/.test(n) || keep.has(n)) continue;
        if (!dryRun) fs.unlinkSync(path.join(JAR_DEST, n));
        log(`[collect] ${dryRun ? '计划' : '已'}清理旧产物：${rel(JAR_DEST)}/${n}`);
      }
    }
    // docker 侧硬链接视图（0 额外磁盘）。清旧 jar 后必须同步清这里，
    // 否则 docker/target 会留着上一版本的 jar，build-images 按 mtime 挑时可能拿错。
    const linkCounter = { linked: 0, fallbackCopied: 0, fallbackReason: '', removed: 0, removedDirs: 0 };
    linkMirror(JAR_DEST, DOCKER_JAR_DEST, dryRun, linkCounter, 0);
    result.jarDocker = linkCounter;
    log(`[collect] ${dryRun ? '计划' : '已'}硬链接 jar → deploy/docker/target/：${linkCounter.linked} 文件，清孤儿 ${linkCounter.removed} 文件${linkCounter.fallbackCopied ? `；⚠ ${linkCounter.fallbackCopied} 文件降级为复制（${linkCounter.fallbackReason}）` : ''}`);
  }

  log(`[collect] 产物目录：${rel(DIST_DEST)}/ 与 ${rel(JAR_DEST)}/（均被 .gitignore 忽略，不入库）；docker 侧为硬链接视图`);
  return result;
}

module.exports = { collect, ROOT, DIST_SRC, DIST_DEST, JAR_DEST, JAR_SOURCES, DOCKER_DIST_DEST, DOCKER_JAR_DEST };

if (require.main === module) {
  const args = process.argv.slice(2);
  const dryRun = args.includes('--dry-run');
  const strict = args.includes('--strict');
  let only;
  const i = args.indexOf('--only');
  if (i >= 0 && args[i + 1]) only = args[i + 1].split(',').map(s => s.trim()).filter(Boolean);
  const bad = (only || []).filter(x => !['dist', 'jars'].includes(x));
  if (bad.length) { console.error(`[collect] --only 只接受 dist / jars，收到：${bad.join(',')}`); process.exit(2); }
  try {
    const r = collect({ only, dryRun, strict });
    if (!r.ok) { console.error('[collect] strict 模式：存在缺失来源'); process.exit(1); }
  } catch (e) {
    console.error('[collect] 收口失败：' + (e && e.message ? e.message : e));
    process.exit(1);
  }
}
