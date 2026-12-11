#!/usr/bin/env node
/**
 * 知识库索引构建 CLI。
 *
 *   npm run ingest            扫描 knowledge/ 重建索引
 *   npm run doctor            只做环境自检，不写索引
 *
 * 支持格式：.md / .markdown / .txt / .text
 * 输出：data/index.json（{ meta, chunks[], vectors[][] }）
 */
import { readdirSync, statSync, readFileSync, existsSync } from 'node:fs';
import { join, extname, relative } from 'node:path';
import { createHash } from 'node:crypto';
import { CONFIG, describeConfig, ROOT } from './config.js';
import { chunkText, annotateChunks, saveIndex } from './rag.js';
import { embed, healthCheck } from './ollama.js';
import { buildLookups, saveLookups } from './lookups.js';

const EXTS = new Set(['.md', '.markdown', '.txt', '.text']);
const CHECK_ONLY = process.argv.includes('--check-only');

/* ------------------------------- 文件扫描 ------------------------------- */

function walk(dir, acc = []) {
  if (!existsSync(dir)) return acc;
  for (const name of readdirSync(dir)) {
    if (name.startsWith('.')) continue;
    const full = join(dir, name);
    const st = statSync(full);
    if (st.isDirectory()) walk(full, acc);
    else if (EXTS.has(extname(name).toLowerCase())) acc.push(full);
  }
  return acc;
}

/** 取首个一级标题作为文档名，否则用文件名 */
function docTitle(raw, fallback) {
  const m = raw.match(/^\s*#\s+(.+)$/m);
  return m ? m[1].trim() : fallback;
}

/**
 * 读上一版索引，建立「块正文 → 向量」映射，供增量嵌入复用。
 *
 * ## 为什么必须做（2026-12-10 复盘）
 *
 * 旧实现每次都把全部知识块重算一遍。实测这台机器上 Ollama/bge-m3 的吞吐约
 * **78 ms/块**（batch=16/64/128 实测都是这个量级，批大小几乎不改变总耗时），
 * 5897 块 ≈ **460 s**，稳稳超过 my_app 侧 420s 的子进程超时 —— 只要知识正文
 * 真的变了（例如规则导出改了规则 201 的状态），同步就必然超时；超时又不会
 * 写回同步状态，下一轮继续全量重算，形成「越失败越重建」的死循环。
 *
 * 而复用的判据是**块正文完全相同**：一次规则导出通常只改一份文档里的几行，
 * 真正变化的知识块往往只有 1~3 块，其余 5896 块与上一版一字不差，没有任何
 * 理由让它们重新过一遍模型。实测改动一份规则文档后，新算块数从 5897 降到个位数。
 *
 * ## 安全边界
 *
 * · 嵌入模型变了（索引 meta 里的模型名不同）就**整份不复用**：两套维度的向量
 *   混进同一个索引，检索会静默错乱，比多等几分钟严重得多；
 * · 旧索引 chunks/vectors 数量对不上（写到一半被打断）同样不复用，走全量；
 * · 旧索引不存在 / 读不了 → 全量。任何异常都只是「变慢」，不会产出坏索引。
 *
 * @returns {{map: Map<string, number[]>, from: string|null, model: string|null}}
 */
function loadReusableVectors() {
  const empty = { map: new Map(), from: null, model: null };
  if (!existsSync(CONFIG.indexPathAbs)) return empty;
  let prev;
  try {
    prev = JSON.parse(readFileSync(CONFIG.indexPathAbs, 'utf8'));
  } catch (err) {
    console.log(`  ! 读取旧索引失败（${err.message}）→ 本次全量重算`);
    return empty;
  }
  const prevModel = prev?.meta?.embedModel || null;
  if (prevModel && prevModel !== CONFIG.embedModel) {
    console.log(`  ! 旧索引用 ${prevModel} 建的，与当前 ${CONFIG.embedModel} 不同 → 本次全量重算`);
    return empty;
  }
  const pChunks = Array.isArray(prev?.chunks) ? prev.chunks : [];
  const pVectors = Array.isArray(prev?.vectors) ? prev.vectors : [];
  if (!pChunks.length || pChunks.length !== pVectors.length) {
    console.log('  ! 旧索引 chunks/vectors 不匹配 → 本次全量重算');
    return empty;
  }
  const dim = pVectors[0]?.length || 0;
  if (!dim) {
    console.log('  ! 旧索引没有可用的向量维度 → 本次全量重算');
    return empty;
  }
  const map = new Map();
  for (let i = 0; i < pChunks.length; i++) {
    const text = pChunks[i]?.text;
    const vec = pVectors[i];
    if (typeof text === 'string' && Array.isArray(vec) && vec.length === dim) map.set(text, vec);
  }
  return { map, from: prev?.meta?.builtAt || null, model: prevModel };
}

/**
 * 分块去重：同一段文本只保留一份。
 *
 * 为什么必须做：实测索引 816 块里有 **73 块是纯重复**（占 9%），
 * 其中 `07_iMind-eFlow-Function-Operation-Guide.md` 里同一段
 * "Prerequisite - The system is deployed successfully..." 样板文字
 * 被切成 **34 份**、另一段 23 份。
 *
 * 危害不是"浪费磁盘"，而是**直接吃掉检索名额**：
 * 实测查 "Prerequisite for eFlow deployment" 时 topK=6 全部命中
 * 同一段重复文本 —— 6 个名额只带回 1 条信息，模型看到的"资料"
 * 严重退化，答非所问的比例随之上升。
 *
 * 归一化：**删除所有空白**再比对，而不是「把连续空白压成一个空格」。
 * 原因：分块器会在断点处重新拼接，同一段原文可能落成
 * `系统\n部署成功` 与 `系统部署成功` 两种形态；压成单空格时两者仍不相等
 * （`系统 部署成功` ≠ `系统部署成功`），重复块会漏网。
 * 中文语料里空白本就不承载语义，整体删除是安全且更彻底的做法。
 *
 * 不做模糊匹配 —— 宁可漏合并，不可误合并
 * （把两段不同的规则当成一段，比留几份重复严重得多）。
 *
 * @returns {{chunks: Array, removed: number, groups: number}}
 */
export function dedupeChunks(chunks) {
  const seen = new Map(); // 归一化文本 → 首次出现的下标
  const out = [];
  let removed = 0;

  for (const c of chunks) {
    const key = c.text.replace(/\s+/g, '').trim();
    if (seen.has(key)) {
      removed++;
      // 记录被合并的出处，便于事后核对（同一文档内的重复是主要来源）
      const first = out[seen.get(key)];
      if (first && first.source !== c.source) first.alsoIn = [...(first.alsoIn || []), c.source];
      continue;
    }
    seen.set(key, out.length);
    out.push(c);
  }
  return { chunks: out, removed, groups: seen.size };
}

/* --------------------------------- 主流程 -------------------------------- */

/** 统计 lookup 各节条数（打印用）。 */
function describeLookups(lookups) {
  return {
    alarmCodes: lookups?.alarmCodes?.size ?? 0,
    compress: lookups?.compress?.length ?? 0,
    levelRules: lookups?.levelRules?.length ?? 0,
  };
}

async function main() {
  console.log('=== WhatsApp 知识库助手 · 索引构建 ===\n');
  for (const [k, v] of Object.entries(describeConfig())) {
    console.log(`  ${k.padEnd(10, '　')}: ${v}`);
  }
  console.log();

  // 1. 环境自检
  console.log('[1/4] 检查 Ollama…');
  let health;
  try {
    health = await healthCheck();
  } catch (err) {
    console.error(`  ✗ ${err.message}`);
    process.exit(1);
  }
  console.log(`  ✓ 已安装模型：${health.models.join(', ')}`);
  if (!health.embedModelPresent) {
    console.error(`  ✗ 缺少嵌入模型 ${CONFIG.embedModel}，请先：ollama pull ${CONFIG.embedModel}`);
    process.exit(1);
  }
  // 建索引只用嵌入模型；对话模型是本地还是云端与此无关，不在这里检查
  console.log('  ✓ 嵌入模型就位');

  if (CHECK_ONLY) {
    console.log('\n自检通过（未写入索引）。');
    return;
  }

  // 2. 扫描 + 分块
  console.log('\n[2/4] 扫描知识库…');
  const files = walk(CONFIG.knowledgeDirAbs);
  if (!files.length) {
    console.error(`  ✗ ${CONFIG.knowledgeDirAbs} 下没有找到 ${[...EXTS].join('/')} 文件。`);
    console.error('    把你的资料（产品文档、FAQ、内部规范…）放进去再运行。');
    process.exit(1);
  }

  const chunks = [];
  const unreadable = [];
  for (const file of files) {
    const rel = relative(ROOT, file).replace(/\\/g, '/');
    let raw;
    try {
      raw = readFileSync(file, 'utf8');
    } catch (e) {
      // 单个文件读不了（SMB 权限 / 被独占打开）不该让整库重建失败：
      // 记下来、跳过、最后统一告警，让其余文件正常入库。
      unreadable.push(rel);
      console.log(`  ! ${rel}  →  读取失败（${e.code || e.message}），已跳过`);
      continue;
    }
    const title = docTitle(raw, rel.split('/').pop());
    const parts = chunkText(raw);
    // B1 parent-child：为每块旁挂「标题路径 + 规则 ID + 告警码」，供检索后合并上下文。
    const metas = annotateChunks(raw, parts);
    parts.forEach((text, i) => {
      const m = metas[i] || {};
      chunks.push({
        text,
        source: rel,
        title,
        seq: i,
        parent: m.parent || '',
        headingPath: m.headingPath || [],
        ruleId: m.ruleId || '',
        alarmCodes: m.alarmCodes || [],
      });
    });
    console.log(`  · ${rel}  →  ${parts.length} 块（${raw.length} 字符）`);
  }
  console.log(`  合计 ${files.length - unreadable.length} 个文件 / ${chunks.length} 个知识块`);
  if (unreadable.length) {
    console.log(`  ⚠ ${unreadable.length} 个文件因权限问题被跳过，索引里不含它们的内容：`);
    unreadable.forEach((r) => console.log(`     - ${r}`));
    console.log('     修好权限后重新运行 npm run ingest 即可补回。');
  }

  if (!chunks.length) {
    console.error('  ✗ 分块结果为空，请检查文件内容。');
    process.exit(1);
  }

  // 2.5 去重：同一段文本只留一份（详见 dedupeChunks 的注释）
  const { chunks: unique, removed } = dedupeChunks(chunks);
  if (removed > 0) {
    console.log(`  去重：移除 ${removed} 个重复块 → ${unique.length} 块（省下 ${(removed / chunks.length * 100).toFixed(1)}% 检索名额）`);
  } else {
    console.log('  去重：无重复块');
  }
  chunks.length = 0;
  chunks.push(...unique);

  // 3. 嵌入（增量：正文一字不差的块直接复用旧索引里的向量，只算真正变了的块）
  console.log(`\n[3/4] 生成向量（${CONFIG.embedModel}）…`);
  const t0 = Date.now();
  const reuse = loadReusableVectors();
  const vectors = new Array(chunks.length);
  const pending = [];
  for (let i = 0; i < chunks.length; i++) {
    const hit = reuse.map.get(chunks[i].text);
    if (hit) vectors[i] = hit;
    else pending.push(i);
  }
  const reused = chunks.length - pending.length;
  if (reused > 0) {
    console.log(`  复用旧向量 ${reused} 条（上一版索引 ${reuse.from || '未知时间'}），需新算 ${pending.length} 条`);
  }
  if (pending.length) {
    let fresh;
    try {
      fresh = await embed(pending.map((i) => chunks[i].text));
    } catch (err) {
      console.error(`  ✗ 嵌入失败：${err.message}`);
      process.exit(1);
    }
    if (fresh.length !== pending.length) {
      console.error(`  ✗ 新算向量数量不匹配：${fresh.length} != ${pending.length}`);
      process.exit(1);
    }
    pending.forEach((idx, k) => {
      vectors[idx] = fresh[k];
    });
  }
  const elapsed = ((Date.now() - t0) / 1000).toFixed(1);
  if (vectors.length !== chunks.length || vectors.some((v) => !v)) {
    console.error(`  ✗ 向量不完整：${vectors.filter(Boolean).length} / ${chunks.length}`);
    process.exit(1);
  }
  console.log(`  ✓ ${vectors.length} 条向量（复用 ${reused} / 新算 ${pending.length}），维度 ${vectors[0].length}，耗时 ${elapsed}s`);
  console.log(`    平均 ${(Number(elapsed) / vectors.length * 1000).toFixed(0)} ms/块（按全部块摊算；新算块实际约 ${pending.length ? (Number(elapsed) / pending.length * 1000).toFixed(0) : 0} ms/块）`);

  // 4. 落盘
  console.log('\n[4/4] 写入索引…');
  // 索引新鲜度指纹：每个知识文件的相对路径 + size + mtime。
  // src/indexFreshness.js 用它判断「磁盘知识是否比内存索引新」——
  // 没有这份指纹时，只能对比文件集合，发现不了「同名文件被改过」。
  const knowledgeFiles = files.map((f) => {
    const st = statSync(f);
    return {
      rel: relative(ROOT, f).replace(/\\/g, '/'),
      size: st.size,
      mtimeMs: st.mtimeMs,
    };
  });
  // size+mtime 拼串的 sha256：一个能直接比较的「知识库版本号」。
  // 不用正文哈希 —— size+mtime 足够发现「加了 08_ / 改了规则导出」，且廉价。
  const knowledgeHash = createHash('sha256')
    .update(
      knowledgeFiles
        .slice()
        .sort((a, b) => a.rel.localeCompare(b.rel))
        .map((f) => `${f.rel}:${f.size}:${Math.round(f.mtimeMs)}`)
        .join('|')
    )
    .digest('hex');

  const index = {
    meta: {
      builtAt: new Date().toISOString(),
      embedModel: CONFIG.embedModel,
      dim: vectors[0].length,
      files: files.length,
      chunks: chunks.length,
      chunkSize: CONFIG.chunkSize,
      chunkOverlap: CONFIG.chunkOverlap,
      sources: files.map((f) => relative(ROOT, f).replace(/\\/g, '/')),
      // —— 以下三项供 src/indexFreshness.js 判断索引是否过期 ——
      knowledgeFiles,
      fileMtimes: Object.fromEntries(knowledgeFiles.map((f) => [f.rel, new Date(f.mtimeMs).toISOString()])),
      knowledgeHash,
    },
    chunks,
    vectors,
  };
  saveIndex(index);
  const sizeKb = (statSync(CONFIG.indexPathAbs).size / 1024).toFixed(0);
  console.log(`  ✓ ${CONFIG.indexPathAbs}（${sizeKb} KB）`);

  // 4.5 旁路查找表（告警码 / 压缩 / 级别规则）——查表工具用，不进向量检索。
  // 解析失败只警告，不能因此让整个 ingest 失败：索引已经写好了，
  // 查表工具会在数据缺失时如实回「查找表未构建」，而不是让机器人起不来。
  console.log('\n[4.5] 生成查表数据（data/lookups.json）…');
  try {
    const lookups = buildLookups(CONFIG.knowledgeDirAbs, ROOT);
    const counts = describeLookups(lookups);
    if (!lookups.alarmCodes.size && !lookups.compress.length && !lookups.levelRules.length) {
      console.warn('  ! lookup 各节均解析出 0 条 —— 检查 knowledge/ 下字典与规则文件是否在位');
    } else {
      console.log(`  ✓ 告警码 ${counts.alarmCodes} 条 / 压缩规则 ${counts.compress} 条 / 级别规则 ${counts.levelRules} 条`);
    }
    saveLookups(lookups, CONFIG.lookupsPathAbs);
    console.log(`  ✓ ${CONFIG.lookupsPathAbs}`);
  } catch (err) {
    console.warn(`  ! 查表数据生成失败（不影响索引）：${err.message}`);
  }

  console.log('\n索引构建完成。下一步：npm start');
}

main().catch((err) => {
  console.error(`\n意外错误：${err.stack || err.message}`);
  process.exit(1);
});
