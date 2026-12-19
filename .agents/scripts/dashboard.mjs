#!/usr/bin/env node

import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';

function parseCliArgs(argv) {
  const options = {
    port: Number(process.env.DASHBOARD_PORT || 4321),
    host: process.env.DASHBOARD_HOST || '127.0.0.1',
    once: false,
    root: '',
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--port' && argv[i + 1]) {
      options.port = Number(argv[i + 1]);
      i += 1;
    } else if (arg.startsWith('--port=')) {
      options.port = Number(arg.slice('--port='.length));
    } else if (arg === '--host' && argv[i + 1]) {
      options.host = argv[i + 1];
      i += 1;
    } else if (arg.startsWith('--host=')) {
      options.host = arg.slice('--host='.length);
    } else if (arg === '--root' && argv[i + 1]) {
      options.root = argv[i + 1];
      i += 1;
    } else if (arg.startsWith('--root=')) {
      options.root = arg.slice('--root='.length);
    } else if (arg === '--once') {
      options.once = true;
    }
  }

  if (!Number.isInteger(options.port) || options.port < 0 || options.port > 65535) {
    options.port = 4321;
  }

  return options;
}

function resolveRepoRoot(explicitRoot) {
  if (explicitRoot) {
    return path.resolve(explicitRoot);
  }
  const cwd = process.cwd();
  if (fs.existsSync(path.join(cwd, '.agents'))) {
    return cwd;
  }
  try {
    const gitRoot = execFileSync('git', ['rev-parse', '--show-toplevel'], {
      cwd,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim();
    if (gitRoot) {
      return gitRoot;
    }
  } catch {
    return cwd;
  }
  return cwd;
}

function readJsonSafe(filePath) {
  try {
    const raw = fs.readFileSync(filePath, 'utf8');
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

function readWorkflowConfig(repoRoot, rawOverride = null) {
  const workflowPath = path.join(repoRoot, '.agents', 'workflow.json');
  const raw = rawOverride || readJsonSafe(workflowPath) || {};
  const project = raw.project || {};
  const kanban = raw.kanban || {};
  const orchestration = raw.orchestration || {};
  const sandbox = raw.sandbox || {};

  return {
    name: typeof project.name === 'string' && project.name.trim() ? project.name.trim() : path.basename(repoRoot),
    stack: Array.isArray(project.stack) ? project.stack.filter(Boolean) : [],
    defaultBranch: typeof project.defaultBranch === 'string' && project.defaultBranch ? project.defaultBranch : 'main',
    smartZoneLimitTokens: Number(orchestration.smartZoneLimitTokens) || 100000,
    maxParallelWorktrees: Number(orchestration.maxParallelWorktrees) || 3,
    defaultTemplate: typeof orchestration.defaultTemplate === 'string' && orchestration.defaultTemplate
      ? orchestration.defaultTemplate
      : 'parallel-dag-with-review',
    ticketsDir: typeof kanban.ticketsDir === 'string' && kanban.ticketsDir ? kanban.ticketsDir : '.agents/tickets',
    worktreesDir: typeof sandbox.worktreesDir === 'string' && sandbox.worktreesDir ? sandbox.worktreesDir : '.worktrees',
    branchPrefix: typeof sandbox.branchPrefix === 'string' && sandbox.branchPrefix ? sandbox.branchPrefix : 'feat/',
    hasWorkflowFile: fs.existsSync(workflowPath),
  };
}

function unquoteYamlValue(value) {
  const trimmed = value.trim();
  if (
    (trimmed.startsWith('"') && trimmed.endsWith('"')) ||
    (trimmed.startsWith("'") && trimmed.endsWith("'"))
  ) {
    return trimmed.slice(1, -1);
  }
  return trimmed;
}

function parseBlockedByInline(value) {
  const trimmed = value.trim();
  if (!trimmed || trimmed === '[]' || trimmed.toLowerCase() === 'none' || trimmed.toLowerCase() === 'null') {
    return [];
  }
  const inner = trimmed.startsWith('[') && trimmed.endsWith(']')
    ? trimmed.slice(1, -1)
    : trimmed;
  return inner
    .split(',')
    .map((item) => unquoteYamlValue(item))
    .filter((item) => item && item.toLowerCase() !== 'none');
}

function parseFrontmatter(content) {
  const match = content.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$/);
  if (!match) {
    return { data: {}, body: content };
  }

  const lines = match[1].split(/\r?\n/);
  const data = {};
  let currentListKey = null;

  for (const line of lines) {
    if (!line.trim()) {
      continue;
    }
    const listItemMatch = line.match(/^\s*-\s+(.+)$/);
    if (listItemMatch && currentListKey) {
      if (!Array.isArray(data[currentListKey])) {
        data[currentListKey] = [];
      }
      const cleaned = unquoteYamlValue(listItemMatch[1]);
      if (cleaned) {
        data[currentListKey].push(cleaned);
      }
      continue;
    }

    const kvMatch = line.match(/^([A-Za-z0-9_-]+)\s*:\s*(.*)$/);
    if (kvMatch) {
      const key = kvMatch[1].trim();
      const rawVal = kvMatch[2].trim();
      if (key === 'blocked_by') {
        if (rawVal === '') {
          data[key] = [];
          currentListKey = key;
        } else {
          data[key] = parseBlockedByInline(rawVal);
          currentListKey = null;
        }
      } else {
        data[key] = unquoteYamlValue(rawVal);
        currentListKey = null;
      }
    }
  }

  return { data, body: match[2] || '' };
}

function parseChecklist(body) {
  const items = [];
  const lines = body.split(/\r?\n/);
  for (const line of lines) {
    const match = line.match(/^\s*-\s+\[([ xX])\]\s+(.+)$/);
    if (match) {
      items.push({
        done: match[1].toLowerCase() === 'x',
        text: match[2].trim(),
      });
    }
  }
  const completed = items.filter((item) => item.done).length;
  return { items, completed, total: items.length };
}

function extractFirstHeading(body) {
  const match = body.match(/^#\s+(.+)$/m);
  return match ? match[1].trim() : '';
}

function isCompletedStatus(status) {
  return status === 'done' || status === 'verified';
}

function normalizeSpecGroup(specPath) {
  const raw = String(specPath || '').trim().replace(/\\/g, '/');
  if (!raw) {
    return 'standalone';
  }
  const base = path.posix.basename(raw).replace(/\.md$/i, '').trim();
  return base || 'standalone';
}

function parseTicketContent(fileName, relFilePath, content) {
  const stem = fileName.slice(0, -3);
  const { data, body } = parseFrontmatter(content);
  const id = typeof data.id === 'string' && data.id.trim() ? data.id.trim() : stem;
  const title = (typeof data.title === 'string' && data.title.trim()) || extractFirstHeading(body) || id;
  const status = (typeof data.status === 'string' && data.status.trim() ? data.status.trim() : 'ready-for-agent').toLowerCase();
  const mode = (typeof data.mode === 'string' && data.mode.trim() ? data.mode.trim() : 'afk').toLowerCase();
  const blockedBy = Array.isArray(data.blocked_by) ? data.blocked_by : [];
  const spec = typeof data.spec === 'string' ? data.spec.trim() : '';
  const specGroup = normalizeSpecGroup(spec);
  const checklist = parseChecklist(body);

  return {
    id,
    file: relFilePath,
    title,
    status,
    mode: mode === 'hitl' ? 'hitl' : 'afk',
    blockedBy,
    spec,
    specGroup,
    checklist,
    body: body.trim(),
    rawContent: content,
  };
}

function readTickets(baseRoot, ticketsRelDir) {
  const ticketsDir = path.resolve(baseRoot, ticketsRelDir);
  if (!fs.existsSync(ticketsDir)) {
    return [];
  }

  let entries = [];
  try {
    entries = fs.readdirSync(ticketsDir, { withFileTypes: true });
  } catch {
    return [];
  }

  const tickets = [];
  for (const entry of entries) {
    if (!entry.isFile() || !entry.name.endsWith('.md')) {
      continue;
    }
    const filePath = path.join(ticketsDir, entry.name);
    let content = '';
    try {
      content = fs.readFileSync(filePath, 'utf8');
    } catch {
      continue;
    }

    tickets.push(parseTicketContent(entry.name, path.relative(baseRoot, filePath), content));
  }

  tickets.sort((a, b) => a.id.localeCompare(b.id));
  return tickets;
}

function readTicketsFromBranch(repoRoot, branchName, ticketsRelDir) {
  const posixDir = ticketsRelDir.replace(/\\/g, '/').replace(/^\.\//, '').replace(/\/+$/, '');
  if (!posixDir) {
    return [];
  }

  let listOutput = '';
  try {
    listOutput = execFileSync('git', ['ls-tree', '--name-only', branchName, '--', `${posixDir}/`], {
      cwd: repoRoot,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    });
  } catch {
    return [];
  }

  const gitPaths = listOutput
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.endsWith('.md'));

  const tickets = [];
  for (const gitPath of gitPaths) {
    let content = '';
    try {
      content = execFileSync('git', ['show', `${branchName}:${gitPath}`], {
        cwd: repoRoot,
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'ignore'],
      });
    } catch {
      continue;
    }
    tickets.push(parseTicketContent(path.posix.basename(gitPath), gitPath, content));
  }

  tickets.sort((a, b) => a.id.localeCompare(b.id));
  return tickets;
}

function readRuntimeTelemetry(repoRoot) {
  const runtimeDir = path.join(repoRoot, '.agents', 'runtime');
  const map = new Map();
  if (!fs.existsSync(runtimeDir)) {
    return map;
  }

  let entries = [];
  try {
    entries = fs.readdirSync(runtimeDir, { withFileTypes: true });
  } catch {
    return map;
  }

  for (const entry of entries) {
    if (!entry.isFile() || !entry.name.endsWith('.json')) {
      continue;
    }
    const parsed = readJsonSafe(path.join(runtimeDir, entry.name));
    if (!parsed || typeof parsed !== 'object') {
      continue;
    }
    const stem = entry.name.slice(0, -5);
    const ticketId = typeof parsed.ticket_id === 'string' && parsed.ticket_id.trim() ? parsed.ticket_id.trim() : stem;
    map.set(ticketId, {
      ticket_id: ticketId,
      phase: typeof parsed.phase === 'string' ? parsed.phase : 'unknown',
      from_agent: typeof parsed.from_agent === 'string' ? parsed.from_agent : '',
      to_agent: typeof parsed.to_agent === 'string' ? parsed.to_agent : '',
      attempt: Number(parsed.attempt) || 0,
      max_attempts: Number(parsed.max_attempts) || 0,
      duration_sec: Number(parsed.duration_sec) || 0,
      context_tokens: Number(parsed.context_tokens) || 0,
      smart_zone_limit: Number(parsed.smart_zone_limit) || 0,
      smart_zone_status: typeof parsed.smart_zone_status === 'string' ? parsed.smart_zone_status : '',
      verdict: typeof parsed.verdict === 'string' ? parsed.verdict : '',
      updated_at: typeof parsed.updated_at === 'string' ? parsed.updated_at : '',
      last_message: typeof parsed.last_message === 'string' ? parsed.last_message : '',
      log_tail: typeof parsed.log_tail === 'string' ? parsed.log_tail : '',
    });
  }

  return map;
}

function extractTicketIdFromWorktree(wtPath, branch, branchPrefix) {
  const base = path.basename(wtPath || '');
  if (base.startsWith('wt-')) {
    return base.slice(3);
  }
  if (branch && branchPrefix && branch.startsWith(branchPrefix)) {
    return branch.slice(branchPrefix.length);
  }
  if (branch && branch.startsWith('feat/')) {
    return branch.slice(5);
  }
  return null;
}

function readCurrentBranch(repoRoot) {
  try {
    const branch = execFileSync('git', ['rev-parse', '--abbrev-ref', 'HEAD'], {
      cwd: repoRoot,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim();
    return branch || '';
  } catch {
    return '';
  }
}

function readLocalBranches(repoRoot) {
  try {
    const stdout = execFileSync('git', ['for-each-ref', '--format=%(refname:short)', 'refs/heads/'], {
      cwd: repoRoot,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    });
    return stdout
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
  } catch {
    return [];
  }
}

function readWorktrees(repoRoot, worktreesRelDir, branchPrefix) {
  const byTicket = new Map();
  const list = [];
  const gitList = [];
  const resolvedRoot = path.resolve(repoRoot);

  try {
    const stdout = execFileSync('git', ['worktree', 'list', '--porcelain'], {
      cwd: repoRoot,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    });
    const blocks = stdout.trim().split(/\r?\n\r?\n/);
    for (const block of blocks) {
      if (!block.trim()) {
        continue;
      }
      let wtPath = '';
      let head = '';
      let branch = '';
      for (const line of block.split(/\r?\n/)) {
        if (line.startsWith('worktree ')) {
          wtPath = line.slice('worktree '.length).trim();
        } else if (line.startsWith('HEAD ')) {
          head = line.slice('HEAD '.length).trim();
        } else if (line.startsWith('branch ')) {
          branch = line.slice('branch '.length).trim().replace(/^refs\/heads\//, '');
        }
      }
      const absPath = wtPath ? path.resolve(wtPath) : '';
      if (!absPath || absPath === resolvedRoot) {
        continue;
      }
      const ticketId = extractTicketIdFromWorktree(absPath, branch, branchPrefix);
      const record = {
        ticketId,
        name: path.basename(absPath),
        path: path.relative(repoRoot, absPath) || absPath,
        absPath,
        branch,
        head: head.slice(0, 8),
      };
      list.push(record);
      gitList.push(record);
      if (ticketId) {
        byTicket.set(ticketId, record);
      }
    }
  } catch {
  }

  const wtDir = path.resolve(repoRoot, worktreesRelDir);
  if (fs.existsSync(wtDir)) {
    try {
      const entries = fs.readdirSync(wtDir, { withFileTypes: true });
      for (const entry of entries) {
        if (!entry.isDirectory() || !entry.name.startsWith('wt-')) {
          continue;
        }
        const ticketId = entry.name.slice(3);
        if (!byTicket.has(ticketId)) {
          const fullPath = path.resolve(wtDir, entry.name);
          const record = {
            ticketId,
            name: entry.name,
            path: path.relative(repoRoot, fullPath),
            absPath: fullPath,
            branch: `${branchPrefix}${ticketId}`,
            head: '',
          };
          list.push(record);
          byTicket.set(ticketId, record);
        }
      }
    } catch {
    }
  }

  return { byTicket, list, gitList };
}

function enumerateGraphSources(repoRoot, gitWorktrees) {
  const currentBranch = readCurrentBranch(repoRoot);
  const sources = [
    {
      id: 'current',
      label: currentBranch ? `Tree (${currentBranch})` : 'Tree',
      kind: 'current',
      branch: currentBranch,
    },
  ];

  for (const wt of gitWorktrees) {
    sources.push({
      id: `worktree:${wt.absPath}`,
      label: wt.branch ? `Worktree: ${wt.name} (${wt.branch})` : `Worktree: ${wt.name}`,
      kind: 'worktree',
      path: wt.absPath,
      branch: wt.branch,
    });
  }

  const branches = readLocalBranches(repoRoot);
  for (const branchName of branches) {
    if (currentBranch && branchName === currentBranch) {
      continue;
    }
    sources.push({
      id: `branch:${branchName}`,
      label: `Branch: ${branchName}`,
      kind: 'branch',
      branch: branchName,
    });
  }

  return sources;
}

function analyzeDag(tickets, worktreeByTicket, runtimeMap, smartZoneLimitTokens) {
  const ticketById = new Map();
  for (const ticket of tickets) {
    ticketById.set(ticket.id, ticket);
  }

  const outgoing = new Map();
  const indegree = new Map();
  const edges = [];

  for (const ticket of tickets) {
    outgoing.set(ticket.id, []);
    indegree.set(ticket.id, 0);
  }

  for (const ticket of tickets) {
    const seenDeps = new Set();
    for (const depId of ticket.blockedBy) {
      if (depId === ticket.id || !ticketById.has(depId) || seenDeps.has(depId)) {
        continue;
      }
      seenDeps.add(depId);
      outgoing.get(depId).push(ticket.id);
      indegree.set(ticket.id, (indegree.get(ticket.id) || 0) + 1);
      edges.push({
        from: depId,
        to: ticket.id,
        onCriticalPath: false,
      });
    }
  }

  const layers = new Map();
  const queue = [];
  for (const ticket of tickets) {
    if ((indegree.get(ticket.id) || 0) === 0) {
      layers.set(ticket.id, 0);
      queue.push(ticket.id);
    }
  }

  const topoOrder = [];
  let cursor = 0;
  while (cursor < queue.length) {
    const current = queue[cursor];
    cursor += 1;
    topoOrder.push(current);
    const currentLayer = layers.get(current) || 0;
    for (const next of outgoing.get(current) || []) {
      const candidateLayer = currentLayer + 1;
      if (!layers.has(next) || candidateLayer > layers.get(next)) {
        layers.set(next, candidateLayer);
      }
      const nextIn = (indegree.get(next) || 1) - 1;
      indegree.set(next, nextIn);
      if (nextIn === 0) {
        queue.push(next);
      }
    }
  }

  const visitedSet = new Set(topoOrder);
  const cycleNodeIds = new Set();
  let maxAssignedLayer = 0;
  for (const layerVal of layers.values()) {
    if (layerVal > maxAssignedLayer) {
      maxAssignedLayer = layerVal;
    }
  }

  for (const ticket of tickets) {
    if (!visitedSet.has(ticket.id)) {
      cycleNodeIds.add(ticket.id);
      layers.set(ticket.id, topoOrder.length > 0 ? maxAssignedLayer + 1 : 0);
    }
  }

  const longestPath = new Map();
  const predecessor = new Map();
  for (const id of topoOrder) {
    longestPath.set(id, 1);
    predecessor.set(id, null);
  }

  for (const id of topoOrder) {
    const baseLen = longestPath.get(id) || 1;
    for (const next of outgoing.get(id) || []) {
      if (!visitedSet.has(next)) {
        continue;
      }
      if (baseLen + 1 > (longestPath.get(next) || 0)) {
        longestPath.set(next, baseLen + 1);
        predecessor.set(next, id);
      }
    }
  }

  let bestEnd = null;
  let bestLen = 0;
  for (const id of topoOrder) {
    const len = longestPath.get(id) || 0;
    if (len > bestLen) {
      bestLen = len;
      bestEnd = id;
    }
  }

  const criticalPath = [];
  let walker = bestEnd;
  while (walker) {
    criticalPath.push(walker);
    walker = predecessor.get(walker) || null;
  }
  criticalPath.reverse();

  const criticalNodeSet = new Set(criticalPath);
  const criticalEdgeSet = new Set();
  for (let i = 0; i < criticalPath.length - 1; i += 1) {
    criticalEdgeSet.add(`${criticalPath[i]}->${criticalPath[i + 1]}`);
  }

  for (const edge of edges) {
    edge.onCriticalPath = criticalEdgeSet.has(`${edge.from}->${edge.to}`);
  }

  const layerBuckets = new Map();
  const nodes = tickets.map((ticket) => {
    const unresolvedBlockers = ticket.blockedBy.filter((depId) => {
      const dep = ticketById.get(depId);
      return !dep || !isCompletedStatus(dep.status);
    });
    const runtimeRaw = runtimeMap.get(ticket.id) || null;
    const runtime = runtimeRaw
      ? {
          ...runtimeRaw,
          smart_zone_limit: runtimeRaw.smart_zone_limit || smartZoneLimitTokens,
        }
      : null;

    let effectiveStatus = ticket.status;
    if (runtime && runtime.phase === 'failed') {
      effectiveStatus = 'failed';
    } else if ((ticket.status === 'ready-for-agent' || ticket.status === 'todo') && unresolvedBlockers.length > 0) {
      effectiveStatus = 'blocked';
    }

    const layer = layers.get(ticket.id) || 0;
    if (!layerBuckets.has(layer)) {
      layerBuckets.set(layer, []);
    }
    layerBuckets.get(layer).push(ticket.id);

    return {
      ...ticket,
      effectiveStatus,
      unresolvedBlockers,
      blocks: outgoing.get(ticket.id) || [],
      layer,
      inCycle: cycleNodeIds.has(ticket.id),
      onCriticalPath: criticalNodeSet.has(ticket.id),
      worktree: worktreeByTicket.get(ticket.id) || null,
      runtime,
    };
  });

  const sortedLayerKeys = Array.from(layerBuckets.keys()).sort((a, b) => a - b);
  const layerGroups = sortedLayerKeys.map((layerIndex) => ({
    layer: layerIndex,
    ticketIds: layerBuckets.get(layerIndex),
  }));

  const totalTickets = nodes.length;
  const doneTickets = nodes.filter((n) => isCompletedStatus(n.effectiveStatus)).length;
  const inProgressTickets = nodes.filter((n) => n.effectiveStatus === 'in-progress' || n.effectiveStatus === 'in-review').length;
  const blockedTickets = nodes.filter((n) => n.effectiveStatus === 'blocked').length;
  const readyTickets = nodes.filter((n) => n.effectiveStatus === 'ready-for-agent' || n.effectiveStatus === 'todo').length;
  const failedTickets = nodes.filter((n) => n.effectiveStatus === 'failed').length;
  const afkCount = nodes.filter((n) => n.mode === 'afk').length;
  const hitlCount = nodes.filter((n) => n.mode === 'hitl').length;
  const edgeCount = edges.length;
  const criticalPathLength = criticalPath.length;
  const maxParallelism = layerGroups.reduce((max, group) => Math.max(max, group.ticketIds.length), 0);
  const activeWorktreesCount = worktreeByTicket.size;
  const hasCycle = cycleNodeIds.size > 0;

  const complexityScore = totalTickets === 0
    ? 0
    : totalTickets * 3 + edgeCount * 4 + criticalPathLength * 5 + maxParallelism * 3 + hitlCount * 4 + (hasCycle ? 20 : 0);

  let complexityLabel = 'Low';
  if (complexityScore >= 80) {
    complexityLabel = 'High';
  } else if (complexityScore >= 35) {
    complexityLabel = 'Medium';
  }

  return {
    nodes,
    edges,
    dag: {
      layers: layerGroups,
      criticalPath,
      hasCycle,
    },
    metrics: {
      totalTickets,
      doneTickets,
      inProgressTickets,
      blockedTickets,
      readyTickets,
      failedTickets,
      progressPercent: totalTickets > 0 ? Math.round((doneTickets / totalTickets) * 100) : 0,
      edgeCount,
      criticalPathLength,
      maxParallelism,
      afkCount,
      hitlCount,
      activeWorktreesCount,
      complexityScore,
      complexityLabel,
    },
  };
}

const CORE_AGENT_ROLES = [
  { name: 'explorer', model: 'haiku', provider: 'claude' },
  { name: 'implementer', model: 'sonnet', provider: 'claude' },
  { name: 'tester', model: 'sonnet', provider: 'claude' },
  { name: 'reviewer', model: 'opus', provider: 'claude' },
  { name: 'merger', model: 'sonnet', provider: 'claude' },
];

const AGENT_SORT_ORDER = ['explorer', 'planner', 'implementer', 'tester', 'reviewer', 'merger'];

function normalizeAgentKey(name) {
  return String(name || '').toLowerCase().replace(/[^a-z0-9]/g, '');
}

function readAgents(repoRoot, workflowRaw, runtimeMap) {
  const orchestration = (workflowRaw && workflowRaw.orchestration) || {};
  const defaultSmartZoneLimit = Number(orchestration.smartZoneLimitTokens) || 100000;
  const rolesObj = (orchestration.roles && typeof orchestration.roles === 'object') ? orchestration.roles : {};

  const roleByKey = new Map();
  const roleByFile = new Map();
  for (const [roleName, roleCfg] of Object.entries(rolesObj)) {
    if (!roleCfg || typeof roleCfg !== 'object') {
      continue;
    }
    const entry = {
      name: roleName,
      provider: typeof roleCfg.provider === 'string' && roleCfg.provider.trim() ? roleCfg.provider.trim() : 'claude',
      model: typeof roleCfg.model === 'string' && roleCfg.model.trim() ? roleCfg.model.trim() : '',
      agentFile: typeof roleCfg.agentFile === 'string' ? roleCfg.agentFile.trim() : '',
    };
    roleByKey.set(normalizeAgentKey(roleName), entry);
    if (entry.agentFile) {
      roleByFile.set(path.basename(entry.agentFile, '.md').toLowerCase(), entry);
    }
  }

  const agentsByKey = new Map();
  const agentsDir = path.join(repoRoot, '.agents', 'agents');
  if (fs.existsSync(agentsDir)) {
    let entries = [];
    try {
      entries = fs.readdirSync(agentsDir, { withFileTypes: true });
    } catch {
      entries = [];
    }
    for (const entry of entries) {
      if (!entry.isFile() || !entry.name.endsWith('.md')) {
        continue;
      }
      const stem = entry.name.slice(0, -3);
      let content = '';
      try {
        content = fs.readFileSync(path.join(agentsDir, entry.name), 'utf8');
      } catch {
        continue;
      }
      const { data } = parseFrontmatter(content);
      const name = typeof data.name === 'string' && data.name.trim() ? data.name.trim() : stem;
      const key = normalizeAgentKey(name);
      const matchedRole = roleByFile.get(stem.toLowerCase()) || roleByKey.get(key) || null;
      const fmModel = typeof data.model === 'string' && data.model.trim() ? data.model.trim() : '';
      agentsByKey.set(key, {
        name,
        model: (matchedRole && matchedRole.model) || fmModel || 'sonnet',
        provider: (matchedRole && matchedRole.provider) || 'claude',
      });
    }
  }

  for (const [key, roleEntry] of roleByKey.entries()) {
    if (!agentsByKey.has(key)) {
      agentsByKey.set(key, {
        name: roleEntry.name,
        model: roleEntry.model || 'sonnet',
        provider: roleEntry.provider || 'claude',
      });
    }
  }

  if (agentsByKey.size === 0) {
    for (const core of CORE_AGENT_ROLES) {
      agentsByKey.set(normalizeAgentKey(core.name), { ...core });
    }
  }

  const runtimeByPhase = new Map();
  for (const rt of runtimeMap.values()) {
    const phaseKey = normalizeAgentKey(rt.phase);
    if (!phaseKey) {
      continue;
    }
    if (!runtimeByPhase.has(phaseKey)) {
      runtimeByPhase.set(phaseKey, []);
    }
    runtimeByPhase.get(phaseKey).push(rt);
  }

  const agents = Array.from(agentsByKey.entries()).map(([key, agent]) => {
    const matchedRuns = runtimeByPhase.get(key) || [];
    const activeRuns = matchedRuns
      .map((rt) => ({
        ticketId: rt.ticket_id,
        attempt: rt.attempt || 0,
        maxAttempts: rt.max_attempts || 0,
        contextTokens: rt.context_tokens || 0,
        smartZoneLimit: rt.smart_zone_limit || defaultSmartZoneLimit,
        updatedAt: rt.updated_at || '',
      }))
      .sort((a, b) => a.ticketId.localeCompare(b.ticketId));

    return {
      name: agent.name,
      model: agent.model,
      provider: agent.provider,
      status: activeRuns.length > 0 ? 'active' : 'idle',
      activeCount: activeRuns.length,
      activeTicketId: activeRuns[0]?.ticketId || null,
      activeRuns,
    };
  });

  agents.sort((a, b) => {
    const ai = AGENT_SORT_ORDER.indexOf(a.name.toLowerCase());
    const bi = AGENT_SORT_ORDER.indexOf(b.name.toLowerCase());
    if (ai !== -1 && bi !== -1) return ai - bi;
    if (ai !== -1) return -1;
    if (bi !== -1) return 1;
    return a.name.localeCompare(b.name);
  });

  return agents;
}

const IMAGE_MIME_TYPES = {
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.gif': 'image/gif',
};

function isSafePathSegment(segment) {
  if (typeof segment !== 'string' || !segment || segment === '.' || segment === '..') {
    return false;
  }
  if (segment.includes('..') || segment.includes('/') || segment.includes('\\') || segment.includes('\0')) {
    return false;
  }
  return true;
}

function parseCommitTrailers(body) {
  const trailers = {
    tickets: [],
    verified: '',
    reviewed: '',
    pr: '',
  };
  const lines = String(body || '').split(/\r?\n/);
  for (const line of lines) {
    const match = line.match(/^\s*(Ticket|Verified|Reviewed|PR)\s*:\s*(.+)$/i);
    if (!match) {
      continue;
    }
    const key = match[1].toLowerCase();
    const val = match[2].trim();
    if (!val) {
      continue;
    }
    if (key === 'ticket') {
      trailers.tickets.push(val);
    } else if (key === 'verified' && !trailers.verified) {
      trailers.verified = val;
    } else if (key === 'reviewed' && !trailers.reviewed) {
      trailers.reviewed = val;
    } else if (key === 'pr' && !trailers.pr) {
      trailers.pr = val;
    }
  }
  return trailers;
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function readTicketCommits(repoRoot, tickets, ticketsRelDir) {
  const commitsByTicket = new Map();
  for (const ticket of tickets) {
    commitsByTicket.set(ticket.id, []);
  }
  if (tickets.length === 0) {
    return commitsByTicket;
  }

  let rawLog = '';
  try {
    rawLog = execFileSync(
      'git',
      ['log', '--format=%x1d%H%x1f%h%x1f%an%x1f%aI%x1f%s%x1f%b%x1e', '--numstat', '-n', '300'],
      {
        cwd: repoRoot,
        encoding: 'utf8',
        maxBuffer: 24 * 1024 * 1024,
        stdio: ['ignore', 'pipe', 'ignore'],
      },
    );
  } catch {
    return commitsByTicket;
  }

  const normTicketsDir = String(ticketsRelDir || '.agents/tickets')
    .replace(/\\/g, '/')
    .replace(/^\.\//, '')
    .replace(/\/+$/, '');

  const idByLower = new Map();
  const ticketByFilePath = new Map();
  const prefixBuckets = new Map();
  const idPatterns = [];

  for (const ticket of tickets) {
    const lower = ticket.id.toLowerCase();
    idByLower.set(lower, ticket.id);
    ticketByFilePath.set(`.agents/tickets/${ticket.id}.md`, ticket.id);
    if (normTicketsDir) {
      ticketByFilePath.set(`${normTicketsDir}/${ticket.id}.md`, ticket.id);
    }
    if (ticket.file) {
      ticketByFilePath.set(String(ticket.file).replace(/\\/g, '/').replace(/^\.\//, ''), ticket.id);
    }
    const prefixMatch = ticket.id.match(/^(\d+)(?:-|$)/);
    if (prefixMatch) {
      const prefix = prefixMatch[1];
      if (!prefixBuckets.has(prefix)) {
        prefixBuckets.set(prefix, []);
      }
      prefixBuckets.get(prefix).push(ticket.id);
    }
    idPatterns.push({
      id: ticket.id,
      lower,
      regex: new RegExp(`(?:^|[^a-z0-9_-])${escapeRegExp(lower)}(?:$|[^a-z0-9_-])`, 'i'),
    });
  }

  const uniquePrefixMap = new Map();
  for (const [prefix, ids] of prefixBuckets.entries()) {
    if (ids.length === 1) {
      uniquePrefixMap.set(prefix, ids[0]);
    }
  }

  const chunks = rawLog.split('\x1d');
  for (const chunk of chunks) {
    if (!chunk) {
      continue;
    }
    const sepIdx = chunk.indexOf('\x1e');
    if (sepIdx === -1) {
      continue;
    }
    const headerPart = chunk.slice(0, sepIdx);
    const numstatPart = chunk.slice(sepIdx + 1);
    const fields = headerPart.split('\x1f');
    if (fields.length < 5) {
      continue;
    }

    const sha = (fields[0] || '').trim();
    const shortSha = (fields[1] || '').trim();
    const author = (fields[2] || '').trim();
    const date = (fields[3] || '').trim();
    const subject = (fields[4] || '').trim();
    const body = (fields[5] || '').trim();
    if (!sha) {
      continue;
    }

    const files = [];
    let totalAdded = 0;
    let totalDeleted = 0;
    for (const line of numstatPart.split(/\r?\n/)) {
      const m = line.match(/^(\d+|-)\t(\d+|-)\t(.+)$/);
      if (!m) {
        continue;
      }
      const added = m[1] === '-' ? 0 : Number(m[1]);
      const deleted = m[2] === '-' ? 0 : Number(m[2]);
      const filePath = m[3].trim();
      totalAdded += added;
      totalDeleted += deleted;
      files.push({ path: filePath, added, deleted });
    }

    const trailers = parseCommitTrailers(body);
    const matchedIds = new Set();

    for (const rawTicketVal of trailers.tickets) {
      const trimmedVal = rawTicketVal.trim().toLowerCase();
      if (idByLower.has(trimmedVal)) {
        matchedIds.add(idByLower.get(trimmedVal));
      } else if (uniquePrefixMap.has(trimmedVal)) {
        matchedIds.add(uniquePrefixMap.get(trimmedVal));
      }
    }

    for (const fileEntry of files) {
      const cleanPath = fileEntry.path.replace(/\\/g, '/').replace(/^\.\//, '');
      const directId = ticketByFilePath.get(cleanPath);
      if (directId) {
        matchedIds.add(directId);
      }
    }

    const searchableText = `${subject}\n${body}`;
    const searchableLower = searchableText.toLowerCase();
    for (const entry of idPatterns) {
      if (searchableLower.includes(entry.lower) && entry.regex.test(searchableText)) {
        matchedIds.add(entry.id);
      }
    }

    const branchPrefixRe = /(?:feat|fix|chore|ticket|refactor|docs|test|hotfix)\/(\d+)(?:[^0-9]|$)/gi;
    let prefixHit = branchPrefixRe.exec(searchableText);
    while (prefixHit) {
      const matched = uniquePrefixMap.get(prefixHit[1]);
      if (matched) {
        matchedIds.add(matched);
      }
      prefixHit = branchPrefixRe.exec(searchableText);
    }

    const ticketNumRe = /\bticket\s*#?(\d+)\b/gi;
    let ticketHit = ticketNumRe.exec(searchableText);
    while (ticketHit) {
      const matched = uniquePrefixMap.get(ticketHit[1]);
      if (matched) {
        matchedIds.add(matched);
      }
      ticketHit = ticketNumRe.exec(searchableText);
    }

    if (matchedIds.size === 0) {
      continue;
    }

    const commitRecord = {
      sha,
      shortSha,
      author,
      date,
      subject,
      trailers: {
        ticket: trailers.tickets[0] || '',
        verified: trailers.verified,
        reviewed: trailers.reviewed,
        pr: trailers.pr,
      },
      files: files.slice(0, 40),
      fileCount: files.length,
      totalAdded,
      totalDeleted,
    };

    for (const ticketId of matchedIds) {
      const list = commitsByTicket.get(ticketId);
      if (list && list.length < 5) {
        list.push(commitRecord);
      }
    }
  }

  return commitsByTicket;
}

function readLocalEvidence(repoRoot, ticketId) {
  const empty = { proof: null, screenshots: [] };
  if (!isSafePathSegment(ticketId)) {
    return empty;
  }
  const evidenceDir = path.resolve(repoRoot, '.agents', 'evidence', ticketId);
  if (!fs.existsSync(evidenceDir)) {
    return empty;
  }

  let proof = null;
  const proofRaw = readJsonSafe(path.join(evidenceDir, 'proof.json'));
  if (proofRaw && typeof proofRaw === 'object') {
    proof = {
      commit_sha: typeof proofRaw.commit_sha === 'string' ? proofRaw.commit_sha.trim() : '',
      pr_url: typeof proofRaw.pr_url === 'string' ? proofRaw.pr_url.trim() : '',
      verify_summary: typeof proofRaw.verify_summary === 'string' ? proofRaw.verify_summary.trim() : '',
      reviewer_verdict: typeof proofRaw.reviewer_verdict === 'string' ? proofRaw.reviewer_verdict.trim() : '',
      notes: typeof proofRaw.notes === 'string' ? proofRaw.notes.trim() : '',
      captured_at: typeof proofRaw.captured_at === 'string' ? proofRaw.captured_at.trim() : '',
    };
  }

  const screenshots = [];
  let entries = [];
  try {
    entries = fs.readdirSync(evidenceDir, { withFileTypes: true });
  } catch {
    entries = [];
  }

  for (const entry of entries) {
    if (!entry.isFile() || !isSafePathSegment(entry.name)) {
      continue;
    }
    const ext = path.extname(entry.name).toLowerCase();
    if (!IMAGE_MIME_TYPES[ext]) {
      continue;
    }
    screenshots.push({
      name: entry.name,
      url: `/api/evidence/${encodeURIComponent(ticketId)}/${encodeURIComponent(entry.name)}`,
    });
  }
  screenshots.sort((a, b) => a.name.localeCompare(b.name));

  return { proof, screenshots };
}

const TOPIC_PALETTE = [
  '#a3d5f5',
  '#7ec8a0',
  '#b79cf7',
  '#e5a972',
  '#e288a8',
  '#7cc4d4',
  '#c9b87c',
  '#9aa6f5',
];

const STANDALONE_TOPIC_COLOR = '#7a7a85';

const TRACKED_AGENT_ROLES = [
  'orchestrator',
  'explorer',
  'implementer',
  'tester',
  'ui-polisher',
  'reviewer',
  'merger',
  'security-auditor',
  'web-performance-auditor',
];

const CORE_GRAPH_ROLES = ['orchestrator', 'implementer', 'tester', 'reviewer', 'merger'];
const OPTIONAL_GRAPH_ROLES = ['explorer', 'ui-polisher', 'security-auditor', 'web-performance-auditor'];

const DETAILED_SUB_STAGE_DEFS = [
  { id: 'verify-gate', label: 'verify.sh Gate', parentRole: 'tester', group: 'tester-group', zeroToken: true },
  { id: 'blast-radius', label: 'Blast Radius', parentRole: 'tester', group: 'tester-group', zeroToken: false },
  { id: 'live-ui', label: 'Live UI / DevTools', parentRole: 'tester', group: 'tester-group', zeroToken: false },
  { id: 'prove-it', label: 'Prove-It Red', parentRole: 'tester', group: 'tester-group', zeroToken: false },
  { id: 'rev-spec', label: 'Axis 1: Spec & Doubt', parentRole: 'reviewer', group: 'reviewer-group', zeroToken: false },
  { id: 'rev-arch', label: 'Axis 2: Deep Modules', parentRole: 'reviewer', group: 'reviewer-group', zeroToken: false },
];

const SUB_STAGE_PARENT_MAP = new Map(DETAILED_SUB_STAGE_DEFS.map((d) => [d.id, d.parentRole]));

function normalizeSubStageRole(rawRole) {
  const r = String(rawRole || '').trim().toLowerCase();
  if (!r) {
    return '';
  }
  if (r === 'verify-gate' || r === 'verifying' || r === 'verified' || r === 'verify-failed') {
    return 'verify-gate';
  }
  if (r === 'blast-radius' || r === 'live-ui' || r === 'prove-it' || r === 'rev-spec' || r === 'rev-arch') {
    return r;
  }
  return '';
}

function computeSmartZoneStatus(contextTokens, smartZoneLimit) {
  const tokens = Number(contextTokens) || 0;
  const limit = Number(smartZoneLimit) > 0 ? Number(smartZoneLimit) : 100000;
  if (tokens <= 0) {
    return 'unknown';
  }
  if (tokens > limit) {
    return 'overflow';
  }
  if (tokens * 100 >= limit * 75) {
    return 'warn';
  }
  return 'ok';
}

function normalizeSmartZoneStatus(rawStatus, contextTokens, smartZoneLimit) {
  const s = String(rawStatus || '').trim().toLowerCase();
  if (s === 'ok' || s === 'warn' || s === 'overflow' || s === 'unknown') {
    return s;
  }
  return computeSmartZoneStatus(contextTokens, smartZoneLimit);
}

function normalizeKnownAgentRole(rawRole) {
  const r = String(rawRole || '').trim().toLowerCase();
  if (!r) {
    return '';
  }
  if (r === 'worktree-up') {
    return 'orchestrator';
  }
  const sub = normalizeSubStageRole(r);
  if (sub) {
    return SUB_STAGE_PARENT_MAP.get(sub) || '';
  }
  if (TRACKED_AGENT_ROLES.includes(r)) {
    return r;
  }
  return '';
}

function inferEventVerdict(phase, message) {
  const p = String(phase || '').toLowerCase();
  const m = String(message || '');
  if (/\bpolish[_ ]required\b/i.test(m)) {
    return 'POLISH_REQUIRED';
  }
  if (/\bchanges[_ ]requested\b/i.test(m)) {
    return 'CHANGES_REQUESTED';
  }
  if (p === 'failed' || /\b(fail|failed|error|rejected)\b/i.test(m)) {
    return 'FAILED';
  }
  if (p === 'done' || p === 'merger' || /\bmerged\b/i.test(m)) {
    return 'MERGED';
  }
  if (/\bapproved\b/i.test(m)) {
    return 'APPROVED';
  }
  if (/\b(pass|passed|verified)\b/i.test(m)) {
    return 'PASSED';
  }
  if (/\bretry(ing)?\b/i.test(m)) {
    return 'RETRY';
  }
  return '';
}

function readTicketEvents(repoRoot, ticketId, runtime, commits, defaultSmartZoneLimit = 100000) {
  const events = [];
  const fallbackLimit = Number(defaultSmartZoneLimit) > 0 ? Number(defaultSmartZoneLimit) : 100000;
  if (isSafePathSegment(ticketId)) {
    const eventsPath = path.join(repoRoot, '.agents', 'runtime', `${ticketId}.events.jsonl`);
    if (fs.existsSync(eventsPath)) {
      let raw = '';
      try {
        raw = fs.readFileSync(eventsPath, 'utf8');
      } catch {
        raw = '';
      }
      for (const line of raw.split(/\r?\n/)) {
        const trimmed = line.trim();
        if (!trimmed) {
          continue;
        }
        try {
          const parsed = JSON.parse(trimmed);
          if (!parsed || typeof parsed !== 'object') {
            continue;
          }
          const phase = typeof parsed.phase === 'string' && parsed.phase.trim() ? parsed.phase.trim() : 'unknown';
          const message = typeof parsed.message === 'string'
            ? parsed.message
            : (typeof parsed.last_message === 'string' ? parsed.last_message : '');
          const fromAgent = typeof parsed.from_agent === 'string' && parsed.from_agent.trim()
            ? parsed.from_agent.trim().toLowerCase()
            : (phase === 'worktree-up' ? 'orchestrator' : phase.toLowerCase());
          const toAgent = typeof parsed.to_agent === 'string' ? parsed.to_agent.trim().toLowerCase() : '';
          const durationSec = Math.max(0, Number(parsed.duration_sec) || 0);
          const contextTokens = Math.max(0, Number(parsed.context_tokens) || 0);
          const smartZoneLimit = Number(parsed.smart_zone_limit) > 0 ? Number(parsed.smart_zone_limit) : fallbackLimit;
          const smartZoneStatus = normalizeSmartZoneStatus(parsed.smart_zone_status, contextTokens, smartZoneLimit);
          const verdict = typeof parsed.verdict === 'string' && parsed.verdict.trim()
            ? parsed.verdict.trim().toUpperCase()
            : inferEventVerdict(phase, message);
          events.push({
            ts: typeof parsed.ts === 'string' ? parsed.ts : (typeof parsed.updated_at === 'string' ? parsed.updated_at : ''),
            phase,
            from_agent: fromAgent,
            to_agent: toAgent,
            attempt: Number(parsed.attempt) || 0,
            max_attempts: Number(parsed.max_attempts) || 0,
            duration_sec: durationSec,
            context_tokens: contextTokens,
            smart_zone_limit: smartZoneLimit,
            smart_zone_status: smartZoneStatus,
            message,
            log_tail: typeof parsed.log_tail === 'string' ? parsed.log_tail : '',
            verdict,
            source: 'runtime',
          });
        } catch {
        }
      }
    }
  }

  if (events.length > 0) {
    return events.slice(-50);
  }

  const synthesized = [];
  const commitList = Array.isArray(commits) ? [...commits] : [];
  commitList.sort((a, b) => String(a.date || '').localeCompare(String(b.date || '')));

  for (const c of commitList) {
    const tr = c.trailers || {};
    const shaLabel = c.shortSha || (c.sha ? c.sha.slice(0, 7) : '');
    const logLines = [];
    if (tr.ticket) logLines.push(`Ticket: ${tr.ticket}`);
    if (tr.verified) logLines.push(`Verified: ${tr.verified}`);
    if (tr.reviewed) logLines.push(`Reviewed: ${tr.reviewed}`);
    if (tr.pr) logLines.push(`PR: ${tr.pr}`);
    const fileCount = Number(c.fileCount) || (Array.isArray(c.files) ? c.files.length : 0);
    if (fileCount > 0 || (c.totalAdded || 0) > 0 || (c.totalDeleted || 0) > 0) {
      logLines.push(`Diff: +${c.totalAdded || 0} / -${c.totalDeleted || 0} across ${fileCount} ${fileCount === 1 ? 'file' : 'files'}`);
    }
    let verdict = 'MERGED';
    if (tr.reviewed) {
      verdict = 'APPROVED';
    } else if (tr.verified) {
      verdict = 'PASSED';
    }
    synthesized.push({
      ts: c.date || '',
      phase: 'commit',
      from_agent: 'commit',
      to_agent: '',
      attempt: 0,
      max_attempts: 0,
      duration_sec: 0,
      context_tokens: 0,
      smart_zone_limit: fallbackLimit,
      smart_zone_status: 'unknown',
      message: `${shaLabel ? `${shaLabel} · ` : ''}${c.subject || 'Commit recorded'}${c.author ? ` — ${c.author}` : ''}`,
      log_tail: logLines.join('\n'),
      verdict,
      source: 'git',
    });
  }

  if (runtime && typeof runtime === 'object') {
    const phase = runtime.phase || 'unknown';
    const message = runtime.last_message || `Phase: ${phase}`;
    const fromAgent = runtime.from_agent
      ? String(runtime.from_agent).toLowerCase()
      : (phase === 'worktree-up' ? 'orchestrator' : String(phase).toLowerCase());
    const toAgent = runtime.to_agent ? String(runtime.to_agent).toLowerCase() : '';
    const contextTokens = Math.max(0, Number(runtime.context_tokens) || 0);
    const smartZoneLimit = Number(runtime.smart_zone_limit) > 0 ? Number(runtime.smart_zone_limit) : fallbackLimit;
    synthesized.push({
      ts: runtime.updated_at || '',
      phase,
      from_agent: fromAgent,
      to_agent: toAgent,
      attempt: Number(runtime.attempt) || 0,
      max_attempts: Number(runtime.max_attempts) || 0,
      duration_sec: Math.max(0, Number(runtime.duration_sec) || 0),
      context_tokens: contextTokens,
      smart_zone_limit: smartZoneLimit,
      smart_zone_status: normalizeSmartZoneStatus(runtime.smart_zone_status, contextTokens, smartZoneLimit),
      message,
      log_tail: runtime.log_tail || '',
      verdict: runtime.verdict ? String(runtime.verdict).toUpperCase() : inferEventVerdict(phase, message),
      source: 'runtime',
    });
  }

  synthesized.sort((a, b) => String(a.ts || '').localeCompare(String(b.ts || '')));
  return synthesized.slice(-50);
}

function buildTicketAgentAnalytics(events, ticket, defaultSmartZoneLimit = 100000) {
  const fallbackLimit = Number(defaultSmartZoneLimit) > 0 ? Number(defaultSmartZoneLimit) : 100000;
  const statsMap = new Map();
  const subStatsMap = new Map();
  const explicitSubStages = new Set();
  const observedRoles = new Set();
  const edgeCounts = new Map();
  const subEdgeCounts = new Map();
  let lastEdgeKey = '';
  let lastTargetRole = '';

  const createEmptyStat = (role) => ({
    role,
    status: 'pending',
    runs: 0,
    totalDurationSec: 0,
    maxContextTokens: 0,
    smartZoneLimit: fallbackLimit,
    smartZoneStatus: 'unknown',
    lastVerdict: '',
    lastMessage: '',
    lastTs: '',
  });

  const ensureStat = (role) => {
    if (!statsMap.has(role)) {
      statsMap.set(role, createEmptyStat(role));
    }
    return statsMap.get(role);
  };

  const ensureSubStat = (subId) => {
    if (!subStatsMap.has(subId)) {
      subStatsMap.set(subId, createEmptyStat(subId));
    }
    return subStatsMap.get(subId);
  };

  const eventList = Array.isArray(events) ? events : [];
  for (const ev of eventList) {
    const rawFrom = String(ev.from_agent || ev.phase || '').trim().toLowerCase();
    const rawTo = String(ev.to_agent || '').trim().toLowerCase();
    const rawPhase = String(ev.phase || '').trim().toLowerCase();
    const fromSub = normalizeSubStageRole(rawFrom) || normalizeSubStageRole(rawPhase);
    const toSub = normalizeSubStageRole(rawTo);
    const fromRole = normalizeKnownAgentRole(ev.from_agent || ev.phase);
    const toRole = normalizeKnownAgentRole(ev.to_agent);
    const verdict = String(ev.verdict || '').toUpperCase();
    const durationSec = Math.max(0, Number(ev.duration_sec) || 0);
    const contextTokens = Math.max(0, Number(ev.context_tokens) || 0);
    const limit = Number(ev.smart_zone_limit) > 0 ? Number(ev.smart_zone_limit) : fallbackLimit;

    if (fromSub) {
      explicitSubStages.add(fromSub);
      const subSt = ensureSubStat(fromSub);
      if (verdict !== 'STARTED' && rawPhase !== 'verifying') {
        subSt.runs += 1;
      }
      subSt.totalDurationSec += durationSec;
      if (contextTokens > subSt.maxContextTokens) {
        subSt.maxContextTokens = contextTokens;
      }
      if (limit > 0) {
        subSt.smartZoneLimit = limit;
      }
      if (verdict) {
        subSt.lastVerdict = verdict;
      }
      if (ev.message) {
        subSt.lastMessage = ev.message;
      }
      if (ev.ts) {
        subSt.lastTs = ev.ts;
      }
      if (verdict === 'FAILED' || rawPhase === 'failed' || rawPhase === 'verify-failed') {
        subSt.status = 'failed';
      } else if (
        rawPhase === 'verified' ||
        verdict === 'PASSED' ||
        verdict === 'APPROVED' ||
        verdict === 'MERGED' ||
        verdict === 'HANDOFF' ||
        verdict === 'CHANGES_REQUESTED' ||
        verdict === 'POLISH_REQUIRED' ||
        verdict === 'RETRY'
      ) {
        subSt.status = 'done';
      } else if (subSt.status === 'pending' || rawPhase === 'verifying') {
        subSt.status = 'active';
      }
    }

    if (toSub) {
      explicitSubStages.add(toSub);
      const targetSub = ensureSubStat(toSub);
      if (targetSub.status === 'pending') {
        targetSub.status = 'active';
      }
    }

    const detailedFromKey = fromSub || fromRole;
    const detailedToKey = toSub || toRole;
    if (detailedFromKey && detailedToKey && detailedFromKey !== detailedToKey) {
      const subKey = `${detailedFromKey}->${detailedToKey}`;
      subEdgeCounts.set(subKey, (subEdgeCounts.get(subKey) || 0) + 1);
    }

    const isIntraParentHandoff = Boolean(fromSub && toRole && SUB_STAGE_PARENT_MAP.get(fromSub) === toRole && rawTo === toRole);
    const isVerifyGateFanOut = Boolean(fromSub === 'verify-gate' && (toRole === 'tester' || toRole === 'reviewer' || toRole === 'ui-polisher'));

    if (fromRole && !(isVerifyGateFanOut && toRole !== 'tester')) {
      observedRoles.add(fromRole);
      const st = ensureStat(fromRole);
      if (verdict !== 'STARTED' && !isIntraParentHandoff && !isVerifyGateFanOut) {
        st.runs += 1;
      }
      st.totalDurationSec += durationSec;
      if (contextTokens > st.maxContextTokens) {
        st.maxContextTokens = contextTokens;
      }
      if (limit > 0) {
        st.smartZoneLimit = limit;
      }
      if (verdict && !isIntraParentHandoff && !isVerifyGateFanOut) {
        st.lastVerdict = verdict;
      }
      if (ev.message) {
        st.lastMessage = ev.message;
      }
      if (ev.ts) {
        st.lastTs = ev.ts;
      }
      if (verdict === 'FAILED' || rawPhase === 'failed' || rawPhase === 'verify-failed') {
        st.status = 'failed';
      } else if (isIntraParentHandoff || isVerifyGateFanOut) {
        st.status = 'active';
      } else if (
        verdict === 'PASSED' ||
        verdict === 'APPROVED' ||
        verdict === 'MERGED' ||
        verdict === 'HANDOFF' ||
        verdict === 'CHANGES_REQUESTED' ||
        verdict === 'POLISH_REQUIRED' ||
        verdict === 'RETRY'
      ) {
        st.status = 'done';
      } else if (st.status === 'pending') {
        st.status = 'active';
      }
    }

    if (toRole) {
      observedRoles.add(toRole);
      const targetStat = ensureStat(toRole);
      if (targetStat.status === 'pending') {
        targetStat.status = 'active';
      }
      lastTargetRole = toRole;
    }

    if (isVerifyGateFanOut && (toRole === 'reviewer' || toRole === 'ui-polisher')) {
      const fanKey = `implementer->${toRole}`;
      edgeCounts.set(fanKey, (edgeCounts.get(fanKey) || 0) + 1);
      lastEdgeKey = fanKey;
    } else if (fromRole && toRole && fromRole !== toRole) {
      const edgeKey = `${fromRole}->${toRole}`;
      edgeCounts.set(edgeKey, (edgeCounts.get(edgeKey) || 0) + 1);
      lastEdgeKey = edgeKey;
    }
  }

  for (const role of observedRoles) {
    const st = statsMap.get(role);
    if (st && st.runs === 0 && st.status !== 'pending') {
      st.runs = 1;
    }
  }

  for (const subId of explicitSubStages) {
    const subSt = subStatsMap.get(subId);
    if (subSt && subSt.runs === 0 && subSt.status !== 'pending') {
      subSt.runs = 1;
    }
  }

  const runtime = ticket && ticket.runtime ? ticket.runtime : null;
  const effectiveStatus = ticket && ticket.effectiveStatus ? String(ticket.effectiveStatus).toLowerCase() : '';
  const rtPhaseRole = runtime ? normalizeKnownAgentRole(runtime.phase) : '';
  const rtToRole = runtime ? normalizeKnownAgentRole(runtime.to_agent) : '';
  const rtVerdict = runtime && runtime.verdict ? String(runtime.verdict).toUpperCase() : '';
  const isHandoffVerdict = rtVerdict === 'APPROVED' || rtVerdict === 'PASSED' || rtVerdict === 'HANDOFF' || rtVerdict === 'CHANGES_REQUESTED' || rtVerdict === 'POLISH_REQUIRED' || rtVerdict === 'RETRY';

  if (isCompletedStatus(effectiveStatus) || (runtime && runtime.phase === 'done')) {
    if (observedRoles.size === 0) {
      for (const role of CORE_GRAPH_ROLES) {
        observedRoles.add(role);
        const st = ensureStat(role);
        st.status = 'done';
        st.runs = 1;
      }
    } else {
      for (const st of statsMap.values()) {
        if (st.status === 'active') {
          st.status = 'done';
        }
      }
    }
    for (const subSt of subStatsMap.values()) {
      if (subSt.status === 'active') {
        subSt.status = 'done';
      }
    }
  } else if (effectiveStatus === 'failed' || (runtime && runtime.phase === 'failed')) {
    if (rtPhaseRole) {
      observedRoles.add(rtPhaseRole);
      ensureStat(rtPhaseRole).status = 'failed';
    } else if (lastTargetRole && statsMap.has(lastTargetRole)) {
      statsMap.get(lastTargetRole).status = 'failed';
    }
  } else {
    const activeRole = (isHandoffVerdict && rtToRole)
      || rtPhaseRole
      || (effectiveStatus === 'in-review' ? 'reviewer' : (effectiveStatus === 'in-progress' ? 'implementer' : ''));
    if (activeRole) {
      observedRoles.add(activeRole);
      const st = ensureStat(activeRole);
      st.status = 'active';
      if (!isHandoffVerdict && runtime && Number(runtime.context_tokens) > st.maxContextTokens) {
        st.maxContextTokens = Number(runtime.context_tokens) || 0;
      }
      if (runtime && Number(runtime.smart_zone_limit) > 0) {
        st.smartZoneLimit = Number(runtime.smart_zone_limit);
      }
      if (st.runs === 0 && !isHandoffVerdict) {
        st.runs = 1;
      }
      const parallelEvalRoles = new Set(['tester', 'reviewer', 'ui-polisher']);
      for (const [otherRole, otherStat] of statsMap.entries()) {
        if (otherRole !== activeRole && otherStat.status === 'active' && !(parallelEvalRoles.has(activeRole) && parallelEvalRoles.has(otherRole))) {
          otherStat.status = 'done';
        }
      }
    }
  }

  for (const st of statsMap.values()) {
    st.smartZoneStatus = computeSmartZoneStatus(st.maxContextTokens, st.smartZoneLimit);
  }
  for (const subSt of subStatsMap.values()) {
    subSt.smartZoneStatus = computeSmartZoneStatus(subSt.maxContextTokens, subSt.smartZoneLimit);
  }

  const agentStats = TRACKED_AGENT_ROLES
    .filter((role) => observedRoles.has(role))
    .map((role) => ({ ...statsMap.get(role) }));

  const hasExplorer = observedRoles.has('explorer');
  const hasUiPolisher = observedRoles.has('ui-polisher');
  const hasSecurity = observedRoles.has('security-auditor');
  const hasWebPerf = observedRoles.has('web-performance-auditor');

  const graphRoleIds = [...CORE_GRAPH_ROLES];
  for (const optRole of OPTIONAL_GRAPH_ROLES) {
    if (observedRoles.has(optRole)) {
      graphRoleIds.push(optRole);
    }
  }
  graphRoleIds.sort((a, b) => TRACKED_AGENT_ROLES.indexOf(a) - TRACKED_AGENT_ROLES.indexOf(b));

  const graphNodeSet = new Set(graphRoleIds);
  const graphNodes = graphRoleIds.map((role) => {
    const st = statsMap.get(role) || createEmptyStat(role);
    return { id: role, ...st };
  });

  const baseEdges = [];
  if (hasExplorer) {
    baseEdges.push({ from: 'orchestrator', to: 'explorer', isCycle: false, label: '' });
    baseEdges.push({ from: 'explorer', to: 'implementer', isCycle: false, label: '' });
    if ((edgeCounts.get('orchestrator->implementer') || 0) > 0) {
      baseEdges.push({ from: 'orchestrator', to: 'implementer', isCycle: false, label: '' });
    }
  } else {
    baseEdges.push({ from: 'orchestrator', to: 'implementer', isCycle: false, label: '' });
  }
  baseEdges.push({ from: 'implementer', to: 'tester', isCycle: false, label: '' });
  baseEdges.push({ from: 'implementer', to: 'reviewer', isCycle: false, label: '' });
  if (hasUiPolisher) {
    baseEdges.push({ from: 'implementer', to: 'ui-polisher', isCycle: false, label: '' });
  }
  baseEdges.push({ from: 'tester', to: 'merger', isCycle: false, label: '' });
  if (hasUiPolisher) {
    baseEdges.push({ from: 'ui-polisher', to: 'merger', isCycle: false, label: '' });
  }
  baseEdges.push({ from: 'reviewer', to: 'merger', isCycle: false, label: '' });

  if (hasSecurity) {
    baseEdges.push({ from: 'reviewer', to: 'security-auditor', isCycle: false, label: '' });
    baseEdges.push({ from: 'security-auditor', to: 'merger', isCycle: false, label: '' });
  }
  if (hasWebPerf) {
    baseEdges.push({ from: 'reviewer', to: 'web-performance-auditor', isCycle: false, label: '' });
    baseEdges.push({ from: 'web-performance-auditor', to: 'merger', isCycle: false, label: '' });
  }

  baseEdges.push({ from: 'tester', to: 'implementer', isCycle: true, label: 'retry' });
  if (hasUiPolisher) {
    baseEdges.push({ from: 'ui-polisher', to: 'implementer', isCycle: true, label: 'polish required' });
  }
  baseEdges.push({ from: 'reviewer', to: 'implementer', isCycle: true, label: 'changes requested' });

  const suppressedSerialEdges = new Set(['tester->reviewer', 'tester->ui-polisher', 'ui-polisher->reviewer']);
  const edgeKeySet = new Set(baseEdges.map((e) => `${e.from}->${e.to}`));
  for (const [edgeKey] of edgeCounts.entries()) {
    if (edgeKeySet.has(edgeKey) || suppressedSerialEdges.has(edgeKey)) {
      continue;
    }
    const [from, to] = edgeKey.split('->');
    if (graphNodeSet.has(from) && graphNodeSet.has(to)) {
      const fromIdx = TRACKED_AGENT_ROLES.indexOf(from);
      const toIdx = TRACKED_AGENT_ROLES.indexOf(to);
      baseEdges.push({
        from,
        to,
        isCycle: toIdx < fromIdx,
        label: toIdx < fromIdx ? 'retry' : '',
      });
      edgeKeySet.add(edgeKey);
    }
  }

  const graphEdges = baseEdges.map((edge) => {
    const key = `${edge.from}->${edge.to}`;
    const fromNode = statsMap.get(edge.from);
    const toNode = statsMap.get(edge.to);
    let count = edgeCounts.get(key) || 0;
    if (count === 0 && !edge.isCycle) {
      if (edge.from === 'implementer' && (edge.to === 'tester' || edge.to === 'reviewer' || edge.to === 'ui-polisher')) {
        count = subEdgeCounts.get(`verify-gate->${edge.to}`) || (toNode && toNode.status !== 'pending' ? 1 : 0);
      } else if (edge.to === 'merger' && toNode && toNode.status !== 'pending' && fromNode && fromNode.status === 'done') {
        count = 1;
      }
    }
    const active = count > 0 && (key === lastEdgeKey || Boolean(toNode && toNode.status === 'active'));
    return {
      ...edge,
      count,
      active,
    };
  });

  const testerParent = statsMap.get('tester') || createEmptyStat('tester');
  const reviewerParent = statsMap.get('reviewer') || createEmptyStat('reviewer');
  const explicitVerifyGate = explicitSubStages.has('verify-gate') ? subStatsMap.get('verify-gate') : null;
  const testerRetryCount = edgeCounts.get('tester->implementer') || 0;
  const polisherRetryCount = edgeCounts.get('ui-polisher->implementer') || 0;
  const reviewerRetryCount = edgeCounts.get('reviewer->implementer') || 0;

  const deriveSubNode = (def) => {
    if (explicitSubStages.has(def.id)) {
      const ex = subStatsMap.get(def.id);
      return {
        id: def.id,
        label: def.label,
        parentRole: def.parentRole,
        group: def.group,
        ...ex,
      };
    }

    const parent = def.parentRole === 'tester' ? testerParent : reviewerParent;
    let status = 'pending';
    if (def.parentRole === 'tester') {
      if (parent.status === 'done') {
        status = def.id === 'prove-it' ? 'pending' : 'done';
      } else if (parent.status === 'failed') {
        if (explicitVerifyGate && explicitVerifyGate.status === 'failed') {
          status = def.id === 'prove-it' ? 'failed' : 'pending';
        } else if (def.id === 'prove-it') {
          status = 'failed';
        } else if (def.id === 'live-ui') {
          status = 'failed';
        } else {
          status = 'done';
        }
      } else if (parent.status === 'active') {
        if (explicitVerifyGate && explicitVerifyGate.status === 'done') {
          status = def.id === 'blast-radius' ? 'active' : 'pending';
        } else {
          status = def.id === 'verify-gate' ? 'active' : 'pending';
        }
      }
    } else if (def.parentRole === 'reviewer') {
      status = parent.status;
    }

    const isPending = status === 'pending';
    const maxContextTokens = (isPending || def.zeroToken) ? 0 : parent.maxContextTokens;
    const totalDurationSec = (isPending || def.zeroToken) ? 0 : parent.totalDurationSec;
    const smartZoneLimit = parent.smartZoneLimit || fallbackLimit;
    const smartZoneStatus = computeSmartZoneStatus(maxContextTokens, smartZoneLimit);

    return {
      id: def.id,
      role: def.id,
      label: def.label,
      parentRole: def.parentRole,
      group: def.group,
      status,
      runs: isPending ? 0 : parent.runs,
      totalDurationSec,
      maxContextTokens,
      smartZoneLimit,
      smartZoneStatus,
      lastVerdict: isPending ? '' : parent.lastVerdict,
      lastMessage: isPending ? '' : parent.lastMessage,
      lastTs: isPending ? '' : parent.lastTs,
    };
  };

  const detailedNodes = [];
  const pushMacroNode = (role) => {
    const st = statsMap.get(role) || createEmptyStat(role);
    detailedNodes.push({ id: role, label: role, parentRole: '', group: '', ...st });
  };

  pushMacroNode('orchestrator');
  if (hasExplorer) {
    pushMacroNode('explorer');
  }
  pushMacroNode('implementer');
  for (const def of DETAILED_SUB_STAGE_DEFS) {
    detailedNodes.push(deriveSubNode(def));
  }
  if (hasUiPolisher) {
    pushMacroNode('ui-polisher');
  }
  pushMacroNode('merger');
  if (hasSecurity) {
    pushMacroNode('security-auditor');
  }
  if (hasWebPerf) {
    pushMacroNode('web-performance-auditor');
  }

  const detailedNodeMap = new Map(detailedNodes.map((n) => [n.id, n]));
  const implNode = detailedNodeMap.get('implementer');
  const vgNode = detailedNodeMap.get('verify-gate');
  const brNode = detailedNodeMap.get('blast-radius');
  const uiNode = detailedNodeMap.get('live-ui');
  const proveNode = detailedNodeMap.get('prove-it');
  const revSpecNode = detailedNodeMap.get('rev-spec');
  const revArchNode = detailedNodeMap.get('rev-arch');
  const mergerNode = detailedNodeMap.get('merger');

  const detailedEdges = [];
  if (hasExplorer) {
    const oeCount = edgeCounts.get('orchestrator->explorer') || (detailedNodeMap.get('explorer').status !== 'pending' ? 1 : 0);
    const eiCount = edgeCounts.get('explorer->implementer') || (implNode.status !== 'pending' ? 1 : 0);
    detailedEdges.push({
      from: 'orchestrator',
      to: 'explorer',
      isCycle: false,
      label: '',
      count: oeCount,
      active: oeCount > 0 && detailedNodeMap.get('explorer').status === 'active',
    });
    detailedEdges.push({
      from: 'explorer',
      to: 'implementer',
      isCycle: false,
      label: '',
      count: eiCount,
      active: eiCount > 0 && implNode.status === 'active',
    });
  } else {
    const oiCount = edgeCounts.get('orchestrator->implementer') || (implNode.status !== 'pending' ? 1 : 0);
    detailedEdges.push({
      from: 'orchestrator',
      to: 'implementer',
      isCycle: false,
      label: '',
      count: oiCount,
      active: oiCount > 0 && implNode.status === 'active',
    });
  }

  const implToVgCount = subEdgeCounts.get('implementer->verify-gate')
    || edgeCounts.get('implementer->tester')
    || (vgNode.status !== 'pending' ? 1 : 0);
  detailedEdges.push({
    from: 'implementer',
    to: 'verify-gate',
    isCycle: false,
    label: '',
    count: implToVgCount,
    active: implToVgCount > 0 && vgNode.status === 'active',
  });

  const vgToBrCount = subEdgeCounts.get('verify-gate->blast-radius')
    || subEdgeCounts.get('verify-gate->tester')
    || (brNode.status !== 'pending' ? 1 : 0);
  detailedEdges.push({
    from: 'verify-gate',
    to: 'blast-radius',
    isCycle: false,
    label: '',
    count: vgToBrCount,
    active: vgToBrCount > 0 && brNode.status === 'active',
  });

  const brToUiCount = subEdgeCounts.get('blast-radius->live-ui')
    || (uiNode.status !== 'pending' ? 1 : 0);
  detailedEdges.push({
    from: 'blast-radius',
    to: 'live-ui',
    isCycle: false,
    label: '',
    count: brToUiCount,
    active: brToUiCount > 0 && uiNode.status === 'active',
  });

  const failToProveCount = subEdgeCounts.get('live-ui->prove-it')
    || subEdgeCounts.get('verify-gate->prove-it')
    || (proveNode.status === 'failed' ? Math.max(1, testerRetryCount) : 0);
  detailedEdges.push({
    from: 'live-ui',
    to: 'prove-it',
    isCycle: false,
    isFailureBranch: true,
    label: 'fail',
    count: failToProveCount,
    active: proveNode.status === 'failed',
  });

  const proveRetryCount = testerRetryCount || (proveNode.status === 'failed' ? 1 : 0);
  detailedEdges.push({
    from: 'prove-it',
    to: 'implementer',
    isCycle: true,
    label: 'retry',
    count: proveRetryCount,
    active: proveNode.status === 'failed' || lastEdgeKey === 'tester->implementer',
  });

  const vgFailCount = subEdgeCounts.get('verify-gate->implementer') || 0;
  if (vgFailCount > 0 || vgNode.status === 'failed') {
    detailedEdges.push({
      from: 'verify-gate',
      to: 'implementer',
      isCycle: true,
      label: 'gate failed',
      count: Math.max(1, vgFailCount),
      active: vgNode.status === 'failed',
    });
  }

  const liveUiToMergerCount = edgeCounts.get('tester->merger')
    || (mergerNode.status !== 'pending' && uiNode.status === 'done' ? 1 : 0);
  detailedEdges.push({
    from: 'live-ui',
    to: 'merger',
    isCycle: false,
    label: '',
    count: liveUiToMergerCount,
    active: liveUiToMergerCount > 0 && mergerNode.status === 'active',
  });

  if (hasUiPolisher) {
    const polisherNode = detailedNodeMap.get('ui-polisher');
    const vgToPolisherCount = subEdgeCounts.get('verify-gate->ui-polisher')
      || edgeCounts.get('implementer->ui-polisher')
      || (polisherNode.status !== 'pending' ? 1 : 0);
    detailedEdges.push({
      from: 'verify-gate',
      to: 'ui-polisher',
      isCycle: false,
      label: '',
      count: vgToPolisherCount,
      active: vgToPolisherCount > 0 && polisherNode.status === 'active',
    });
    const polisherToMergerCount = edgeCounts.get('ui-polisher->merger')
      || (mergerNode.status !== 'pending' && polisherNode.status === 'done' ? 1 : 0);
    detailedEdges.push({
      from: 'ui-polisher',
      to: 'merger',
      isCycle: false,
      label: '',
      count: polisherToMergerCount,
      active: polisherToMergerCount > 0 && mergerNode.status === 'active',
    });
    detailedEdges.push({
      from: 'ui-polisher',
      to: 'implementer',
      isCycle: true,
      label: 'polish required',
      count: polisherRetryCount,
      active: lastEdgeKey === 'ui-polisher->implementer' || (polisherRetryCount > 0 && implNode.status === 'active'),
    });
  }

  const vgToRevCount = subEdgeCounts.get('verify-gate->reviewer')
    || edgeCounts.get('implementer->reviewer')
    || ((revSpecNode.status !== 'pending' || revArchNode.status !== 'pending') ? 1 : 0);
  detailedEdges.push({
    from: 'verify-gate',
    to: 'rev-spec',
    isCycle: false,
    label: '',
    count: vgToRevCount,
    active: vgToRevCount > 0 && revSpecNode.status === 'active',
  });
  detailedEdges.push({
    from: 'verify-gate',
    to: 'rev-arch',
    isCycle: false,
    label: '',
    count: vgToRevCount,
    active: vgToRevCount > 0 && revArchNode.status === 'active',
  });

  const revToMergerCount = edgeCounts.get('reviewer->merger')
    || (mergerNode.status !== 'pending' && (revSpecNode.status === 'done' || revArchNode.status === 'done') ? 1 : 0);
  detailedEdges.push({
    from: 'rev-spec',
    to: 'merger',
    isCycle: false,
    label: '',
    count: revToMergerCount,
    active: revToMergerCount > 0 && mergerNode.status === 'active',
  });
  detailedEdges.push({
    from: 'rev-arch',
    to: 'merger',
    isCycle: false,
    label: '',
    count: revToMergerCount,
    active: revToMergerCount > 0 && mergerNode.status === 'active',
  });

  detailedEdges.push({
    from: 'rev-spec',
    to: 'implementer',
    isCycle: true,
    label: 'changes requested',
    count: reviewerRetryCount,
    active: lastEdgeKey === 'reviewer->implementer' || (reviewerRetryCount > 0 && implNode.status === 'active'),
  });

  if (hasSecurity) {
    const secCount = edgeCounts.get('reviewer->security-auditor') || 1;
    detailedEdges.push({
      from: 'rev-arch',
      to: 'security-auditor',
      isCycle: false,
      label: '',
      count: secCount,
      active: detailedNodeMap.get('security-auditor').status === 'active',
    });
    detailedEdges.push({
      from: 'security-auditor',
      to: 'merger',
      isCycle: false,
      label: '',
      count: edgeCounts.get('security-auditor->merger') || (mergerNode.status !== 'pending' ? 1 : 0),
      active: false,
    });
  }
  if (hasWebPerf) {
    const perfCount = edgeCounts.get('reviewer->web-performance-auditor') || 1;
    detailedEdges.push({
      from: 'rev-arch',
      to: 'web-performance-auditor',
      isCycle: false,
      label: '',
      count: perfCount,
      active: detailedNodeMap.get('web-performance-auditor').status === 'active',
    });
    detailedEdges.push({
      from: 'web-performance-auditor',
      to: 'merger',
      isCycle: false,
      label: '',
      count: edgeCounts.get('web-performance-auditor->merger') || (mergerNode.status !== 'pending' ? 1 : 0),
      active: false,
    });
  }

  return {
    agentStats,
    agentGraph: {
      nodes: graphNodes,
      edges: graphEdges,
      detailed: {
        nodes: detailedNodes,
        edges: detailedEdges,
      },
    },
  };
}

function buildSpecGroups(nodes) {
  const groups = new Map();
  for (const node of nodes) {
    const id = node.specGroup || 'standalone';
    if (!groups.has(id)) {
      groups.set(id, {
        id,
        label: id === 'standalone' ? 'Standalone' : id,
        count: 0,
        doneCount: 0,
      });
    }
    const entry = groups.get(id);
    entry.count += 1;
    if (isCompletedStatus(node.effectiveStatus)) {
      entry.doneCount += 1;
    }
  }

  const sorted = Array.from(groups.values()).sort((a, b) => {
    if (a.id === 'standalone' && b.id !== 'standalone') return 1;
    if (b.id === 'standalone' && a.id !== 'standalone') return -1;
    if (b.count !== a.count) return b.count - a.count;
    return a.id.localeCompare(b.id);
  });

  let paletteIdx = 0;
  return sorted.map((group) => {
    if (group.id === 'standalone') {
      return { ...group, color: STANDALONE_TOPIC_COLOR };
    }
    const color = TOPIC_PALETTE[paletteIdx % TOPIC_PALETTE.length];
    paletteIdx += 1;
    return { ...group, color };
  });
}

function buildDashboardState(repoRoot, requestedSource = 'current') {
  const workflowRaw = readJsonSafe(path.join(repoRoot, '.agents', 'workflow.json')) || {};
  const project = readWorkflowConfig(repoRoot, workflowRaw);
  const runtimeMap = readRuntimeTelemetry(repoRoot);
  const agents = readAgents(repoRoot, workflowRaw, runtimeMap);
  const worktrees = readWorktrees(repoRoot, project.worktreesDir, project.branchPrefix);
  const sources = enumerateGraphSources(repoRoot, worktrees.gitList);
  const activeSourceObj = sources.find((s) => s.id === requestedSource) || sources[0];

  let tickets = [];
  if (activeSourceObj.kind === 'worktree') {
    tickets = readTickets(activeSourceObj.path, project.ticketsDir);
  } else if (activeSourceObj.kind === 'branch') {
    tickets = readTicketsFromBranch(repoRoot, activeSourceObj.branch, project.ticketsDir);
  } else {
    tickets = readTickets(repoRoot, project.ticketsDir);
  }

  const analysis = analyzeDag(tickets, worktrees.byTicket, runtimeMap, project.smartZoneLimitTokens);
  const commitsByTicket = readTicketCommits(repoRoot, tickets, project.ticketsDir);
  const specs = buildSpecGroups(analysis.nodes);
  const specColorById = new Map();
  for (const spec of specs) {
    specColorById.set(spec.id, spec.color);
  }

  const nodeColorById = new Map();
  const nodes = analysis.nodes.map((node) => {
    const localEvidence = readLocalEvidence(repoRoot, node.id);
    const commits = commitsByTicket.get(node.id) || [];
    const topicColor = specColorById.get(node.specGroup || 'standalone') || STANDALONE_TOPIC_COLOR;
    nodeColorById.set(node.id, topicColor);
    const events = readTicketEvents(repoRoot, node.id, node.runtime, commits, project.smartZoneLimitTokens);
    const { agentStats, agentGraph } = buildTicketAgentAnalytics(events, node, project.smartZoneLimitTokens);
    return {
      ...node,
      topicColor,
      events,
      agentStats,
      agentGraph,
      evidence: {
        commits,
        proof: localEvidence.proof,
        screenshots: localEvidence.screenshots,
      },
    };
  });

  const edges = analysis.edges.map((edge) => ({
    ...edge,
    topicColor: nodeColorById.get(edge.from) || STANDALONE_TOPIC_COLOR,
  }));

  return {
    generatedAt: new Date().toISOString(),
    repoRoot,
    activeSource: activeSourceObj.id,
    sources,
    specs,
    project,
    metrics: analysis.metrics,
    dag: analysis.dag,
    nodes,
    edges,
    worktrees: worktrees.list,
    agents,
  };
}

function renderDashboardHtml() {
  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Agents Workflow — Control Room</title>
  <style>
    :root {
      --bg-frame: #111113;
      --bg-canvas: #121214;
      --bg-panel: #18181a;
      --bg-card: #1e1e21;
      --bg-card-hover: #252529;
      --bg-input: #141416;
      --bg-toolbar: #1b1b1e;
      --border-panel: #29292d;
      --border-canvas: #26262a;
      --border-card: #2c2c31;
      --border-hover: #3c3c42;
      --border-subtle: #232327;
      --accent: #a3d5f5;
      --accent-ink: #111214;
      --text-primary: #f2f2f4;
      --text-secondary: #8b8b94;
      --text-tertiary: #5d5d66;
      --syn-lilac: #b79cf7;
      --syn-amber: #e5a972;
      --syn-mint: #7ec8a0;
      --syn-rose: #e27878;
      --st-done: #7ec8a0;
      --st-progress: #a3d5f5;
      --st-review: #b79cf7;
      --st-ready: #d4d4dc;
      --st-blocked: #6f6f78;
      --st-failed: #e27878;
      --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
      --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
    }
    * { box-sizing: border-box; }
    html, body {
      margin: 0;
      padding: 0;
      height: 100%;
      background: var(--bg-frame);
      color: var(--text-primary);
      font-family: var(--sans);
      font-size: 13px;
      overflow: hidden;
      -webkit-font-smoothing: antialiased;
    }
    ::-webkit-scrollbar { width: 6px; height: 6px; }
    ::-webkit-scrollbar-track { background: transparent; }
    ::-webkit-scrollbar-thumb { background: #2c2c32; border-radius: 99px; }
    ::-webkit-scrollbar-thumb:hover { background: #3e3e46; }

    .studio {
      display: flex;
      gap: 0;
      padding: 12px;
      height: 100vh;
      width: 100vw;
      background: var(--bg-frame);
    }

    .main-col {
      flex: 1 1 auto;
      display: flex;
      flex-direction: column;
      gap: 0;
      min-width: 0;
      min-height: 0;
    }

    .canvas-shell {
      position: relative;
      flex: 1 1 auto;
      min-width: 0;
      min-height: 220px;
      box-sizing: border-box;
      container-type: inline-size;
      background-color: var(--bg-canvas);
      background-image: radial-gradient(#222227 1px, transparent 1px);
      background-size: 24px 24px;
      border: 1px solid var(--border-canvas);
      border-radius: 16px;
      overflow: hidden;
      user-select: none;
    }

    .splitter {
      position: relative;
      flex-shrink: 0;
      user-select: none;
      touch-action: none;
      display: flex;
      align-items: center;
      justify-content: center;
    }
    .splitter-h {
      height: 12px;
      width: 100%;
      cursor: ns-resize;
    }
    .splitter-h::after {
      content: '';
      width: 44px;
      height: 2px;
      border-radius: 99px;
      background: #29292f;
      transition: background 120ms ease, width 120ms ease;
    }
    .splitter-h:hover::after,
    .splitter-h.dragging::after {
      background: var(--accent);
      width: 72px;
    }
    .splitter-v {
      width: 12px;
      height: 100%;
      cursor: ew-resize;
    }
    .splitter-v::after {
      content: '';
      height: 44px;
      width: 2px;
      border-radius: 99px;
      background: #29292f;
      transition: background 120ms ease, height 120ms ease;
    }
    .splitter-v:hover::after,
    .splitter-v.dragging::after {
      background: var(--accent);
      height: 72px;
    }
    body.resizing-h,
    body.resizing-h * {
      cursor: ns-resize !important;
      user-select: none !important;
    }
    body.resizing-v,
    body.resizing-v * {
      cursor: ew-resize !important;
      user-select: none !important;
    }

    .canvas-viewport {
      position: absolute;
      inset: 0;
      cursor: grab;
    }
    .canvas-viewport.dragging { cursor: grabbing; }

    svg.dag-svg {
      display: block;
      width: 100%;
      height: 100%;
    }

    .canvas-top-bar {
      position: absolute;
      top: 10px;
      left: 10px;
      right: 10px;
      z-index: 20;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      flex-wrap: nowrap;
      pointer-events: none;
    }

    .toolbar-left {
      display: flex;
      align-items: center;
      gap: 6px;
      min-width: 0;
      flex: 0 1 auto;
      pointer-events: none;
    }
    .toolbar-left > * { pointer-events: auto; }

    .pill-bar {
      display: inline-flex;
      align-items: center;
      gap: 2px;
      height: 34px;
      padding: 3px;
      background: var(--bg-toolbar);
      border: 1px solid #2d2d31;
      border-radius: 10px;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
      flex-shrink: 0;
    }

    .toolbar-right {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-shrink: 0;
      pointer-events: none;
    }
    .toolbar-right > * { pointer-events: auto; }

    .toolbar-right-tools,
    .toolbar-right-status {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      flex-shrink: 0;
    }

    .canvas-zoom-pill {
      position: absolute;
      right: 10px;
      bottom: 10px;
      z-index: 16;
      background: rgba(27, 27, 30, 0.94);
      pointer-events: auto;
    }

    .icon-btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 26px;
      height: 26px;
      border: 1px solid transparent;
      border-radius: 7px;
      background: transparent;
      color: var(--text-secondary);
      cursor: pointer;
      padding: 0;
      transition: background 120ms ease, color 120ms ease, border-color 120ms ease;
    }
    .icon-btn:hover {
      background: var(--bg-card-hover);
      color: var(--text-primary);
    }
    .icon-btn.active {
      background: rgba(163, 213, 245, 0.14);
      color: var(--accent);
      border-color: rgba(163, 213, 245, 0.35);
    }

    .pill-sep {
      width: 1px;
      height: 16px;
      background: #2b2b30;
      margin: 0 2px;
    }

    .search-wrap {
      position: relative;
      display: inline-flex;
      align-items: center;
      flex-shrink: 0;
    }
    .search-box {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      height: 34px;
      padding: 0 9px;
      background: var(--bg-toolbar);
      border: 1px solid #2d2d31;
      border-radius: 10px;
      color: var(--text-secondary);
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
      transition: border-color 120ms ease, box-shadow 120ms ease, width 160ms ease, padding 160ms ease;
    }
    .search-box svg {
      flex-shrink: 0;
    }
    .search-box:focus-within {
      border-color: rgba(163, 213, 245, 0.55);
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45), 0 0 0 2px rgba(163, 213, 245, 0.12);
    }
    .search-input {
      background: transparent;
      border: none;
      outline: none;
      color: var(--text-primary);
      font-family: var(--sans);
      font-size: 12px;
      width: 144px;
    }
    .search-input::placeholder {
      color: var(--text-tertiary);
    }
    .search-kbd {
      font-family: var(--mono);
      font-size: 10px;
      color: var(--text-secondary);
      background: #242429;
      border: 1px solid #34343b;
      border-radius: 5px;
      padding: 1px 5px;
      line-height: 1.4;
      flex-shrink: 0;
    }
    .search-popover {
      position: absolute;
      top: calc(100% + 6px);
      right: 0;
      left: auto;
      width: 320px;
      max-height: 320px;
      overflow-y: auto;
      background: #1a1a1e;
      border: 1px solid #323238;
      border-radius: 12px;
      box-shadow: 0 16px 40px rgba(0, 0, 0, 0.55);
      padding: 6px;
      display: none;
      z-index: 46;
    }
    .search-popover.open {
      display: block;
    }
    .search-item {
      display: flex;
      align-items: center;
      gap: 8px;
      width: 100%;
      padding: 7px 9px;
      border: 1px solid transparent;
      border-radius: 8px;
      background: transparent;
      color: var(--text-primary);
      text-align: left;
      cursor: pointer;
      font-family: var(--sans);
      transition: background 100ms ease, border-color 100ms ease;
    }
    .search-item:hover,
    .search-item.active {
      background: #242429;
      border-color: #34343c;
    }
    .search-dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      flex-shrink: 0;
    }
    .search-item-main {
      flex: 1 1 auto;
      min-width: 0;
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .search-item-top {
      display: flex;
      align-items: center;
      gap: 6px;
      min-width: 0;
    }
    .search-item-id {
      font-family: var(--mono);
      font-size: 11px;
      font-weight: 600;
      color: var(--text-primary);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .search-item-title {
      font-size: 11px;
      color: var(--text-secondary);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .search-item-meta {
      display: flex;
      flex-direction: column;
      align-items: flex-end;
      gap: 2px;
      flex-shrink: 0;
    }
    .search-item-status {
      font-family: var(--mono);
      font-size: 9.5px;
      padding: 1px 5px;
      border-radius: 4px;
      background: #25252b;
      color: var(--text-secondary);
    }
    .search-item-topic {
      font-size: 9.5px;
      color: var(--text-tertiary);
      max-width: 82px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .search-empty {
      padding: 14px 10px;
      text-align: center;
      color: var(--text-tertiary);
      font-size: 12px;
    }

    .source-pill {
      position: relative;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 0 8px 0 9px;
      height: 34px;
      background: var(--bg-toolbar);
      border: 1px solid #2d2d31;
      border-radius: 10px;
      color: var(--text-secondary);
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
      white-space: nowrap;
      flex: 0 1 auto;
      min-width: 0;
      max-width: 210px;
    }
    .source-pill > svg:first-child {
      flex-shrink: 0;
    }
    .source-pill:hover {
      border-color: var(--border-hover);
    }
    .source-select,
    #sourceSelect,
    #specSelect {
      background: transparent;
      border: none;
      color: var(--text-primary);
      font-family: var(--sans);
      font-size: 12px;
      font-weight: 500;
      padding: 0 6px 0 0;
      cursor: pointer;
      outline: none;
      min-width: 0;
      max-width: 100%;
      flex: 1 1 auto;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .source-select option {
      background: var(--bg-panel);
      color: var(--text-primary);
    }

    .live-pill {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      height: 26px;
      padding: 0 10px;
      margin-left: 2px;
      border-radius: 7px;
      background: var(--accent);
      color: var(--accent-ink);
      font-size: 11.5px;
      font-weight: 600;
      letter-spacing: -0.01em;
      white-space: nowrap;
      border: none;
      cursor: pointer;
      transition: filter 120ms ease;
    }
    .live-pill:hover { filter: brightness(1.06); }
    .live-pill.paused {
      background: #2a2a30;
      color: var(--text-primary);
    }
    .live-pill.offline {
      background: rgba(226, 120, 120, 0.2);
      color: var(--syn-rose);
      border: 1px solid rgba(226, 120, 120, 0.35);
    }
    .live-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: var(--accent-ink);
    }
    .live-pill.paused .live-dot { background: var(--text-secondary); }
    .live-pill.offline .live-dot { background: var(--syn-rose); }

    .topic-legend-bar {
      position: absolute;
      bottom: 10px;
      left: 10px;
      right: 112px;
      z-index: 15;
      display: flex;
      flex-wrap: nowrap;
      align-items: center;
      justify-content: flex-start;
      gap: 6px;
      pointer-events: none;
    }
    .topic-legend-pills {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 4px 6px;
      background: rgba(27, 27, 30, 0.94);
      border: 1px solid #2d2d31;
      border-radius: 12px;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
      pointer-events: auto;
      flex: 0 1 auto;
      min-width: 0;
      max-width: 100%;
      overflow: hidden;
    }
    .topic-chip {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      height: 24px;
      padding: 0 8px;
      border-radius: 7px;
      border: 1px solid transparent;
      background: transparent;
      color: var(--text-secondary);
      font-family: var(--sans);
      font-size: 11px;
      font-weight: 500;
      white-space: nowrap;
      min-width: 0;
      flex-shrink: 0;
      cursor: pointer;
      transition: background 120ms ease, color 120ms ease, border-color 120ms ease;
    }
    .topic-chip:hover {
      background: #25252a;
      color: var(--text-primary);
    }
    .topic-chip:focus-visible {
      outline: 2px solid var(--accent-soft);
      outline-offset: -1px;
    }
    .topic-chip.active {
      background: #26262c;
      color: var(--text-primary);
      border-color: #3f3f48;
    }
    .topic-chip-label {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      max-width: 132px;
    }
    .topic-chip-dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      flex-shrink: 0;
    }
    .topic-chip-count {
      font-family: var(--mono);
      font-size: 10px;
      font-variant-numeric: tabular-nums;
      color: var(--text-tertiary);
    }
    .topic-chip.active .topic-chip-count {
      color: var(--text-secondary);
    }
    .topic-more-btn {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      height: 24px;
      padding: 0 8px;
      border-radius: 7px;
      border: 1px solid #32323a;
      background: #222227;
      color: var(--text-secondary);
      font-family: var(--mono);
      font-size: 10.5px;
      font-weight: 500;
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
      flex-shrink: 0;
      cursor: pointer;
      transition: background 120ms ease, color 120ms ease, border-color 120ms ease;
    }
    .topic-more-btn:hover,
    .topic-more-btn.active {
      background: #2b2b33;
      color: var(--text-primary);
      border-color: #464652;
    }
    .topic-more-btn:focus-visible {
      outline: 2px solid var(--accent-soft);
      outline-offset: -1px;
    }
    .topics-popover {
      position: absolute;
      bottom: 48px;
      left: 10px;
      width: 280px;
      max-width: calc(100% - 20px);
      max-height: 280px;
      display: none;
      flex-direction: column;
      background: #1a1a1e;
      border: 1px solid #323238;
      border-radius: 12px;
      box-shadow: 0 16px 40px rgba(0, 0, 0, 0.55);
      padding: 6px;
      z-index: 45;
      overflow: hidden;
    }
    .topics-popover.open {
      display: flex;
    }
    .topics-popover-search {
      padding: 2px 2px 6px;
      border-bottom: 1px solid #27272e;
      margin-bottom: 4px;
      flex-shrink: 0;
    }
    .topics-popover-filter {
      width: 100%;
      height: 28px;
      padding: 0 9px;
      border-radius: 7px;
      border: 1px solid #2e2e36;
      background: #141417;
      color: var(--text-primary);
      font-family: var(--sans);
      font-size: 11.5px;
      outline: none;
      transition: border-color 120ms ease, background 120ms ease;
    }
    .topics-popover-filter::placeholder {
      color: var(--text-tertiary);
    }
    .topics-popover-filter:focus {
      border-color: #4a4a56;
      background: #17171b;
    }
    .topics-popover-list {
      flex: 1 1 auto;
      min-height: 0;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .topics-popover-item {
      display: flex;
      align-items: center;
      gap: 8px;
      width: 100%;
      padding: 6px 8px;
      border: 1px solid transparent;
      border-radius: 8px;
      background: transparent;
      color: var(--text-secondary);
      font-family: var(--sans);
      font-size: 11.5px;
      font-weight: 500;
      text-align: left;
      cursor: pointer;
      transition: background 100ms ease, color 100ms ease, border-color 100ms ease;
    }
    .topics-popover-item:hover {
      background: #242429;
      color: var(--text-primary);
    }
    .topics-popover-item:focus-visible {
      outline: 2px solid var(--accent-soft);
      outline-offset: -1px;
    }
    .topics-popover-item.active {
      background: #26262d;
      color: var(--text-primary);
      border-color: #3f3f48;
    }
    .topics-popover-dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      flex-shrink: 0;
    }
    .topics-popover-name {
      flex: 1 1 auto;
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .topics-popover-badge {
      font-family: var(--mono);
      font-size: 10px;
      font-variant-numeric: tabular-nums;
      padding: 1px 6px;
      border-radius: 5px;
      background: #232329;
      border: 1px solid #2e2e36;
      color: var(--text-secondary);
      flex-shrink: 0;
    }
    .topics-popover-item.active .topics-popover-badge {
      background: #2c2c34;
      border-color: #42424d;
      color: var(--text-primary);
    }
    .topics-popover-empty {
      padding: 12px 8px;
      text-align: center;
      font-size: 11px;
      color: var(--text-tertiary);
    }

    .status-summary-pill {
      display: inline-flex;
      align-items: center;
      flex-wrap: nowrap;
      gap: 4px 9px;
      min-height: 22px;
      padding: 2px 9px;
      background: var(--bg-card);
      border: 1px solid var(--border-card);
      border-radius: 99px;
      font-family: var(--mono);
      font-size: 10.5px;
      color: var(--text-secondary);
      white-space: nowrap;
      flex-shrink: 0;
      max-width: 100%;
      overflow-x: auto;
      scrollbar-width: none;
    }
    .status-summary-pill::-webkit-scrollbar { display: none; }
    .status-stat {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      white-space: nowrap;
    }
    .status-stat-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
    }

    .edge-path {
      fill: none;
      stroke-width: 1.5;
      transition: stroke-opacity 140ms ease, stroke-width 140ms ease;
    }
    .edge-path.accent {
      stroke-width: 2.2;
    }
    .edge-path.dimmed {
      stroke-opacity: 0.09 !important;
    }
    .edge-pill-group.dimmed { opacity: 0.14; }
    .node-group { cursor: pointer; transition: opacity 140ms ease; }
    .node-group.dimmed { opacity: 0.18; }
    .node-title {
      fill: var(--text-primary);
      font-family: var(--sans);
      font-size: 12px;
      font-weight: 500;
      letter-spacing: -0.01em;
    }
    .node-sub {
      fill: var(--text-secondary);
      font-family: var(--mono);
      font-size: 10px;
    }
    .dag-svg.zoom-compact .node-sub { display: none; }
    .dag-svg.zoom-compact .node-title { font-size: 11px; }

    @keyframes pulseRing {
      0%, 100% { stroke-opacity: 0.45; }
      50% { stroke-opacity: 0.14; }
    }
    .pulse-ring {
      animation: pulseRing 2.2s ease-in-out infinite;
    }

    .analytics-dock {
      flex: 0 0 184px;
      min-height: 124px;
      max-height: 216px;
      box-sizing: border-box;
      container-type: inline-size;
      background: var(--bg-panel);
      border: 1px solid var(--border-panel);
      border-radius: 16px;
      padding: 9px 12px;
      display: flex;
      flex-direction: column;
      justify-content: flex-start;
      gap: 7px;
      overflow: hidden;
    }
    .analytics-dock.is-compact {
      padding: 6px 10px;
      gap: 5px;
    }
    .analytics-dock.is-compact .kpi-row {
      gap: 5px;
    }
    .analytics-dock.is-compact .kpi-tile {
      padding: 4px 8px;
      gap: 1px;
    }
    .analytics-dock.is-compact .kpi-val {
      font-size: 12.5px;
    }
    .analytics-dock.is-compact .proc-strip {
      min-height: 26px;
    }
    .analytics-dock.is-compact .proc-idle-bar,
    .analytics-dock.is-compact .proc-pill {
      min-height: 26px;
      height: 26px;
      padding: 0 10px;
    }
    .analytics-dock.is-expanded {
      padding: 11px 14px;
      gap: 9px;
    }
    .analytics-dock.is-expanded .kpi-row {
      gap: 9px;
    }
    .analytics-dock.is-expanded .kpi-tile {
      padding: 8px 12px;
      gap: 3px;
    }
    .analytics-dock.is-expanded .kpi-label {
      font-size: 10.5px;
    }
    .analytics-dock.is-expanded .kpi-val {
      font-size: 14.5px;
    }
    .analytics-dock.is-expanded .proc-idle-bar,
    .analytics-dock.is-expanded .proc-pill {
      min-height: 34px;
      padding: 6px 11px;
    }
    .analytics-dock > * {
      flex-shrink: 0;
      min-width: 0;
    }

    .dock-header {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 6px 10px;
      flex: 0.4 0 auto;
      min-height: 26px;
      max-height: 36px;
    }
    .dock-header-left {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 5px 8px;
      min-width: 0;
      flex: 1 1 auto;
    }
    .dock-header-right {
      display: inline-flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 6px;
      min-width: 0;
      max-width: 100%;
      flex-shrink: 0;
    }
    .dock-title {
      font-size: 12px;
      font-weight: 600;
      color: var(--text-primary);
      letter-spacing: -0.01em;
      white-space: nowrap;
      flex-shrink: 0;
    }
    .project-pill {
      font-family: var(--mono);
      font-size: 10.5px;
      color: var(--accent);
      background: rgba(163, 213, 245, 0.1);
      border: 1px solid rgba(163, 213, 245, 0.24);
      border-radius: 6px;
      padding: 1px 7px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      max-width: 210px;
      flex-shrink: 0;
    }
    .stack-pills {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 4px 5px;
      min-width: 0;
    }
    .stack-pill {
      font-family: var(--mono);
      font-size: 10px;
      color: var(--text-secondary);
      background: var(--bg-card);
      border: 1px solid var(--border-card);
      border-radius: 6px;
      padding: 1px 6px;
      white-space: nowrap;
      flex-shrink: 0;
    }
    .active-proc-badge {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-family: var(--mono);
      font-size: 10.5px;
      color: var(--text-secondary);
      background: var(--bg-card);
      border: 1px solid var(--border-card);
      border-radius: 99px;
      padding: 2px 9px;
      white-space: nowrap;
      flex-shrink: 0;
    }
    .active-proc-badge.busy {
      color: var(--accent);
      border-color: rgba(163, 213, 245, 0.35);
      background: rgba(163, 213, 245, 0.1);
    }
    .active-proc-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: var(--text-tertiary);
    }
    .active-proc-badge.busy .active-proc-dot {
      background: var(--accent);
    }

    .kpi-row {
      display: grid;
      grid-template-columns: repeat(6, minmax(0, 1fr));
      gap: 8px;
      flex: 2 1 auto;
      min-height: 54px;
      max-height: 92px;
      align-items: stretch;
      align-content: stretch;
    }
    @media (max-width: 1060px) {
      .kpi-row {
        grid-template-columns: repeat(3, minmax(0, 1fr));
        max-height: none;
      }
    }
    .kpi-tile {
      background: var(--bg-card);
      border: 1px solid var(--border-card);
      border-radius: 10px;
      padding: 6px 9px;
      height: 100%;
      display: flex;
      flex-direction: column;
      justify-content: center;
      gap: 2px;
      min-width: 0;
      transition: padding 160ms ease, gap 160ms ease;
    }
    .kpi-label {
      font-size: 10px;
      font-weight: 500;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--text-tertiary);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      transition: font-size 160ms ease;
    }
    .kpi-val-row {
      display: flex;
      align-items: center;
      gap: 6px;
      min-width: 0;
    }
    .kpi-val {
      font-family: var(--mono);
      font-size: 13.5px;
      font-weight: 600;
      font-variant-numeric: tabular-nums;
      color: var(--text-primary);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      transition: font-size 160ms ease;
    }
    @media (prefers-reduced-motion: reduce) {
      .kpi-tile,
      .kpi-label,
      .kpi-val,
      .proc-idle-bar,
      .proc-pill {
        transition: none;
      }
    }
    .kpi-val.accent { color: var(--accent); }
    .kpi-val.mint { color: var(--syn-mint); }
    .kpi-val.amber { color: var(--syn-amber); }
    .kpi-val.rose { color: var(--syn-rose); }
    .kpi-dots {
      display: inline-flex;
      align-items: center;
      gap: 3px;
      flex-shrink: 0;
    }
    .kpi-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
    }

    .proc-strip {
      display: flex;
      align-items: center;
      gap: 8px;
      flex: 0.8 0 auto;
      min-height: 28px;
      max-height: 44px;
      overflow-x: auto;
      scrollbar-width: none;
    }
    .proc-strip::-webkit-scrollbar { display: none; }
    .proc-idle-bar {
      display: flex;
      align-items: center;
      gap: 8px;
      width: 100%;
      min-height: 28px;
      padding: 4px 11px;
      border-radius: 9px;
      background: #141416;
      border: 1px solid var(--border-subtle);
      color: var(--text-secondary);
      font-family: var(--mono);
      font-size: 11px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      transition: min-height 160ms ease, padding 160ms ease;
    }
    .proc-idle-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: var(--syn-mint);
      flex-shrink: 0;
    }
    .proc-pill {
      display: inline-flex;
      align-items: center;
      gap: 7px;
      min-height: 28px;
      padding: 4px 10px;
      border-radius: 8px;
      background: rgba(163, 213, 245, 0.08);
      border: 1px solid rgba(163, 213, 245, 0.28);
      color: var(--text-primary);
      font-family: var(--mono);
      font-size: 11px;
      white-space: nowrap;
      max-width: 100%;
      overflow: hidden;
      text-overflow: ellipsis;
      box-sizing: border-box;
      cursor: pointer;
      flex: 0 1 auto;
      min-width: 0;
      transition: background 120ms ease, border-color 120ms ease, min-height 160ms ease, padding 160ms ease;
    }
    .proc-pill-text {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      min-width: 0;
    }
    .proc-pill:hover {
      background: rgba(163, 213, 245, 0.16);
      border-color: rgba(163, 213, 245, 0.5);
    }
    .proc-pill-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      flex-shrink: 0;
    }
    .proc-pill-phase {
      color: var(--accent);
    }
    .proc-pill-meta {
      color: var(--text-secondary);
    }

    .inspector-panel {
      flex: 0 0 42vw;
      width: 42vw;
      min-width: 360px;
      max-width: 65vw;
      height: 100%;
      background: var(--bg-panel);
      border: 1px solid var(--border-panel);
      border-radius: 16px;
      display: flex;
      flex-direction: column;
      min-height: 0;
      overflow: hidden;
    }

    .inspector-header {
      flex-shrink: 0;
      padding: 14px 14px 10px 14px;
      border-bottom: 1px solid var(--border-subtle);
      display: flex;
      flex-direction: column;
      gap: 8px;
      background: var(--bg-panel);
    }
    .inspector-top-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      min-width: 0;
    }
    .inspector-id-wrap {
      display: flex;
      align-items: center;
      gap: 7px;
      min-width: 0;
    }
    .inspector-topic-dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      flex-shrink: 0;
    }
    .inspector-id {
      font-family: var(--mono);
      font-size: 12.5px;
      font-weight: 600;
      color: var(--text-primary);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .inspector-badges {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      flex-shrink: 0;
    }
    .inspector-title {
      font-size: 12px;
      color: var(--text-secondary);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .mini-pill {
      display: inline-flex;
      align-items: center;
      height: 20px;
      padding: 0 7px;
      border-radius: 6px;
      font-family: var(--mono);
      font-size: 10px;
      font-weight: 600;
      letter-spacing: 0.02em;
      background: #232328;
      color: var(--text-secondary);
      border: 1px solid #303037;
      white-space: nowrap;
    }
    .mini-pill.afk { color: var(--accent); border-color: rgba(163, 213, 245, 0.28); background: rgba(163, 213, 245, 0.08); }
    .mini-pill.hitl { color: var(--syn-amber); border-color: rgba(229, 169, 114, 0.3); background: rgba(229, 169, 114, 0.09); }
    .mini-pill.done { color: var(--syn-mint); border-color: rgba(126, 200, 160, 0.3); background: rgba(126, 200, 160, 0.09); }
    .mini-pill.in-progress { color: var(--accent); border-color: rgba(163, 213, 245, 0.32); background: rgba(163, 213, 245, 0.1); }
    .mini-pill.in-review { color: var(--syn-lilac); border-color: rgba(183, 156, 247, 0.32); background: rgba(183, 156, 247, 0.1); }
    .mini-pill.failed { color: var(--syn-rose); border-color: rgba(226, 120, 120, 0.35); background: rgba(226, 120, 120, 0.1); }

    .seg-tabs {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 3px;
      padding: 3px;
      background: #131315;
      border: 1px solid var(--border-subtle);
      border-radius: 10px;
    }
    .seg-tab {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 5px;
      height: 26px;
      border: 1px solid transparent;
      border-radius: 7px;
      background: transparent;
      color: var(--text-secondary);
      font-family: var(--sans);
      font-size: 11.5px;
      font-weight: 500;
      cursor: pointer;
      transition: background 120ms ease, color 120ms ease, border-color 120ms ease;
    }
    .seg-tab:hover {
      color: var(--text-primary);
    }
    .seg-tab.active {
      background: #232328;
      color: var(--text-primary);
      border-color: #34343c;
    }
    .tab-badge {
      font-family: var(--mono);
      font-size: 9.5px;
      padding: 0 5px;
      height: 15px;
      line-height: 15px;
      border-radius: 99px;
      background: rgba(163, 213, 245, 0.14);
      color: var(--accent);
    }

    .inspector-body {
      flex: 1 1 auto;
      min-height: 0;
      min-width: 0;
      box-sizing: border-box;
      overflow-y: auto;
      overflow-x: hidden;
      padding: 12px 14px 16px 14px;
      display: flex;
      flex-direction: column;
    }
    .inspector-body > * {
      flex-shrink: 0;
      min-width: 0;
    }

    .muted-placeholder {
      color: var(--text-tertiary);
      font-size: 12px;
      padding: 20px 8px;
      text-align: center;
      line-height: 1.5;
    }

    .phase-stepper {
      display: flex;
      flex-wrap: nowrap;
      align-items: center;
      gap: 4px;
      margin-bottom: 12px;
      padding: 6px 8px;
      background: #141416;
      border: 1px solid var(--border-subtle);
      border-radius: 10px;
      overflow-x: auto;
      scrollbar-width: none;
    }
    .phase-stepper::-webkit-scrollbar { display: none; }
    .step-node {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      font-family: var(--mono);
      font-size: 10.5px;
      color: var(--text-tertiary);
      padding: 3px 7px;
      border-radius: 5px;
      white-space: nowrap;
      flex-shrink: 0;
      border: 1px solid transparent;
    }
    .step-node.done {
      color: var(--syn-mint);
      background: rgba(126, 200, 160, 0.08);
    }
    .step-node.active {
      color: var(--accent);
      background: rgba(163, 213, 245, 0.14);
      border-color: rgba(163, 213, 245, 0.35);
      font-weight: 600;
    }
    .step-node.failed {
      color: var(--syn-rose);
      background: rgba(226, 120, 120, 0.14);
      border-color: rgba(226, 120, 120, 0.35);
      font-weight: 600;
    }
    .step-arrow {
      color: #3a3a42;
      font-size: 10px;
      flex-shrink: 0;
    }

    .token-card {
      background: var(--bg-card);
      border: 1px solid var(--border-card);
      border-radius: 10px;
      padding: 9px 10px;
      margin-bottom: 12px;
    }
    .token-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      font-family: var(--mono);
      font-size: 10.5px;
      color: var(--text-secondary);
      margin-bottom: 6px;
    }
    .token-bar-track {
      height: 6px;
      border-radius: 99px;
      background: #141416;
      overflow: hidden;
    }
    .token-bar-fill {
      height: 100%;
      border-radius: 99px;
      transition: width 200ms ease;
    }

    .stream-timeline {
      position: relative;
      display: flex;
      flex-direction: column;
      gap: 10px;
      padding-left: 16px;
    }
    .stream-timeline::before {
      content: '';
      position: absolute;
      left: 5px;
      top: 8px;
      bottom: 8px;
      width: 1px;
      background: #2b2b32;
    }
    .stream-card {
      position: relative;
      background: var(--bg-card);
      border: 1px solid var(--border-card);
      border-radius: 10px;
      padding: 9px 10px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .stream-card::before {
      content: '';
      position: absolute;
      left: -14px;
      top: 13px;
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: var(--dot-color, #8b8b94);
      border: 2px solid var(--bg-panel);
    }
    .stream-card-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      flex-wrap: wrap;
    }
    .stream-head-left {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      min-width: 0;
    }
    .role-badge {
      font-family: var(--mono);
      font-size: 10px;
      font-weight: 600;
      padding: 1px 6px;
      border-radius: 5px;
      background: #26262c;
      color: var(--text-primary);
      border: 1px solid #35353d;
    }
    .role-badge.orchestrator { color: #d4d4dc; border-color: rgba(212, 212, 220, 0.25); background: rgba(212, 212, 220, 0.08); }
    .role-badge.explorer { color: #7cc4d4; border-color: rgba(124, 196, 212, 0.3); background: rgba(124, 196, 212, 0.09); }
    .role-badge.implementer { color: var(--accent); border-color: rgba(163, 213, 245, 0.3); background: rgba(163, 213, 245, 0.09); }
    .role-badge.tester { color: var(--syn-mint); border-color: rgba(126, 200, 160, 0.3); background: rgba(126, 200, 160, 0.09); }
    .role-badge.ui-polisher { color: #f0a8c8; border-color: rgba(240, 168, 200, 0.32); background: rgba(240, 168, 200, 0.1); }
    .role-badge.reviewer { color: var(--syn-lilac); border-color: rgba(183, 156, 247, 0.3); background: rgba(183, 156, 247, 0.09); }
    .role-badge.merger { color: var(--syn-amber); border-color: rgba(229, 169, 114, 0.3); background: rgba(229, 169, 114, 0.09); }
    .role-badge.security-auditor { color: #e288a8; border-color: rgba(226, 136, 168, 0.3); background: rgba(226, 136, 168, 0.09); }
    .role-badge.web-performance-auditor { color: #c9b87c; border-color: rgba(201, 184, 124, 0.3); background: rgba(201, 184, 124, 0.09); }
    .role-badge.commit { color: var(--syn-mint); border-color: rgba(126, 200, 160, 0.25); background: rgba(126, 200, 160, 0.07); }
    .role-badge.done { color: var(--syn-mint); border-color: rgba(126, 200, 160, 0.3); background: rgba(126, 200, 160, 0.09); }
    .role-badge.failed { color: var(--syn-rose); border-color: rgba(226, 120, 120, 0.35); background: rgba(226, 120, 120, 0.1); }
    .handoff-arrow {
      font-family: var(--mono);
      font-size: 10.5px;
      color: var(--text-tertiary);
      line-height: 1;
    }
    .stream-head-right {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      flex-wrap: wrap;
    }
    .worked-pill {
      font-family: var(--mono);
      font-size: 9.5px;
      color: var(--text-secondary);
      background: #141417;
      border: 1px solid #2b2b32;
      padding: 1px 6px;
      border-radius: 4px;
      white-space: nowrap;
    }
    .sz-pill {
      font-family: var(--mono);
      font-size: 9.5px;
      font-weight: 600;
      padding: 1px 6px;
      border-radius: 4px;
      white-space: nowrap;
      border: 1px solid #2e2e36;
      background: #17171b;
      color: var(--text-secondary);
    }
    .sz-pill.ok {
      color: var(--syn-mint);
      background: rgba(126, 200, 160, 0.1);
      border-color: rgba(126, 200, 160, 0.28);
    }
    .sz-pill.warn {
      color: var(--syn-amber);
      background: rgba(229, 169, 114, 0.12);
      border-color: rgba(229, 169, 114, 0.32);
    }
    .sz-pill.overflow {
      color: var(--syn-rose);
      background: rgba(226, 120, 120, 0.14);
      border-color: rgba(226, 120, 120, 0.38);
    }
    .agent-sz-strip {
      display: flex;
      flex-wrap: nowrap;
      align-items: center;
      gap: 6px;
      margin-bottom: 12px;
      padding: 6px 8px;
      background: #141416;
      border: 1px solid var(--border-subtle);
      border-radius: 10px;
      overflow-x: auto;
      scrollbar-width: none;
    }
    .agent-sz-strip::-webkit-scrollbar { display: none; }
    .agent-sz-pill {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 3px 8px;
      border-radius: 7px;
      font-family: var(--mono);
      font-size: 10px;
      font-weight: 500;
      background: #1b1b1f;
      color: var(--text-secondary);
      border: 1px solid #2d2d34;
      white-space: nowrap;
      flex-shrink: 0;
      cursor: pointer;
      transition: background 120ms ease, border-color 120ms ease, color 120ms ease, box-shadow 120ms ease;
    }
    .agent-sz-pill:hover {
      background: #232328;
      color: var(--text-primary);
    }
    .agent-sz-pill.ok {
      color: var(--syn-mint);
      border-color: rgba(126, 200, 160, 0.28);
      background: rgba(126, 200, 160, 0.08);
    }
    .agent-sz-pill.warn {
      color: var(--syn-amber);
      border-color: rgba(229, 169, 114, 0.32);
      background: rgba(229, 169, 114, 0.1);
    }
    .agent-sz-pill.overflow {
      color: var(--syn-rose);
      border-color: rgba(226, 120, 120, 0.4);
      background: rgba(226, 120, 120, 0.13);
      font-weight: 600;
    }
    .agent-sz-pill.active-filter {
      box-shadow: 0 0 0 1px var(--accent);
      border-color: var(--accent);
      color: var(--text-primary);
    }
    .agent-sz-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      flex-shrink: 0;
    }
    .agent-sz-clear {
      margin-left: auto;
      font-family: var(--mono);
      font-size: 9.5px;
      color: var(--accent);
      background: transparent;
      border: none;
      cursor: pointer;
      padding: 2px 4px;
      white-space: nowrap;
      flex-shrink: 0;
    }
    .agent-sz-clear:hover {
      text-decoration: underline;
    }
    .stream-ts {
      font-family: var(--mono);
      font-size: 10px;
      color: var(--syn-lilac);
    }
    .verdict-badge {
      font-family: var(--mono);
      font-size: 9.5px;
      font-weight: 700;
      padding: 1px 6px;
      border-radius: 4px;
      letter-spacing: 0.03em;
    }
    .verdict-badge.PASSED,
    .verdict-badge.MERGED {
      color: var(--syn-mint);
      background: rgba(126, 200, 160, 0.12);
      border: 1px solid rgba(126, 200, 160, 0.28);
    }
    .verdict-badge.APPROVED {
      color: var(--syn-lilac);
      background: rgba(183, 156, 247, 0.14);
      border: 1px solid rgba(183, 156, 247, 0.3);
    }
    .verdict-badge.HANDOFF,
    .verdict-badge.STARTED {
      color: var(--accent);
      background: rgba(163, 213, 245, 0.1);
      border: 1px solid rgba(163, 213, 245, 0.28);
    }
    .verdict-badge.RETRY,
    .verdict-badge.POLISH_REQUIRED,
    .verdict-badge.CHANGES_REQUESTED {
      color: var(--syn-amber);
      background: rgba(229, 169, 114, 0.13);
      border: 1px solid rgba(229, 169, 114, 0.34);
    }
    .verdict-badge.FAILED {
      color: var(--syn-rose);
      background: rgba(226, 120, 120, 0.14);
      border: 1px solid rgba(226, 120, 120, 0.32);
    }
    .stream-msg {
      font-size: 12px;
      color: var(--text-primary);
      line-height: 1.45;
      word-break: break-word;
    }
    .stream-meta-line {
      font-family: var(--mono);
      font-size: 10px;
      color: var(--text-tertiary);
    }
    .stream-log {
      margin-top: 2px;
    }
    .stream-log summary {
      font-family: var(--mono);
      font-size: 10.5px;
      color: var(--text-secondary);
      cursor: pointer;
      user-select: none;
    }
    .stream-log > pre {
      margin: 6px 0 0 0;
      padding: 8px;
      background: #131316;
      border: 1px solid var(--border-subtle);
      border-radius: 7px;
      font-family: var(--mono);
      font-size: 10.5px;
      color: #c9c9d2;
      white-space: pre-wrap;
      word-break: break-word;
      max-height: 160px;
      overflow-y: auto;
    }
    .event-log-details .stream-log-md,
    .stream-log .stream-log-md {
      margin-top: 8px;
      padding: 10px 12px;
      background: #121214;
      border: 1px solid #26262b;
      border-radius: 8px;
      max-height: 280px;
      overflow-y: auto;
      font-size: 12px;
    }

    .agent-graph-panel {
      flex: 1 1 auto;
      display: flex;
      flex-direction: column;
      min-height: 0;
      gap: 10px;
    }
    .agent-graph-shell,
    .agent-graph-wrap {
      position: relative;
      flex: 1 1 auto;
      min-height: 360px;
      height: auto;
      background-color: var(--bg-canvas);
      background-image: radial-gradient(#222227 1px, transparent 1px);
      background-size: 20px 20px;
      border: 1px solid var(--border-canvas);
      border-radius: 12px;
      overflow: hidden;
      user-select: none;
    }
    .agent-graph-viewport {
      position: absolute;
      inset: 0;
      cursor: grab;
    }
    .agent-graph-viewport.dragging {
      cursor: grabbing;
    }
    svg.agent-graph-svg {
      display: block;
      width: 100%;
      height: 100%;
    }
    .agent-graph-toolbar {
      position: absolute;
      top: 8px;
      right: 8px;
      z-index: 10;
      display: inline-flex;
      align-items: center;
      gap: 3px;
      padding: 3px;
      background: rgba(27, 27, 30, 0.92);
      border: 1px solid #2d2d31;
      border-radius: 9px;
      box-shadow: 0 6px 18px rgba(0, 0, 0, 0.35);
    }
    .agent-graph-seg {
      display: inline-flex;
      align-items: center;
      gap: 2px;
      padding: 1px;
      background: #141418;
      border: 1px solid #28282f;
      border-radius: 7px;
    }
    .agent-graph-seg-btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      height: 22px;
      padding: 0 8px;
      border: 1px solid transparent;
      border-radius: 5px;
      background: transparent;
      color: var(--text-tertiary);
      font-family: var(--mono);
      font-size: 10px;
      font-weight: 500;
      cursor: pointer;
    }
    .agent-graph-seg-btn:hover {
      color: var(--text-primary);
    }
    .agent-graph-seg-btn.active {
      background: #25252c;
      border-color: rgba(163, 213, 245, 0.35);
      color: var(--accent);
      font-weight: 600;
    }
    .agent-graph-sep {
      width: 1px;
      height: 16px;
      background: #2e2e36;
      margin: 0 2px;
    }
    .agent-graph-btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      height: 24px;
      min-width: 24px;
      padding: 0 6px;
      border: 1px solid transparent;
      border-radius: 6px;
      background: transparent;
      color: var(--text-secondary);
      font-family: var(--mono);
      font-size: 10.5px;
      cursor: pointer;
    }
    .agent-graph-btn:hover {
      background: #25252a;
      color: var(--text-primary);
    }
    .agent-subgraph-label {
      fill: #7f7f8e;
      font-family: var(--mono);
      font-size: 9.5px;
      font-weight: 600;
      letter-spacing: 0.08em;
    }
    .role-badge.verify-gate,
    .role-badge.blast-radius,
    .role-badge.live-ui {
      color: var(--syn-mint);
      background: rgba(126, 200, 160, 0.12);
      border-color: rgba(126, 200, 160, 0.28);
    }
    .role-badge.prove-it {
      color: var(--syn-rose);
      background: rgba(226, 120, 120, 0.14);
      border-color: rgba(226, 120, 120, 0.32);
    }
    .role-badge.rev-spec,
    .role-badge.rev-arch {
      color: var(--syn-lilac);
      background: rgba(183, 156, 247, 0.14);
      border-color: rgba(183, 156, 247, 0.3);
    }
    .agent-graph-legend {
      position: absolute;
      left: 10px;
      bottom: 8px;
      z-index: 10;
      display: inline-flex;
      align-items: center;
      gap: 10px;
      padding: 3px 8px;
      border-radius: 7px;
      background: rgba(20, 20, 22, 0.86);
      border: 1px solid #26262b;
      font-family: var(--mono);
      font-size: 9.5px;
      color: var(--text-tertiary);
      pointer-events: none;
    }
    .agent-node-group {
      cursor: pointer;
    }
    .agent-node-title {
      fill: var(--text-primary);
      font-family: var(--sans);
      font-size: 11px;
      font-weight: 500;
    }
    .agent-node-sub {
      font-family: var(--mono);
      font-size: 9.5px;
    }
    .agent-detail-card {
      flex-shrink: 0;
      background: var(--bg-card);
      border: 1px solid var(--border-card);
      border-radius: 10px;
      padding: 10px 12px;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .agent-detail-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      flex-wrap: wrap;
    }
    .agent-detail-meta {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }
    .agent-detail-msg {
      font-size: 12px;
      color: var(--text-primary);
      line-height: 1.45;
      word-break: break-word;
    }
    .agent-detail-foot {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      padding-top: 6px;
      border-top: 1px solid var(--border-subtle);
    }
    .agent-stream-btn {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      height: 26px;
      padding: 0 10px;
      border-radius: 7px;
      border: 1px solid rgba(163, 213, 245, 0.34);
      background: rgba(163, 213, 245, 0.1);
      color: var(--accent);
      font-family: var(--mono);
      font-size: 10.5px;
      font-weight: 600;
      white-space: nowrap;
      flex-shrink: 0;
      cursor: pointer;
    }
    .agent-stream-btn:hover {
      background: rgba(163, 213, 245, 0.18);
    }

    .spec-toolbar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 12px;
      padding-bottom: 10px;
      border-bottom: 1px solid var(--border-subtle);
    }
    .spec-toolbar-actions {
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }
    .mini-btn {
      height: 24px;
      padding: 0 9px;
      border-radius: 6px;
      border: 1px solid var(--border-card);
      background: var(--bg-card);
      color: var(--text-secondary);
      font-family: var(--mono);
      font-size: 10.5px;
      cursor: pointer;
      transition: background 120ms ease, color 120ms ease, border-color 120ms ease;
    }
    .mini-btn:hover {
      background: var(--bg-card-hover);
      color: var(--text-primary);
      border-color: var(--border-hover);
    }
    .mini-btn.active {
      background: rgba(163, 213, 245, 0.14);
      color: var(--accent);
      border-color: rgba(163, 213, 245, 0.35);
    }

    .spec-meta {
      display: grid;
      grid-template-columns: 62px 1fr;
      gap: 6px 10px;
      padding-bottom: 10px;
      margin-bottom: 10px;
      border-bottom: 1px solid var(--border-subtle);
      font-size: 12px;
    }
    .spec-k {
      font-family: var(--mono);
      font-size: 10.5px;
      color: var(--text-tertiary);
    }
    .spec-v {
      color: var(--text-primary);
      word-break: break-word;
    }
    .spec-v.accent { color: var(--accent); font-family: var(--mono); font-size: 11px; }
    .spec-v.mint { color: var(--syn-mint); font-family: var(--mono); font-size: 11px; }
    .spec-v.amber { color: var(--syn-amber); font-family: var(--mono); font-size: 11px; }
    .spec-v.rose { color: var(--syn-rose); font-family: var(--mono); font-size: 11px; }
    .spec-v.muted { color: var(--text-secondary); }

    .dep-row {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 5px;
      margin-bottom: 8px;
    }
    .dep-label {
      font-family: var(--mono);
      font-size: 10.5px;
      color: var(--text-tertiary);
      min-width: 66px;
    }
    .dep-chip {
      font-family: var(--mono);
      font-size: 10.5px;
      padding: 2px 7px;
      border-radius: 6px;
      background: var(--bg-card);
      border: 1px solid var(--border-card);
      color: var(--accent);
      cursor: pointer;
    }
    .dep-chip:hover {
      background: var(--bg-card-hover);
      border-color: rgba(163, 213, 245, 0.4);
    }

    .spec-section-label {
      font-family: var(--mono);
      font-size: 10px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--text-tertiary);
      margin: 12px 0 6px 0;
    }
    .chk-list {
      list-style: none;
      margin: 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 5px;
    }
    .chk-list li {
      display: flex;
      align-items: flex-start;
      gap: 7px;
      font-size: 12px;
      color: var(--text-primary);
      line-height: 1.4;
    }
    .chk-mark {
      font-family: var(--mono);
      font-size: 11px;
      color: var(--text-tertiary);
      flex-shrink: 0;
    }
    .chk-mark.done { color: var(--syn-mint); }

    .spec-md {
      margin: 0;
      padding: 10px;
      background: #131316;
      border: 1px solid var(--border-subtle);
      border-radius: 10px;
      font-family: var(--mono);
      font-size: 11px;
      line-height: 1.5;
      color: #d2d2da;
      white-space: pre-wrap;
      word-break: break-word;
    }

    .md-body {
      padding: 12px 13px;
      background: var(--bg-panel);
      border: 1px solid var(--border-subtle);
      border-radius: 10px;
      font-family: var(--sans);
      font-size: 12.5px;
      line-height: 1.55;
      color: #dcdce2;
      word-break: break-word;
    }
    .md-body > *:first-child { margin-top: 0; }
    .md-body > *:last-child { margin-bottom: 0; }
    .md-body h1,
    .md-body h2,
    .md-body h3,
    .md-body h4 {
      color: var(--text-primary);
      font-weight: 600;
      line-height: 1.32;
      letter-spacing: -0.01em;
    }
    .md-body h1 {
      font-size: 14.5px;
      margin: 14px 0 8px 0;
      padding-bottom: 5px;
      border-bottom: 1px solid var(--border-subtle);
    }
    .md-body h2 {
      font-size: 13.5px;
      margin: 14px 0 7px 0;
      padding-bottom: 4px;
      border-bottom: 1px solid var(--border-subtle);
    }
    .md-body h3 {
      font-size: 12.5px;
      margin: 11px 0 5px 0;
      color: #e8e8ee;
    }
    .md-body h4 {
      font-size: 12px;
      margin: 9px 0 4px 0;
      color: var(--text-secondary);
    }
    .md-body p {
      margin: 0 0 9px 0;
    }
    .md-body ul,
    .md-body ol {
      margin: 0 0 9px 0;
      padding-left: 18px;
    }
    .md-body li {
      margin: 3px 0;
    }
    .md-body li > ul,
    .md-body li > ol {
      margin: 3px 0;
    }
    .md-body strong {
      color: var(--text-primary);
      font-weight: 600;
    }
    .md-body em {
      color: #e4e4ec;
      font-style: italic;
    }
    .md-body del {
      color: var(--text-secondary);
      text-decoration: line-through;
    }
    .md-code {
      font-family: var(--mono);
      font-size: 11px;
      padding: 1px 5px;
      border-radius: 5px;
      background: var(--bg-card);
      border: 1px solid var(--border-card);
      color: var(--accent);
    }
    .md-pre {
      margin: 8px 0 10px 0;
      padding: 10px 11px;
      background: #121214;
      border: 1px solid var(--border-subtle);
      border-radius: 8px;
      overflow-x: auto;
      font-family: var(--mono);
      font-size: 11px;
      line-height: 1.5;
      color: #d6d6de;
    }
    .md-pre code {
      font-family: inherit;
      font-size: inherit;
      background: none;
      border: none;
      padding: 0;
      color: inherit;
      white-space: pre;
    }
    .md-pre-lang {
      display: block;
      font-size: 9.5px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: var(--text-tertiary);
      margin-bottom: 6px;
      user-select: none;
    }
    .md-quote {
      margin: 8px 0 10px 0;
      padding: 6px 10px;
      border-left: 2.5px solid var(--accent);
      background: rgba(163, 213, 245, 0.05);
      border-radius: 0 6px 6px 0;
      color: #c8c8d2;
    }
    .md-quote p:last-child {
      margin-bottom: 0;
    }
    .md-hr {
      border: none;
      border-top: 1px solid var(--border-subtle);
      margin: 12px 0;
    }
    .md-link {
      color: var(--accent);
      text-decoration: none;
      border-bottom: 1px solid rgba(163, 213, 245, 0.35);
    }
    .md-link:hover {
      border-bottom-color: var(--accent);
    }
    .md-table-wrap {
      margin: 8px 0 10px 0;
      overflow-x: auto;
      border: 1px solid var(--border-card);
      border-radius: 8px;
      background: #141417;
    }
    .md-table {
      width: 100%;
      border-collapse: collapse;
      font-size: 11.5px;
      line-height: 1.45;
    }
    .md-table th {
      text-align: left;
      font-family: var(--mono);
      font-size: 10.5px;
      font-weight: 600;
      color: var(--text-secondary);
      background: var(--bg-card);
      padding: 6px 9px;
      border-bottom: 1px solid var(--border-card);
    }
    .md-table td {
      padding: 6px 9px;
      border-bottom: 1px solid var(--border-subtle);
      color: #d8d8e0;
      vertical-align: top;
    }
    .md-table tr:last-child td {
      border-bottom: none;
    }

    .ev-section { margin-bottom: 14px; }
    .ev-section:first-child .spec-section-label { margin-top: 0; }
    .ev-card {
      background: var(--bg-card);
      border: 1px solid var(--border-card);
      border-radius: 10px;
      padding: 9px 10px;
      margin-bottom: 8px;
    }
    .ev-commit-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 5px;
    }
    .ev-sha-btn {
      font-family: var(--mono);
      font-size: 11px;
      font-weight: 600;
      color: var(--accent);
      background: rgba(163, 213, 245, 0.1);
      border: 1px solid rgba(163, 213, 245, 0.25);
      border-radius: 5px;
      padding: 1px 6px;
      cursor: pointer;
    }
    .ev-sha-btn:hover { background: rgba(163, 213, 245, 0.18); }
    .ev-diff-pill {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      font-family: var(--mono);
      font-size: 10.5px;
    }
    .ev-add { color: var(--syn-mint); }
    .ev-del { color: var(--syn-rose); }
    .ev-subject {
      font-size: 12px;
      font-weight: 500;
      color: var(--text-primary);
      line-height: 1.4;
      margin-bottom: 4px;
      word-break: break-word;
    }
    .ev-meta {
      font-family: var(--mono);
      font-size: 10px;
      color: var(--text-tertiary);
    }
    .ev-trailers {
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
      margin-top: 7px;
    }
    .ev-trailer {
      font-family: var(--mono);
      font-size: 10px;
      padding: 1px 6px;
      border-radius: 5px;
      background: #25252b;
      border: 1px solid #33333b;
      color: var(--text-secondary);
    }
    .ev-trailer.mint { color: var(--syn-mint); border-color: rgba(126, 200, 160, 0.28); }
    .ev-trailer.lilac { color: var(--syn-lilac); border-color: rgba(183, 156, 247, 0.28); }
    .ev-trailer.accent { color: var(--accent); border-color: rgba(163, 213, 245, 0.28); }
    .ev-files { margin-top: 7px; }
    .ev-files summary {
      font-family: var(--mono);
      font-size: 10.5px;
      color: var(--text-secondary);
      cursor: pointer;
    }
    .ev-file-list {
      margin-top: 6px;
      display: flex;
      flex-direction: column;
      gap: 3px;
    }
    .ev-file-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      font-family: var(--mono);
      font-size: 10px;
      padding: 2px 6px;
      border-radius: 4px;
      background: #141417;
    }
    .ev-file-path {
      color: var(--text-secondary);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .ev-file-stat {
      display: inline-flex;
      gap: 4px;
      flex-shrink: 0;
    }
    .ev-proof-link {
      color: var(--accent);
      text-decoration: none;
      word-break: break-all;
    }
    .ev-proof-link:hover { text-decoration: underline; }
    .ev-gallery {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 8px;
    }
    .ev-thumb {
      display: flex;
      flex-direction: column;
      gap: 4px;
      padding: 5px;
      background: var(--bg-card);
      border: 1px solid var(--border-card);
      border-radius: 8px;
      cursor: pointer;
      text-align: left;
    }
    .ev-thumb:hover { border-color: var(--accent); }
    .ev-thumb img {
      width: 100%;
      height: 84px;
      object-fit: cover;
      border-radius: 5px;
      background: #111113;
    }
    .ev-thumb-name {
      font-family: var(--mono);
      font-size: 10px;
      color: var(--text-secondary);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .empty-state {
      position: absolute;
      inset: 0;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 24px;
    }
    .empty-card {
      max-width: 440px;
      background: var(--bg-panel);
      border: 1px solid var(--border-panel);
      border-radius: 16px;
      padding: 22px;
      text-align: center;
    }
    .empty-card h2 {
      margin: 0 0 8px 0;
      font-size: 15px;
      color: var(--text-primary);
    }
    .empty-card p {
      margin: 0 0 14px 0;
      font-size: 12px;
      color: var(--text-secondary);
      line-height: 1.5;
    }
    .empty-flow {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-family: var(--mono);
      font-size: 11px;
      color: var(--accent);
    }

    .lightbox-modal {
      position: fixed;
      inset: 0;
      z-index: 100;
      background: rgba(10, 10, 12, 0.86);
      display: none;
      align-items: center;
      justify-content: center;
      padding: 24px;
    }
    .lightbox-modal.open { display: flex; }
    .lightbox-box {
      position: relative;
      max-width: 90vw;
      max-height: 90vh;
      background: var(--bg-panel);
      border: 1px solid var(--border-panel);
      border-radius: 14px;
      padding: 12px;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .lightbox-box img {
      max-width: 84vw;
      max-height: 78vh;
      object-fit: contain;
      border-radius: 8px;
    }
    .lightbox-foot {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      font-family: var(--mono);
      font-size: 11px;
      color: var(--text-secondary);
    }

    @media (max-width: 900px) {
      html, body {
        height: auto;
        min-height: 100%;
        overflow-x: hidden;
        overflow-y: auto;
      }
      .studio {
        flex-direction: column;
        gap: 12px;
        width: 100%;
        height: auto;
        min-height: 100vh;
        overflow-x: hidden;
      }
      .main-col {
        flex: none;
        width: 100%;
        gap: 12px;
      }
      .canvas-shell {
        flex: none;
        min-height: 360px;
        height: 380px;
      }
      .analytics-dock {
        flex: none !important;
        height: auto !important;
        max-height: none;
        overflow: hidden;
      }
      .inspector-panel {
        width: 100% !important;
        min-width: 0 !important;
        max-width: 100% !important;
        flex: none !important;
        height: auto;
        min-height: 520px;
      }
      .splitter-v,
      .splitter-h {
        display: none;
      }
    }
    @media (max-width: 520px) {
      .kpi-row {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
    }
    @container (max-width: 780px) {
      .search-wrap {
        width: 32px;
        height: 34px;
      }
      .search-box {
        position: absolute;
        top: 0;
        right: 0;
        z-index: 45;
        width: 32px;
        height: 34px;
        padding: 0;
        justify-content: center;
        gap: 0;
        cursor: pointer;
      }
      .search-box .search-input {
        width: 0;
        padding: 0;
        opacity: 0;
        pointer-events: none;
      }
      .search-box .search-kbd {
        display: none;
      }
      .search-box:focus-within,
      .search-box.expanded {
        width: min(260px, calc(100cqi - 24px));
        padding: 0 10px;
        justify-content: flex-start;
        gap: 6px;
        cursor: text;
      }
      .search-box:focus-within .search-input,
      .search-box.expanded .search-input {
        width: 100%;
        flex: 1 1 auto;
        min-width: 0;
        opacity: 1;
        pointer-events: auto;
      }
      .search-popover {
        width: min(320px, calc(100cqi - 20px));
      }
    }
    @container (max-width: 680px) {
      .status-stat.is-zero {
        display: none;
      }
    }
    @container (max-width: 580px) {
      .stack-pills {
        display: none;
      }
      .dock-header-left {
        flex-wrap: nowrap;
        overflow: hidden;
      }
    }
    @container (max-width: 520px) {
      .live-prefix {
        display: none;
      }
    }
    @container (max-width: 440px) {
      .canvas-top-bar {
        flex-direction: column;
        align-items: stretch;
        gap: 6px;
      }
      .toolbar-right {
        order: 1;
        width: 100%;
        justify-content: space-between;
      }
      .toolbar-left {
        order: 2;
        width: 100%;
      }
      .toolbar-left .source-pill {
        flex: 1 1 0;
        max-width: none;
        min-width: 0;
        height: 32px;
        padding: 0 6px 0 8px;
        gap: 5px;
      }
      .pill-bar {
        height: 32px;
        padding: 2px;
        gap: 1px;
        border-radius: 9px;
      }
      .icon-btn {
        width: 26px;
        height: 26px;
        border-radius: 7px;
      }
      .search-wrap {
        width: 32px;
        height: 32px;
      }
      .search-box {
        left: 0;
        right: auto;
        width: 32px;
        height: 32px;
        border-radius: 9px;
      }
      .search-popover {
        left: 0;
        right: auto;
      }
      .live-pill {
        height: 26px;
        padding: 0 8px;
        gap: 4px;
        font-size: 11px;
        border-radius: 7px;
      }
      .source-select,
      #sourceSelect,
      #specSelect {
        font-size: 11.5px;
      }
    }
    @supports not (container-type: inline-size) {
      @media (max-width: 1200px) {
        .search-wrap {
          width: 32px;
          height: 34px;
        }
        .search-box {
          position: absolute;
          top: 0;
          right: 0;
          z-index: 45;
          width: 32px;
          height: 34px;
          padding: 0;
          justify-content: center;
          gap: 0;
          cursor: pointer;
        }
        .search-box .search-input {
          width: 0;
          padding: 0;
          opacity: 0;
          pointer-events: none;
        }
        .search-box .search-kbd {
          display: none;
        }
        .search-box:focus-within,
        .search-box.expanded {
          width: min(260px, calc(100vw - 40px));
          padding: 0 10px;
          justify-content: flex-start;
          gap: 6px;
          cursor: text;
        }
        .search-box:focus-within .search-input,
        .search-box.expanded .search-input {
          width: 100%;
          flex: 1 1 auto;
          min-width: 0;
          opacity: 1;
          pointer-events: auto;
        }
        .search-popover {
          width: min(320px, calc(100vw - 40px));
        }
        .stack-pills {
          display: none;
        }
      }
    }
  </style>
</head>
<body>
  <div class="studio" id="studioRoot">
    <div class="main-col" id="mainCol">
      <section class="canvas-shell" id="canvasShell">
        <div class="canvas-viewport" id="canvasViewport"></div>

        <div class="canvas-top-bar">
          <div class="toolbar-left">
            <label class="source-pill" title="Graph Source">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><line x1="6" y1="3" x2="6" y2="15"/><circle cx="18" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M18 9a9 9 0 0 1-9 9"/></svg>
              <select class="source-select" id="sourceSelect"></select>
            </label>
            <label class="source-pill" title="Filter by Topic">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M20.59 13.41l-7.17 7.17a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82z"/><line x1="7" y1="7" x2="7.01" y2="7"/></svg>
              <select class="source-select" id="specSelect"></select>
            </label>
          </div>

          <div class="toolbar-right">
            <div class="toolbar-right-tools">
              <div class="search-wrap" id="searchWrap">
                <div class="search-box" id="searchBox" title="Search tickets (⌘K)">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
                  <input class="search-input" id="searchInput" type="text" placeholder="Search tickets..." autocomplete="off" />
                  <kbd class="search-kbd">&#8984;K</kbd>
                </div>
                <div class="search-popover" id="searchPopover"></div>
              </div>

              <div class="pill-bar">
                <button class="icon-btn" id="btnCritical" title="Highlight Critical Path">
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
                </button>
                <button class="icon-btn" id="btnFocusChain" title="Focus Dependency Chain">
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4"/></svg>
                </button>
              </div>
            </div>

            <div class="toolbar-right-status">
              <div class="pill-bar">
                <button class="icon-btn" id="btnPause" title="Pause Live Polling"></button>
                <button class="icon-btn" id="btnRefresh" title="Refresh Now">
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>
                </button>
                <button class="live-pill" id="livePill">
                  <span class="live-dot"></span>
                  <span id="liveLabel"><span class="live-prefix">Live · </span><span class="live-pct">0%</span></span>
                </button>
              </div>
            </div>
          </div>
        </div>

        <div class="canvas-zoom-pill pill-bar" id="canvasZoomPill" data-allow-overlap>
          <button class="icon-btn" id="btnZoomOut" title="Zoom Out">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="5" y1="12" x2="19" y2="12"/></svg>
          </button>
          <button class="icon-btn" id="btnZoomIn" title="Zoom In">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
          </button>
          <button class="icon-btn" id="btnFit" title="Fit View">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/></svg>
          </button>
        </div>

        <div class="topic-legend-bar" id="topicLegendBar">
          <div class="topic-legend-pills" id="topicLegendPills"></div>
        </div>
        <div class="topics-popover" id="topicsPopover" role="dialog" aria-label="Topics"></div>
      </section>

      <div class="splitter splitter-h" id="splitterH" data-splitter="horizontal" role="separator" aria-orientation="horizontal"></div>

      <section class="analytics-dock" id="analyticsDock">
        <div class="dock-header">
          <div class="dock-header-left">
            <span class="dock-title">Factory Analytics</span>
            <span class="project-pill" id="projectNamePill">—</span>
            <div class="stack-pills" id="stackPills"></div>
          </div>
          <div class="dock-header-right">
            <div class="status-summary-pill" id="statusSummaryPill"></div>
            <span class="active-proc-badge" id="activeProcBadge">
              <span class="active-proc-dot"></span>
              <span id="activeProcCount">0 active</span>
            </span>
          </div>
        </div>

        <div class="kpi-row" id="kpiRow"></div>

        <div class="proc-strip" id="activeProcessesStrip"></div>
      </section>
    </div>

    <div class="splitter splitter-v" id="splitterV" data-splitter="vertical" role="separator" aria-orientation="vertical"></div>

    <aside class="inspector-panel" id="inspectorPanel">
      <header class="inspector-header">
        <div class="inspector-top-row">
          <div class="inspector-id-wrap">
            <span class="inspector-topic-dot" id="inspectorTopicDot"></span>
            <span class="inspector-id" id="inspectorTicketId">No ticket selected</span>
          </div>
          <div class="inspector-badges" id="inspectorBadges"></div>
        </div>
        <div class="inspector-title" id="inspectorTicketTitle">Select a node on the DAG to inspect activity, spec, and evidence.</div>
        <div class="seg-tabs" role="tablist">
          <button class="seg-tab active" id="tabStream" data-inspector-tab="stream" role="tab" aria-selected="true">Stream</button>
          <button class="seg-tab" id="tabGraph" data-inspector-tab="graph" role="tab" aria-selected="false">Graph</button>
          <button class="seg-tab" id="tabSpec" data-inspector-tab="spec" role="tab" aria-selected="false">Spec</button>
          <button class="seg-tab" id="tabEvidence" data-inspector-tab="evidence" role="tab" aria-selected="false">
            <span>Evidence</span>
            <span class="tab-badge" id="evidenceTabCount" style="display:none">0</span>
          </button>
        </div>
      </header>
      <div class="inspector-body" id="inspectorBody"></div>
    </aside>
  </div>

  <div class="lightbox-modal" id="lightboxModal">
    <div class="lightbox-box">
      <img id="lightboxImg" src="" alt="Evidence screenshot" />
      <div class="lightbox-foot">
        <span id="lightboxCaption"></span>
        <button class="mini-btn" id="lightboxClose">Close</button>
      </div>
    </div>
  </div>

  <script>
    const LAYOUT_STORAGE_KEY = 'aw_dashboard_layout_v5';
    const PHASE_STEPS = ['worktree-up', 'implementer', 'tester', 'reviewer', 'merger', 'done'];

    function getDefaultInspectorWidth() {
      const viewportW = window.innerWidth || 1280;
      if (viewportW > 900 && viewportW <= 1200) {
        return Math.round(viewportW * 0.45);
      }
      return Math.max(520, Math.min(860, Math.round(viewportW * 0.42)));
    }

    const uiState = {
      data: null,
      selectedId: null,
      selectedSource: 'current',
      selectedSpec: 'all',
      inspectorTab: 'stream',
      streamAgentFilter: null,
      selectedAgentRole: null,
      lastInspectorTicketId: null,
      agentGraphZoom: 1,
      agentGraphPanX: 0,
      agentGraphPanY: 0,
      agentGraphFittedFor: null,
      agentGraphMode: 'detailed',
      agentGraphBounds: null,
      specMode: 'parsed',
      highlightCritical: false,
      focusChain: false,
      paused: false,
      offline: false,
      searchQuery: '',
      searchOpen: false,
      searchIndex: 0,
      topicsPopoverOpen: false,
      topicsPopoverQuery: '',
      zoom: 1,
      panX: 0,
      panY: 0,
      hasFitted: false,
      nodePositions: new Map(),
      graphBounds: { minX: 0, minY: 0, maxX: 600, maxY: 400 },
      lastSourcesSignature: '',
      lastSpecsSignature: '',
      lastInspectorSignature: '',
      openDetails: new Set(),
      pollTimer: null,
      dockHeight: 184,
      inspectorWidth: getDefaultInspectorWidth(),
    };

    function escapeHtml(value) {
      return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
    }

    function isSafeMarkdownUrl(url) {
      const raw = String(url || '').trim();
      if (!raw || /[\\s\\u0000-\\u001f]/.test(raw)) {
        return false;
      }
      return /^(?:https?:\\/\\/|\\/(?!\\/)|\\.\\.?\\/)/i.test(raw);
    }

    function applyInlineEmphasis(text) {
      return text
        .replace(/\\*\\*([^*\\n]+?)\\*\\*/g, '<strong>$1</strong>')
        .replace(/~~([^~\\n]+?)~~/g, '<del>$1</del>')
        .replace(/(^|[^*])\\*([^*\\n]+?)\\*(?!\\*)/g, '$1<em>$2</em>');
    }

    function formatEscapedInline(escapedText) {
      if (!escapedText) return '';
      const tokens = [];
      const stash = (html) => {
        const idx = tokens.length;
        tokens.push(html);
        return '\\u0000MD' + idx + '\\u0000';
      };

      let out = escapedText.replace(/\`([^\`\\n]+)\`/g, (_, code) =>
        stash('<code class="md-code">' + code + '</code>')
      );

      out = out.replace(/\\[([^\\]]+)\\]\\(([^)\\s]+)\\)/g, (full, label, url) => {
        if (!isSafeMarkdownUrl(url)) {
          return applyInlineEmphasis(label);
        }
        return stash(
          '<a class="md-link" href="' + url + '" target="_blank" rel="noopener noreferrer">' +
          applyInlineEmphasis(label) +
          '</a>'
        );
      });

      out = applyInlineEmphasis(out);

      return out.replace(/\\u0000MD(\\d+)\\u0000/g, (_, idx) => tokens[Number(idx)] || '');
    }

    function renderInlineMarkdown(text) {
      return formatEscapedInline(escapeHtml(text));
    }

    function isTableSeparatorLine(line) {
      return /^\\s*\\|?\\s*:?-{3,}:?\\s*(\\|\\s*:?-{3,}:?\\s*)*\\|?\\s*$/.test(line) && line.includes('-');
    }

    function splitTableCells(line) {
      const trimmed = line.trim().replace(/^\\|/, '').replace(/\\|$/, '');
      return trimmed.split('|').map((cell) => cell.trim());
    }

    function isBlockStarter(lines, idx) {
      const line = lines[idx];
      if (!line.trim()) return true;
      if (/^\\s*\`\`\`([A-Za-z0-9_+-]*)\\s*$/.test(line)) return true;
      if (/^(#{1,4})\\s+(.+?)(?:\\s+#+)?\\s*$/.test(line)) return true;
      if (/^\\s*(?:---+|\\*\\*\\*+|___+)\\s*$/.test(line)) return true;
      if (/^\\s*&gt;\\s?(.*)$/.test(line)) return true;
      if (/^(\\s*)([-*]|\\d+\\.)\\s+(.*)$/.test(line)) return true;
      if (line.includes('|') && idx + 1 < lines.length && isTableSeparatorLine(lines[idx + 1])) return true;
      return false;
    }

    function renderMarkdown(md) {
      if (!md) return '';
      const escaped = escapeHtml(String(md).replace(/\\r\\n/g, '\\n').replace(/\\r/g, '\\n'));
      const lines = escaped.split('\\n');
      const blocks = [];
      let i = 0;

      while (i < lines.length) {
        const line = lines[i];

        if (!line.trim()) {
          i += 1;
          continue;
        }

        const fenceMatch = line.match(/^\\s*\`\`\`([A-Za-z0-9_+-]*)\\s*$/);
        if (fenceMatch) {
          const lang = fenceMatch[1] || '';
          const codeLines = [];
          i += 1;
          while (i < lines.length && !/^\\s*\`\`\`\\s*$/.test(lines[i])) {
            codeLines.push(lines[i]);
            i += 1;
          }
          if (i < lines.length) {
            i += 1;
          }
          const langBadge = lang ? '<span class="md-pre-lang">' + lang + '</span>' : '';
          blocks.push('<pre class="md-pre">' + langBadge + '<code>' + codeLines.join('\\n') + '</code></pre>');
          continue;
        }

        const headingMatch = line.match(/^(#{1,4})\\s+(.+?)(?:\\s+#+)?\\s*$/);
        if (headingMatch) {
          const level = headingMatch[1].length;
          blocks.push('<h' + level + ' class="md-h' + level + '">' + formatEscapedInline(headingMatch[2]) + '</h' + level + '>');
          i += 1;
          continue;
        }

        if (/^\\s*(?:---+|\\*\\*\\*+|___+)\\s*$/.test(line)) {
          blocks.push('<hr class="md-hr" />');
          i += 1;
          continue;
        }

        if (line.includes('|') && i + 1 < lines.length && isTableSeparatorLine(lines[i + 1])) {
          const headers = splitTableCells(line);
          i += 2;
          const rows = [];
          while (i < lines.length && lines[i].trim() && lines[i].includes('|') && !isBlockStarter(lines, i)) {
            rows.push(splitTableCells(lines[i]));
            i += 1;
          }
          const headHtml = '<thead><tr>' + headers.map((h) => '<th>' + formatEscapedInline(h) + '</th>').join('') + '</tr></thead>';
          const bodyHtml = rows.length > 0
            ? '<tbody>' + rows.map((row) => '<tr>' + headers.map((_, colIdx) => '<td>' + formatEscapedInline(row[colIdx] || '') + '</td>').join('') + '</tr>').join('') + '</tbody>'
            : '';
          blocks.push('<div class="md-table-wrap"><table class="md-table">' + headHtml + bodyHtml + '</table></div>');
          continue;
        }

        if (/^\\s*&gt;\\s?(.*)$/.test(line)) {
          const quoteLines = [];
          while (i < lines.length) {
            const qm = lines[i].match(/^\\s*&gt;\\s?(.*)$/);
            if (!qm) break;
            quoteLines.push(qm[1]);
            i += 1;
          }
          const quoteParas = quoteLines
            .join('\\n')
            .split(/\\n{2,}/)
            .map((part) => '<p>' + formatEscapedInline(part.replace(/\\n/g, ' ').trim()) + '</p>')
            .join('');
          blocks.push('<blockquote class="md-quote">' + quoteParas + '</blockquote>');
          continue;
        }

        if (/^(\\s*)([-*]|\\d+\\.)\\s+(.*)$/.test(line)) {
          const stack = [];
          const listOut = [];
          while (i < lines.length) {
            const lm = lines[i].match(/^(\\s*)([-*]|\\d+\\.)\\s+(.*)$/);
            if (!lm) break;
            const indent = lm[1].replace(/\\t/g, '  ').length;
            const tag = (lm[2] === '-' || lm[2] === '*') ? 'ul' : 'ol';
            const content = formatEscapedInline(lm[3]);

            if (stack.length === 0) {
              stack.push({ tag, indent });
              listOut.push('<' + tag + '><li>' + content);
            } else if (indent > stack[stack.length - 1].indent) {
              stack.push({ tag, indent });
              listOut.push('<' + tag + '><li>' + content);
            } else {
              while (stack.length > 1 && indent < stack[stack.length - 1].indent) {
                const popped = stack.pop();
                listOut.push('</li></' + popped.tag + '>');
              }
              if (stack[stack.length - 1].tag !== tag) {
                const popped = stack.pop();
                listOut.push('</li></' + popped.tag + '>');
                stack.push({ tag, indent });
                listOut.push('<' + tag + '><li>' + content);
              } else {
                listOut.push('</li><li>' + content);
              }
            }
            i += 1;
          }
          while (stack.length > 0) {
            const popped = stack.pop();
            listOut.push('</li></' + popped.tag + '>');
          }
          blocks.push(listOut.join(''));
          continue;
        }

        const paraLines = [];
        while (i < lines.length && !isBlockStarter(lines, i)) {
          paraLines.push(lines[i].trim());
          i += 1;
        }
        if (paraLines.length > 0) {
          blocks.push('<p>' + formatEscapedInline(paraLines.join(' ')) + '</p>');
        } else {
          blocks.push('<p>' + formatEscapedInline(line.trim()) + '</p>');
          i += 1;
        }
      }

      return blocks.join('');
    }

    function truncateText(text, maxLen) {
      const s = String(text || '');
      if (s.length <= maxLen) return s;
      return s.slice(0, Math.max(1, maxLen - 1)) + '…';
    }

    function isDoneStatus(status) {
      return status === 'done' || status === 'verified';
    }

    function hexToRgba(hex, alpha) {
      const raw = String(hex || '').replace('#', '').trim();
      if (raw.length !== 6) {
        return 'rgba(163, 213, 245, ' + alpha + ')';
      }
      const r = parseInt(raw.slice(0, 2), 16);
      const g = parseInt(raw.slice(2, 4), 16);
      const b = parseInt(raw.slice(4, 6), 16);
      if (Number.isNaN(r) || Number.isNaN(g) || Number.isNaN(b)) {
        return 'rgba(163, 213, 245, ' + alpha + ')';
      }
      return 'rgba(' + r + ', ' + g + ', ' + b + ', ' + alpha + ')';
    }

    function statusColor(status) {
      if (isDoneStatus(status)) return '#7ec8a0';
      if (status === 'in-progress') return '#a3d5f5';
      if (status === 'in-review') return '#b79cf7';
      if (status === 'failed') return '#e27878';
      if (status === 'blocked') return '#6f6f78';
      return '#d4d4dc';
    }

    function formatTokensK(tokens) {
      const n = Number(tokens) || 0;
      if (n >= 1000) return Math.round(n / 1000) + 'k';
      return String(n);
    }

    function formatClock(isoStr) {
      if (!isoStr) return '--:--:--';
      const d = new Date(isoStr);
      if (Number.isNaN(d.getTime())) return '--:--:--';
      return d.toTimeString().slice(0, 8);
    }

    function formatRelativeDate(isoStr) {
      if (!isoStr) return '';
      const d = new Date(isoStr);
      if (Number.isNaN(d.getTime())) return String(isoStr);
      const diffSec = Math.round((Date.now() - d.getTime()) / 1000);
      if (diffSec < 60 && diffSec >= 0) return diffSec + 's ago';
      const diffMin = Math.round(diffSec / 60);
      if (diffMin < 60 && diffMin >= 0) return diffMin + 'm ago';
      const diffHr = Math.round(diffMin / 60);
      if (diffHr < 24 && diffHr >= 0) return diffHr + 'h ago';
      const diffDay = Math.round(diffHr / 24);
      if (diffDay < 14 && diffDay >= 0) return diffDay + 'd ago';
      return d.toISOString().slice(0, 10);
    }

    function isSafeHttpUrl(url) {
      return typeof url === 'string' && /^https?:\\/\\//i.test(url.trim());
    }

    function clampInspectorWidth(width) {
      const viewportW = window.innerWidth || 1280;
      const preferred = Math.round(Number(width) || getDefaultInspectorWidth());
      if (viewportW > 900 && viewportW <= 1200) {
        const minLeft = Math.max(420, Math.round(viewportW * 0.50));
        const maxByLeftCol = viewportW - minLeft - 36;
        const maxByRatio = Math.round(viewportW * 0.45);
        const maxForViewport = Math.max(360, Math.min(maxByRatio, maxByLeftCol));
        return Math.max(360, Math.min(maxForViewport, preferred));
      }
      const maxByRatio = Math.round(viewportW * 0.65);
      const maxByLeftCol = viewportW - 420 - 36;
      const maxForViewport = Math.max(380, Math.min(maxByRatio, maxByLeftCol));
      return Math.max(380, Math.min(maxForViewport, preferred));
    }

    function measureDockContentMinHeight(dock, useCompact) {
      if (!dock) return 124;
      const hadCompact = dock.classList.contains('is-compact');
      const hadExpanded = dock.classList.contains('is-expanded');
      const prevHeight = dock.style.height;
      const prevFlexBasis = dock.style.flexBasis;
      if (hadCompact !== useCompact) {
        dock.classList.toggle('is-compact', useCompact);
      }
      if (hadExpanded) {
        dock.classList.remove('is-expanded');
      }
      dock.style.height = 'auto';
      dock.style.flexBasis = 'auto';
      const st = getComputedStyle(dock);
      const padTop = parseFloat(st.paddingTop) || 0;
      const padBottom = parseFloat(st.paddingBottom) || 0;
      const borderTop = parseFloat(st.borderTopWidth) || 0;
      const borderBottom = parseFloat(st.borderBottomWidth) || 0;
      const rowGap = parseFloat(st.rowGap || st.gap) || 0;
      let childrenHeight = 0;
      let visibleCount = 0;
      for (const child of dock.children) {
        const cst = getComputedStyle(child);
        if (cst.display === 'none') continue;
        childrenHeight += child.getBoundingClientRect().height;
        visibleCount += 1;
      }
      dock.style.height = prevHeight;
      dock.style.flexBasis = prevFlexBasis;
      if (hadCompact !== useCompact) {
        dock.classList.toggle('is-compact', hadCompact);
      }
      if (hadExpanded) {
        dock.classList.add('is-expanded');
      }
      const totalGaps = visibleCount > 1 ? rowGap * (visibleCount - 1) : 0;
      return Math.ceil(padTop + padBottom + borderTop + borderBottom + childrenHeight + totalGaps);
    }

    function clampDockHeight(height) {
      const mainCol = document.getElementById('mainCol');
      const dock = document.getElementById('analyticsDock');
      const colHeight = mainCol ? Math.round(mainCol.getBoundingClientRect().height) : (window.innerHeight || 900) - 28;
      const preferred = Math.round(Number(height) || 184);
      const useCompact = preferred < 162;
      const dockContentMinHeight = measureDockContentMinHeight(dock, useCompact);
      const minH = Math.max(124, dockContentMinHeight);
      const maxH = Math.max(minH, Math.min(216, Math.round(colHeight * 0.34), colHeight - 232));
      return Math.max(minH, Math.min(maxH, preferred));
    }

    function loadLayoutPrefs() {
      try {
        const raw = localStorage.getItem(LAYOUT_STORAGE_KEY);
        if (!raw) return;
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === 'object') {
          if (typeof parsed.dockHeight === 'number' && parsed.dockHeight >= 112 && parsed.dockHeight <= 320) {
            uiState.dockHeight = Math.min(216, parsed.dockHeight);
          }
          if (typeof parsed.inspectorWidth === 'number' && parsed.inspectorWidth >= 380) {
            uiState.inspectorWidth = clampInspectorWidth(parsed.inspectorWidth);
          }
        }
      } catch {
      }
    }

    function saveLayoutPrefs() {
      try {
        localStorage.setItem(LAYOUT_STORAGE_KEY, JSON.stringify({
          dockHeight: uiState.dockHeight,
          inspectorWidth: uiState.inspectorWidth,
        }));
      } catch {
      }
    }

    function applyLayoutPrefs() {
      const dock = document.getElementById('analyticsDock');
      const inspector = document.getElementById('inspectorPanel');
      if (window.innerWidth <= 900) {
        if (dock) {
          dock.classList.remove('is-compact', 'is-expanded');
          dock.style.height = '';
          dock.style.flexBasis = '';
        }
        if (inspector) {
          inspector.style.width = '';
          inspector.style.flexBasis = '';
        }
        return;
      }
      const effectiveInspectorWidth = clampInspectorWidth(uiState.inspectorWidth);
      if (inspector) {
        inspector.style.flexBasis = effectiveInspectorWidth + 'px';
        inspector.style.width = effectiveInspectorWidth + 'px';
      }
      const effectiveDockHeight = clampDockHeight(uiState.dockHeight);
      if (dock) {
        dock.classList.toggle('is-compact', effectiveDockHeight < 162);
        dock.classList.toggle('is-expanded', effectiveDockHeight >= 188);
        dock.style.flexBasis = effectiveDockHeight + 'px';
        dock.style.height = effectiveDockHeight + 'px';
      }
    }

    function getScopedNodes(state) {
      const all = Array.isArray(state.nodes) ? state.nodes : [];
      if (uiState.selectedSpec === 'all') {
        return all;
      }
      return all.filter((n) => (n.specGroup || 'standalone') === uiState.selectedSpec);
    }

    function getChainSet(nodes, startId) {
      const nodeById = new Map();
      for (const n of nodes) {
        nodeById.set(n.id, n);
      }
      const chain = new Set();
      if (!nodeById.has(startId)) return chain;
      chain.add(startId);

      const upQueue = [startId];
      for (let i = 0; i < upQueue.length; i += 1) {
        const cur = nodeById.get(upQueue[i]);
        if (!cur) continue;
        for (const dep of cur.blockedBy || []) {
          if (nodeById.has(dep) && !chain.has(dep)) {
            chain.add(dep);
            upQueue.push(dep);
          }
        }
      }

      const downQueue = [startId];
      for (let i = 0; i < downQueue.length; i += 1) {
        const cur = nodeById.get(downQueue[i]);
        if (!cur) continue;
        for (const next of cur.blocks || []) {
          if (nodeById.has(next) && !chain.has(next)) {
            chain.add(next);
            downQueue.push(next);
          }
        }
      }

      return chain;
    }

    function computeComponentRanks(nodes, edges) {
      const adj = new Map();
      for (const n of nodes) {
        adj.set(n.id, []);
      }
      for (const e of edges) {
        if (adj.has(e.from) && adj.has(e.to)) {
          adj.get(e.from).push(e.to);
          adj.get(e.to).push(e.from);
        }
      }

      const visited = new Set();
      const compRank = new Map();
      let nextComp = 0;

      for (const n of nodes) {
        if (visited.has(n.id)) continue;
        const queue = [n.id];
        visited.add(n.id);
        for (let i = 0; i < queue.length; i += 1) {
          const cur = queue[i];
          compRank.set(cur, nextComp);
          for (const nb of adj.get(cur) || []) {
            if (!visited.has(nb)) {
              visited.add(nb);
              queue.push(nb);
            }
          }
        }
        nextComp += 1;
      }

      return compRank;
    }

    function getVisibleDagData(state) {
      let visibleNodes = getScopedNodes(state);
      if (uiState.focusChain && uiState.selectedId && visibleNodes.some((n) => n.id === uiState.selectedId)) {
        const chainSet = getChainSet(visibleNodes, uiState.selectedId);
        visibleNodes = visibleNodes.filter((n) => chainSet.has(n.id));
      }

      const visibleSet = new Set(visibleNodes.map((n) => n.id));
      const visibleEdges = (state.edges || []).filter((e) => visibleSet.has(e.from) && visibleSet.has(e.to));

      const specOrder = new Map();
      (state.specs || []).forEach((s, idx) => {
        specOrder.set(s.id, idx);
      });

      const compRank = computeComponentRanks(visibleNodes, visibleEdges);

      const minLayer = visibleNodes.reduce((min, n) => Math.min(min, n.layer || 0), Infinity);
      const layerOffset = Number.isFinite(minLayer) ? minLayer : 0;
      const buckets = new Map();

      for (const n of visibleNodes) {
        const col = Math.max(0, (n.layer || 0) - layerOffset);
        if (!buckets.has(col)) {
          buckets.set(col, []);
        }
        buckets.get(col).push(n);
      }

      const sortedCols = Array.from(buckets.keys()).sort((a, b) => a - b);
      const layers = sortedCols.map((col) => {
        const list = buckets.get(col);
        list.sort((a, b) => {
          const sa = specOrder.has(a.specGroup || 'standalone') ? specOrder.get(a.specGroup || 'standalone') : 9999;
          const sb = specOrder.has(b.specGroup || 'standalone') ? specOrder.get(b.specGroup || 'standalone') : 9999;
          if (sa !== sb) return sa - sb;
          const ca = compRank.get(a.id) ?? 9999;
          const cb = compRank.get(b.id) ?? 9999;
          if (ca !== cb) return ca - cb;
          return a.id.localeCompare(b.id);
        });
        return {
          layer: col,
          ticketIds: list.map((n) => n.id),
        };
      });

      return { nodes: visibleNodes, edges: visibleEdges, layers };
    }

    function statusSvgIcon(status, strokeColor) {
      const s = 'fill="none" stroke="' + strokeColor + '" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"';
      if (isDoneStatus(status)) {
        return '<path ' + s + ' d="M-6 0.5 L-2 4.5 L6.5 -4.5" />';
      }
      if (status === 'in-progress') {
        return '<polygon ' + s + ' points="1 -7 -5 1 0 1 -1 7 5 -1 0 -1 1 -7" />';
      }
      if (status === 'in-review') {
        return '<path ' + s + ' d="M-7 0 C-5 -4.5 5 -4.5 7 0 C5 4.5 -5 4.5 -7 0 Z" /><circle cx="0" cy="0" r="2.2" ' + s + ' />';
      }
      if (status === 'blocked') {
        return '<rect x="-5" y="-1" width="10" height="7" rx="1.8" ' + s + ' /><path ' + s + ' d="M-3 -1 V-3.5 A3 3 0 0 1 3 -3.5 V-1" />';
      }
      if (status === 'failed') {
        return '<path ' + s + ' d="M0 -6.5 L6.5 5.5 H-6.5 Z" /><line x1="0" y1="-2" x2="0" y2="1.5" ' + s + ' /><circle cx="0" cy="3.8" r="0.6" fill="' + strokeColor + '" />';
      }
      return '<polygon ' + s + ' points="-3.5 -5 5.5 0 -3.5 5 -3.5 -5" />';
    }

    function applyViewportTransform() {
      const g = document.getElementById('dagViewport');
      if (g) {
        g.setAttribute('transform', 'translate(' + uiState.panX.toFixed(1) + ',' + uiState.panY.toFixed(1) + ') scale(' + uiState.zoom.toFixed(3) + ')');
      }
      const svg = document.getElementById('dagSvg');
      if (svg) {
        svg.classList.toggle('zoom-compact', uiState.zoom < 0.65);
      }
    }

    function fitView() {
      const viewport = document.getElementById('canvasViewport');
      if (!viewport) return;
      const rect = viewport.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const b = uiState.graphBounds;
      const gw = Math.max(220, b.maxX - b.minX);
      const gh = Math.max(160, b.maxY - b.minY);
      const padX = 48;
      const padTop = 62;
      const padBottom = 56;
      const availW = Math.max(160, rect.width - padX * 2);
      const availH = Math.max(120, rect.height - padTop - padBottom);
      const scale = Math.min(1.15, Math.max(0.30, Math.min(availW / gw, availH / gh)));
      uiState.zoom = scale;
      uiState.panX = padX + (availW - gw * scale) / 2 - b.minX * scale;
      uiState.panY = padTop + (availH - gh * scale) / 2 - b.minY * scale;
      uiState.hasFitted = true;
      applyViewportTransform();
    }

    function centerOnNode(ticketId) {
      const pos = uiState.nodePositions.get(ticketId);
      const viewport = document.getElementById('canvasViewport');
      if (!pos || !viewport) return;
      const rect = viewport.getBoundingClientRect();
      uiState.panX = rect.width * 0.5 - pos.cx * uiState.zoom;
      uiState.panY = rect.height * 0.48 - pos.cy * uiState.zoom;
      applyViewportTransform();
    }

    function ensureSelection(state) {
      const scopedNodes = getScopedNodes(state);
      if (scopedNodes.length === 0) {
        uiState.selectedId = null;
        return;
      }
      if (uiState.selectedId && scopedNodes.some((n) => n.id === uiState.selectedId)) {
        return;
      }
      const active = scopedNodes.find((n) => n.effectiveStatus === 'in-progress')
        || scopedNodes.find((n) => n.effectiveStatus === 'in-review')
        || scopedNodes.find((n) => n.onCriticalPath)
        || scopedNodes[0];
      uiState.selectedId = active ? active.id : null;
    }

    function renderControls(state) {
      const scopedNodes = getScopedNodes(state);
      const scopedDone = scopedNodes.filter((n) => isDoneStatus(n.effectiveStatus)).length;
      const scopedPct = scopedNodes.length > 0 ? Math.round((scopedDone / scopedNodes.length) * 100) : 0;

      const select = document.getElementById('sourceSelect');
      const sources = Array.isArray(state.sources) ? state.sources : [];
      const sig = sources.map((s) => s.id + '::' + s.label).join('||');
      if (sig !== uiState.lastSourcesSignature) {
        uiState.lastSourcesSignature = sig;
        select.innerHTML = sources
          .map((s) => '<option value="' + escapeHtml(s.id) + '">' + escapeHtml(s.label) + '</option>')
          .join('');
      }
      const nextSource = state.activeSource || 'current';
      uiState.selectedSource = nextSource;
      if (select.value !== nextSource) {
        select.value = nextSource;
      }

      const specSelect = document.getElementById('specSelect');
      const specs = Array.isArray(state.specs) ? state.specs : [];
      const totalCount = (state.nodes || []).length;
      const specSig = totalCount + '||' + specs.map((s) => s.id + ':' + s.count + ':' + s.doneCount).join('||');
      if (specSig !== uiState.lastSpecsSignature) {
        uiState.lastSpecsSignature = specSig;
        const options = ['<option value="all">All Topics (' + totalCount + ')</option>'];
        for (const sp of specs) {
          options.push('<option value="' + escapeHtml(sp.id) + '">' + escapeHtml(sp.label) + ' (' + sp.count + ')</option>');
        }
        specSelect.innerHTML = options.join('');
      }
      if (uiState.selectedSpec !== 'all' && !specs.some((s) => s.id === uiState.selectedSpec)) {
        uiState.selectedSpec = 'all';
      }
      if (specSelect.value !== uiState.selectedSpec) {
        specSelect.value = uiState.selectedSpec;
      }

      document.getElementById('btnCritical').classList.toggle('active', uiState.highlightCritical);
      document.getElementById('btnFocusChain').classList.toggle('active', uiState.focusChain);

      const livePill = document.getElementById('livePill');
      const liveLabel = document.getElementById('liveLabel');
      const pauseBtn = document.getElementById('btnPause');
      if (uiState.offline) {
        livePill.className = 'live-pill offline';
        liveLabel.innerHTML = '<span class="live-pct">Offline</span>';
      } else if (uiState.paused) {
        livePill.className = 'live-pill paused';
        liveLabel.innerHTML = '<span class="live-prefix">Paused · </span><span class="live-pct">' + scopedPct + '%</span>';
      } else {
        livePill.className = 'live-pill';
        liveLabel.innerHTML = '<span class="live-prefix">Live · </span><span class="live-pct">' + scopedPct + '%</span>';
      }

      pauseBtn.title = uiState.paused ? 'Resume Live Polling' : 'Pause Live Polling';
      pauseBtn.innerHTML = uiState.paused
        ? '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><polygon points="6 4 20 12 6 20 6 4"/></svg>'
        : '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg>';
    }

    function getTopicLegendMaxVisible(width) {
      if (!width || width <= 0) return 3;
      if (width <= 520) return 1;
      if (width <= 780) return 2;
      return 3;
    }

    function closeTopicsPopover() {
      uiState.topicsPopoverOpen = false;
      uiState.topicsPopoverQuery = '';
      const pop = document.getElementById('topicsPopover');
      if (pop) pop.classList.remove('open');
      const moreBtn = document.getElementById('btnMoreTopics');
      if (moreBtn) {
        moreBtn.classList.remove('active');
        moreBtn.setAttribute('aria-expanded', 'false');
      }
    }

    function renderTopicsPopoverList(specs) {
      const listEl = document.getElementById('topicsPopoverList');
      if (!listEl) return;
      const query = uiState.topicsPopoverQuery.trim().toLowerCase();
      const filtered = query
        ? specs.filter((sp) => (sp.label || '').toLowerCase().includes(query) || (sp.id || '').toLowerCase().includes(query))
        : specs;

      if (filtered.length === 0) {
        listEl.innerHTML = '<div class="topics-popover-empty">No matching topics</div>';
        return;
      }

      listEl.innerHTML = filtered.map((sp) => {
        const isActive = uiState.selectedSpec === sp.id;
        return (
          '<button type="button" class="topics-popover-item' + (isActive ? ' active' : '') + '" data-topic-popover-pick="' + escapeHtml(sp.id) + '" title="' + escapeHtml(sp.label) + ' (' + sp.doneCount + '/' + sp.count + ' done)">' +
          '<span class="topics-popover-dot" style="background:' + escapeHtml(sp.color || '#7a7a85') + '"></span>' +
          '<span class="topics-popover-name">' + escapeHtml(sp.label) + '</span>' +
          '<span class="topics-popover-badge">' + sp.doneCount + '/' + sp.count + '</span>' +
          '</button>'
        );
      }).join('');

      listEl.querySelectorAll('[data-topic-popover-pick]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const next = btn.getAttribute('data-topic-popover-pick') || 'all';
          uiState.selectedSpec = (uiState.selectedSpec === next && next !== 'all') ? 'all' : next;
          uiState.hasFitted = false;
          closeTopicsPopover();
          renderAll();
        });
      });
    }

    function renderTopicsPopover(state, hasOverflow, focusFilter) {
      const pop = document.getElementById('topicsPopover');
      if (!pop) return;
      const specs = Array.isArray(state && state.specs) ? state.specs : [];
      if (!uiState.topicsPopoverOpen || !hasOverflow) {
        closeTopicsPopover();
        return;
      }

      const showFilter = specs.length > 6;
      const existingFilter = pop.querySelector('#topicsPopoverFilter');
      const existingList = pop.querySelector('#topicsPopoverList');

      if (!existingList || Boolean(existingFilter) !== showFilter) {
        pop.innerHTML =
          (showFilter
            ? '<div class="topics-popover-search"><input type="text" class="topics-popover-filter" id="topicsPopoverFilter" placeholder="Filter topics..." autocomplete="off" spellcheck="false" /></div>'
            : '') +
          '<div class="topics-popover-list" id="topicsPopoverList"></div>';
        const filterInput = pop.querySelector('#topicsPopoverFilter');
        if (filterInput) {
          filterInput.value = uiState.topicsPopoverQuery;
          filterInput.addEventListener('input', (e) => {
            uiState.topicsPopoverQuery = e.currentTarget.value;
            renderTopicsPopoverList(Array.isArray(uiState.data && uiState.data.specs) ? uiState.data.specs : []);
          });
          filterInput.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') {
              e.stopPropagation();
              closeTopicsPopover();
              const moreBtn = document.getElementById('btnMoreTopics');
              if (moreBtn) moreBtn.focus();
            }
          });
        }
      } else if (existingFilter && document.activeElement !== existingFilter) {
        existingFilter.value = uiState.topicsPopoverQuery;
      }

      renderTopicsPopoverList(specs);
      pop.classList.add('open');

      if (focusFilter) {
        const filterInput = pop.querySelector('#topicsPopoverFilter');
        if (filterInput) filterInput.focus();
      }
    }

    function renderTopicLegend(state) {
      const pillsEl = document.getElementById('topicLegendPills');
      const summaryEl = document.getElementById('statusSummaryPill');
      const canvasShell = document.getElementById('canvasShell');
      const specs = Array.isArray(state.specs) ? state.specs : [];
      const totalCount = (state.nodes || []).length;
      const shellWidth = canvasShell ? canvasShell.clientWidth : 0;
      const maxVisible = getTopicLegendMaxVisible(shellWidth);

      let visibleSpecs = specs.slice(0, maxVisible);
      if (specs.length > maxVisible && uiState.selectedSpec !== 'all') {
        const activeInVisible = visibleSpecs.some((sp) => sp.id === uiState.selectedSpec);
        if (!activeInVisible) {
          const activeSpec = specs.find((sp) => sp.id === uiState.selectedSpec);
          if (activeSpec) {
            visibleSpecs[maxVisible - 1] = activeSpec;
          }
        }
      }
      const visibleIds = new Set(visibleSpecs.map((sp) => sp.id));
      const overflowSpecs = specs.filter((sp) => !visibleIds.has(sp.id));

      const pills = [
        '<button type="button" class="topic-chip' + (uiState.selectedSpec === 'all' ? ' active' : '') + '" data-topic-filter="all">' +
        '<span>All Topics</span><span class="topic-chip-count">' + totalCount + '</span></button>'
      ];

      for (const sp of visibleSpecs) {
        const isActive = uiState.selectedSpec === sp.id;
        pills.push(
          '<button type="button" class="topic-chip' + (isActive ? ' active' : '') + '" data-topic-filter="' + escapeHtml(sp.id) + '" title="' + escapeHtml(sp.label) + ' (' + sp.doneCount + '/' + sp.count + ' done)">' +
          '<span class="topic-chip-dot" style="background:' + escapeHtml(sp.color || '#7a7a85') + '"></span>' +
          '<span class="topic-chip-label">' + escapeHtml(sp.label) + '</span>' +
          '<span class="topic-chip-count">' + sp.count + '</span>' +
          '</button>'
        );
      }

      if (overflowSpecs.length > 0) {
        pills.push(
          '<button type="button" class="topic-more-btn' + (uiState.topicsPopoverOpen ? ' active' : '') + '" id="btnMoreTopics" aria-haspopup="true" aria-expanded="' + (uiState.topicsPopoverOpen ? 'true' : 'false') + '">' +
          '+' + overflowSpecs.length + ' more</button>'
        );
      }

      pillsEl.innerHTML = pills.join('');
      pillsEl.querySelectorAll('[data-topic-filter]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const next = btn.getAttribute('data-topic-filter') || 'all';
          uiState.selectedSpec = (uiState.selectedSpec === next && next !== 'all') ? 'all' : next;
          uiState.hasFitted = false;
          closeTopicsPopover();
          renderAll();
        });
      });

      const moreBtn = document.getElementById('btnMoreTopics');
      if (moreBtn) {
        moreBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          if (uiState.topicsPopoverOpen) {
            closeTopicsPopover();
          } else {
            uiState.topicsPopoverOpen = true;
            uiState.topicsPopoverQuery = '';
            moreBtn.classList.add('active');
            moreBtn.setAttribute('aria-expanded', 'true');
            renderTopicsPopover(uiState.data, true, true);
          }
        });
      }

      renderTopicsPopover(state, overflowSpecs.length > 0, false);

      const scoped = getScopedNodes(state);
      let doneCnt = 0;
      let activeCnt = 0;
      let readyCnt = 0;
      let blockedCnt = 0;
      let failedCnt = 0;
      for (const n of scoped) {
        if (isDoneStatus(n.effectiveStatus)) doneCnt += 1;
        else if (n.effectiveStatus === 'in-progress' || n.effectiveStatus === 'in-review') activeCnt += 1;
        else if (n.effectiveStatus === 'failed') failedCnt += 1;
        else if (n.effectiveStatus === 'blocked') blockedCnt += 1;
        else readyCnt += 1;
      }

      if (scoped.length === 0) {
        summaryEl.innerHTML = '<span class="status-stat"><span class="status-stat-dot" style="background:#6f6f78"></span>0 tickets</span>';
        return;
      }

      const statParts = [
        '<span class="status-stat' + (doneCnt === 0 ? ' is-zero' : '') + '"><span class="status-stat-dot" style="background:#7ec8a0"></span>' + doneCnt + ' done</span>',
        '<span class="status-stat' + (activeCnt === 0 ? ' is-zero' : '') + '"><span class="status-stat-dot" style="background:#a3d5f5"></span>' + activeCnt + ' active</span>',
        '<span class="status-stat' + (readyCnt === 0 ? ' is-zero' : '') + '"><span class="status-stat-dot" style="background:#d4d4dc"></span>' + readyCnt + ' ready</span>',
        '<span class="status-stat' + (blockedCnt === 0 ? ' is-zero' : '') + '"><span class="status-stat-dot" style="background:#6f6f78"></span>' + blockedCnt + ' blocked</span>',
      ];
      if (failedCnt > 0) {
        statParts.push('<span class="status-stat" style="color:#e27878"><span class="status-stat-dot" style="background:#e27878"></span>' + failedCnt + ' failed</span>');
      }
      summaryEl.innerHTML = statParts.join('');
    }

    function renderDag(state) {
      const viewport = document.getElementById('canvasViewport');
      const dagData = getVisibleDagData(state);
      const visibleNodes = dagData.nodes;
      const visibleEdges = dagData.edges;
      const layers = dagData.layers;

      if (!visibleNodes || visibleNodes.length === 0) {
        viewport.innerHTML =
          '<div class="empty-state">' +
          '<div class="empty-card">' +
          '<h2>No Vertical-Slice Tickets Found</h2>' +
          '<p>Directory <code>' + escapeHtml(state.project.ticketsDir) + '</code> does not contain matching ticket files yet.</p>' +
          '<div class="empty-flow"><code>/aw-grill-me</code><span>&rarr;</span><code>/aw-to-spec</code><span>&rarr;</span><code>/aw-to-tickets</code></div>' +
          '</div></div>';
        return;
      }

      const R = 24;
      const R_OUTER = 28;
      const colStep = 228;
      const rowStep = 108;

      const nodeById = new Map();
      for (const n of visibleNodes) {
        nodeById.set(n.id, n);
      }

      let maxRows = 1;
      for (const group of layers) {
        maxRows = Math.max(maxRows, group.ticketIds.length);
      }
      const totalHeight = Math.max(1, maxRows - 1) * rowStep;

      const positions = new Map();
      let minX = Infinity;
      let minY = Infinity;
      let maxX = -Infinity;
      let maxY = -Infinity;

      layers.forEach((group, colIdx) => {
        const colHeight = Math.max(0, group.ticketIds.length - 1) * rowStep;
        const startY = (totalHeight - colHeight) / 2;
        group.ticketIds.forEach((tid, rowIdx) => {
          const cx = colIdx * colStep;
          const cy = startY + rowIdx * rowStep;
          positions.set(tid, { cx, cy });
          minX = Math.min(minX, cx - 104);
          minY = Math.min(minY, cy - R_OUTER - 8);
          maxX = Math.max(maxX, cx + 104);
          maxY = Math.max(maxY, cy + 72);
        });
      });

      uiState.nodePositions = positions;
      uiState.graphBounds = { minX, minY, maxX, maxY };

      const compactCls = uiState.zoom < 0.65 ? ' zoom-compact' : '';
      const svgParts = [];
      svgParts.push('<svg class="dag-svg' + compactCls + '" id="dagSvg">');
      svgParts.push('<g id="dagViewport" transform="translate(' + uiState.panX.toFixed(1) + ',' + uiState.panY.toFixed(1) + ') scale(' + uiState.zoom.toFixed(3) + ')">');

      const edgePills = [];
      for (const edge of visibleEdges) {
        const fromPos = positions.get(edge.from);
        const toPos = positions.get(edge.to);
        if (!fromPos || !toPos) continue;
        const toNode = nodeById.get(edge.to);
        const edgeColor = edge.topicColor || '#7a7a85';

        const x1 = fromPos.cx + R + 5;
        const y1 = fromPos.cy;
        const x2 = toPos.cx - R - 5;
        const y2 = toPos.cy;
        const mx = (x1 + x2) / 2;
        const d = 'M ' + x1 + ' ' + y1 + ' C ' + mx + ' ' + y1 + ', ' + mx + ' ' + y2 + ', ' + x2 + ' ' + y2;

        const connectedToSelected = uiState.selectedId && (edge.from === uiState.selectedId || edge.to === uiState.selectedId);
        const isAccent = (uiState.highlightCritical && edge.onCriticalPath) || connectedToSelected;
        const isDim = uiState.highlightCritical && !edge.onCriticalPath;
        const strokeOpacity = isAccent ? '0.88' : (edge.onCriticalPath ? '0.52' : '0.32');

        const cls = 'edge-path' + (isAccent ? ' accent' : '') + (isDim ? ' dimmed' : '');
        svgParts.push('<path class="' + cls + '" d="' + d + '" stroke="' + escapeHtml(edgeColor) + '" stroke-opacity="' + strokeOpacity + '" />');

        let pillText = '';
        if (toNode && toNode.mode === 'hitl') {
          pillText = 'HITL';
        } else if (toNode && toNode.effectiveStatus === 'blocked') {
          pillText = 'blocked';
        } else if (uiState.highlightCritical && edge.onCriticalPath) {
          pillText = 'critical';
        }

        if (pillText) {
          const px = 0.5 * (x1 + x2);
          const py = 0.5 * (y1 + y2);
          edgePills.push({ x: px, y: py, text: pillText, dimmed: isDim, color: edgeColor, accent: isAccent });
        }
      }

      for (const pill of edgePills) {
        const w = Math.max(44, pill.text.length * 6.5 + 16);
        const h = 20;
        const stroke = pill.accent ? hexToRgba(pill.color, 0.55) : '#323237';
        const textFill = pill.accent ? pill.color : '#a8a8b2';
        svgParts.push(
          '<g class="edge-pill-group' + (pill.dimmed ? ' dimmed' : '') + '">' +
          '<rect x="' + (pill.x - w / 2).toFixed(1) + '" y="' + (pill.y - h / 2).toFixed(1) + '" width="' + w.toFixed(1) + '" height="' + h + '" rx="10" fill="#18181b" stroke="' + stroke + '" stroke-width="1" />' +
          '<text x="' + pill.x.toFixed(1) + '" y="' + (pill.y + 3.5).toFixed(1) + '" text-anchor="middle" fill="' + textFill + '" font-family="ui-monospace, monospace" font-size="10">' + escapeHtml(pill.text) + '</text>' +
          '</g>'
        );
      }

      for (const node of visibleNodes) {
        const pos = positions.get(node.id);
        if (!pos) continue;
        const isFailed = node.effectiveStatus === 'failed';
        const isActive = node.effectiveStatus === 'in-progress' || node.effectiveStatus === 'in-review';
        const isSelected = uiState.selectedId === node.id;
        const isDim = uiState.highlightCritical && !node.onCriticalPath;

        const tColor = isFailed ? '#e27878' : (node.topicColor || '#7a7a85');
        const stColor = statusColor(node.effectiveStatus);
        const circleFill = isActive ? hexToRgba(tColor, 0.24) : hexToRgba(tColor, 0.11);
        const innerRingStroke = isSelected ? '#f2f2f4' : tColor;
        const outerRingStroke = isSelected ? 'rgba(242,242,244,0.38)' : hexToRgba(tColor, isActive ? 0.55 : 0.24);
        const iconStroke = isFailed ? '#e27878' : (isActive ? '#f2f2f4' : tColor);

        let subtitle = node.effectiveStatus + ' · ' + node.mode.toUpperCase();
        if (node.runtime) {
          const limit = node.runtime.smart_zone_limit || state.project.smartZoneLimitTokens || 100000;
          const used = Number(node.runtime.context_tokens) || 0;
          subtitle = used > 0
            ? node.runtime.phase + ' · ' + formatTokensK(used) + '/' + formatTokensK(limit)
            : node.runtime.phase + ' · ' + node.mode.toUpperCase();
        } else if (node.checklist && node.checklist.total > 0) {
          subtitle += ' · ' + node.checklist.completed + '/' + node.checklist.total;
        }

        svgParts.push('<g class="node-group' + (isDim ? ' dimmed' : '') + '" data-ticket-id="' + escapeHtml(node.id) + '" transform="translate(' + pos.cx + ',' + pos.cy + ')">');
        if (isActive) {
          svgParts.push('<circle class="pulse-ring" cx="0" cy="0" r="33" fill="none" stroke="' + escapeHtml(tColor) + '" stroke-width="2.2" />');
        }
        svgParts.push('<circle cx="0" cy="0" r="' + R_OUTER + '" fill="none" stroke="' + outerRingStroke + '" stroke-width="1.2" />');
        svgParts.push('<circle cx="0" cy="0" r="' + R + '" fill="#161619" />');
        svgParts.push('<circle cx="0" cy="0" r="' + R + '" fill="' + circleFill + '" stroke="' + innerRingStroke + '" stroke-width="' + (isSelected ? '2.1' : '1.5') + '" />');
        svgParts.push(statusSvgIcon(node.effectiveStatus, iconStroke));
        svgParts.push('<circle cx="17" cy="17" r="4.2" fill="' + stColor + '" stroke="#121214" stroke-width="1.8" />');
        svgParts.push('<text class="node-title" x="0" y="43" text-anchor="middle">' + escapeHtml(truncateText(node.title, 32)) + '</text>');
        svgParts.push('<text class="node-sub" x="0" y="58" text-anchor="middle">' + escapeHtml(truncateText(subtitle, 24)) + '</text>');
        svgParts.push('</g>');
      }

      svgParts.push('</g></svg>');
      viewport.innerHTML = svgParts.join('');

      viewport.querySelectorAll('.node-group').forEach((el) => {
        el.addEventListener('click', (ev) => {
          ev.stopPropagation();
          uiState.selectedId = el.getAttribute('data-ticket-id');
          renderAll();
        });
      });

      if (!uiState.hasFitted) {
        fitView();
      }
    }

    function getActiveProcesses(state) {
      const nodes = Array.isArray(state.nodes) ? state.nodes : [];
      const active = [];
      for (const n of nodes) {
        const hasWt = Boolean(n.worktree);
        const rtPhase = n.runtime && n.runtime.phase ? String(n.runtime.phase).toLowerCase() : '';
        const isLivePhase = Boolean(rtPhase && rtPhase !== 'done' && rtPhase !== 'verified' && rtPhase !== 'idle');
        const isLiveStatus = n.effectiveStatus === 'in-progress' || n.effectiveStatus === 'in-review';
        if (hasWt || isLivePhase || isLiveStatus) {
          active.push(n);
        }
      }
      return active;
    }

    function renderAnalyticsDock(state) {
      const m = state.metrics || {};
      const project = state.project || {};
      const specs = Array.isArray(state.specs) ? state.specs : [];
      const layersCount = (state.dag && Array.isArray(state.dag.layers)) ? state.dag.layers.length : 0;

      document.getElementById('projectNamePill').textContent = project.name || 'workspace';

      const stackEl = document.getElementById('stackPills');
      const stack = Array.isArray(project.stack) ? project.stack.slice(0, 5) : [];
      stackEl.innerHTML = stack.map((item) => '<span class="stack-pill">' + escapeHtml(item) + '</span>').join('');

      const activeProcs = getActiveProcesses(state);
      const badgeEl = document.getElementById('activeProcBadge');
      const countEl = document.getElementById('activeProcCount');
      badgeEl.classList.toggle('busy', activeProcs.length > 0);
      countEl.textContent = activeProcs.length + ' active';

      const compCls = m.complexityLabel === 'High' ? 'amber' : (m.complexityLabel === 'Medium' ? 'accent' : 'mint');
      const wtCls = (m.activeWorktreesCount || 0) > 0 ? 'accent' : '';
      const topicDotsHtml = specs.slice(0, 6).map((sp) =>
        '<span class="kpi-dot" style="background:' + escapeHtml(sp.color || '#7a7a85') + '" title="' + escapeHtml(sp.label) + '"></span>'
      ).join('');

      const kpiHtml = [
        '<div class="kpi-tile"><span class="kpi-label">Complexity</span><div class="kpi-val-row"><span class="kpi-val ' + compCls + '">' + escapeHtml(m.complexityLabel || 'Low') + ' · ' + (m.complexityScore || 0) + '</span></div></div>',
        '<div class="kpi-tile"><span class="kpi-label">Critical Path</span><div class="kpi-val-row"><span class="kpi-val accent">' + (m.criticalPathLength || 0) + ' steps</span></div></div>',
        '<div class="kpi-tile"><span class="kpi-label">Max Parallel</span><div class="kpi-val-row"><span class="kpi-val">' + (m.maxParallelism || 0) + ' · ' + layersCount + ' waves</span></div></div>',
        '<div class="kpi-tile"><span class="kpi-label">Worktrees</span><div class="kpi-val-row"><span class="kpi-val ' + wtCls + '">' + (m.activeWorktreesCount || 0) + ' / ' + (project.maxParallelWorktrees || 3) + '</span></div></div>',
        '<div class="kpi-tile"><span class="kpi-label">AFK / HITL</span><div class="kpi-val-row"><span class="kpi-val">' + (m.afkCount || 0) + ' / ' + (m.hitlCount || 0) + '</span></div></div>',
        '<div class="kpi-tile"><span class="kpi-label">Topics</span><div class="kpi-val-row"><span class="kpi-val">' + specs.length + ' active</span><span class="kpi-dots">' + topicDotsHtml + '</span></div></div>',
      ].join('');
      document.getElementById('kpiRow').innerHTML = kpiHtml;

      const stripEl = document.getElementById('activeProcessesStrip');
      if (activeProcs.length === 0) {
        const done = m.doneTickets || 0;
        const total = m.totalTickets || 0;
        stripEl.innerHTML =
          '<div class="proc-idle-bar">' +
          '<span class="proc-idle-dot"></span>' +
          '<span>All workers idle · ' + done + ' / ' + total + ' tickets completed · Ready for next /aw-implement run</span>' +
          '</div>';
        return;
      }

      stripEl.innerHTML = activeProcs.map((n) => {
        const rt = n.runtime || null;
        const phase = rt && rt.phase ? rt.phase : n.effectiveStatus;
        const parts = ['<span class="proc-pill-phase">' + escapeHtml(phase) + '</span>'];
        if (rt && rt.attempt > 0) {
          parts.push('<span class="proc-pill-meta">#' + rt.attempt + (rt.max_attempts ? '/' + rt.max_attempts : '') + '</span>');
        }
        if (rt && rt.context_tokens > 0) {
          const lim = rt.smart_zone_limit || project.smartZoneLimitTokens || 100000;
          parts.push('<span class="proc-pill-meta">' + formatTokensK(rt.context_tokens) + '/' + formatTokensK(lim) + '</span>');
        }
        return '<button class="proc-pill" data-focus-ticket="' + escapeHtml(n.id) + '" title="' + escapeHtml(n.id + ' · ' + phase) + '">' +
          '<span class="proc-pill-dot" style="background:' + escapeHtml(n.topicColor || '#a3d5f5') + '"></span>' +
          '<span class="proc-pill-text">' +
          '<span>' + escapeHtml(n.id) + '</span>' +
          ' <span class="proc-pill-meta">·</span> ' +
          parts.join(' <span class="proc-pill-meta">·</span> ') +
          '</span>' +
          '</button>';
      }).join('');

      stripEl.querySelectorAll('[data-focus-ticket]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const targetId = btn.getAttribute('data-focus-ticket');
          if (!targetId) return;
          uiState.selectedId = targetId;
          uiState.inspectorTab = 'stream';
          renderAll();
          centerOnNode(targetId);
        });
      });
    }

    function stripDuplicatedSpecBody(body) {
      if (!body) return '';
      const lines = String(body).split(/\\r?\\n/);
      const kept = [];
      let strippedTopHeading = false;
      for (let i = 0; i < lines.length; i += 1) {
        const line = lines[i];
        const trimmed = line.trim();
        if (!strippedTopHeading && /^#\\s+/.test(trimmed)) {
          strippedTopHeading = true;
          continue;
        }
        if (/^#{2,3}\\s+.*(?:acceptance\\s+criteria|seam\\s+tests)/i.test(trimmed)) {
          continue;
        }
        if (/^-\\s+\\[[ xX]\\]\\s+/.test(trimmed)) {
          continue;
        }
        kept.push(line);
      }
      return kept.join('\\n').replace(/\\n{3,}/g, '\\n\\n').trim();
    }

    function renderPhaseStepper(node) {
      const rtPhase = node.runtime && node.runtime.phase ? String(node.runtime.phase).toLowerCase() : '';
      let activeIdx = -1;
      let isFailed = node.effectiveStatus === 'failed' || rtPhase === 'failed';

      if (isDoneStatus(node.effectiveStatus) || rtPhase === 'done') {
        activeIdx = PHASE_STEPS.length - 1;
      } else if (rtPhase) {
        activeIdx = PHASE_STEPS.indexOf(rtPhase);
        if (activeIdx === -1 && isFailed) {
          activeIdx = 2;
        }
      } else if (node.effectiveStatus === 'in-review') {
        activeIdx = PHASE_STEPS.indexOf('reviewer');
      } else if (node.effectiveStatus === 'in-progress') {
        activeIdx = PHASE_STEPS.indexOf('implementer');
      }

      const items = [];
      for (let i = 0; i < PHASE_STEPS.length; i += 1) {
        const step = PHASE_STEPS[i];
        let cls = 'step-node';
        if (isFailed && i === activeIdx) {
          cls += ' failed';
        } else if (activeIdx >= 0 && i < activeIdx) {
          cls += ' done';
        } else if (activeIdx >= 0 && i === activeIdx) {
          cls += isDoneStatus(node.effectiveStatus) ? ' done' : ' active';
        }
        items.push('<span class="' + cls + '">' + escapeHtml(step) + '</span>');
        if (i < PHASE_STEPS.length - 1) {
          items.push('<span class="step-arrow">&rarr;</span>');
        }
      }
      return '<div class="phase-stepper">' + items.join('') + '</div>';
    }

    function roleDotColor(phase) {
      const p = String(phase || '').toLowerCase();
      if (p === 'orchestrator') return '#d4d4dc';
      if (p === 'explorer') return '#7cc4d4';
      if (p === 'implementer') return '#a3d5f5';
      if (p === 'tester' || p === 'commit' || p === 'done') return '#7ec8a0';
      if (p === 'ui-polisher') return '#f0a8c8';
      if (p === 'reviewer') return '#b79cf7';
      if (p === 'merger') return '#e5a972';
      if (p === 'security-auditor') return '#e288a8';
      if (p === 'web-performance-auditor') return '#c9b87c';
      if (p === 'failed') return '#e27878';
      return '#8b8b94';
    }

    function formatDurationSec(sec) {
      const n = Math.max(0, Math.round(Number(sec) || 0));
      if (n <= 0) return '';
      if (n < 60) return n + 's';
      const mins = Math.floor(n / 60);
      const rem = n % 60;
      return rem > 0 ? (mins + 'm ' + rem + 's') : (mins + 'm');
    }

    function computeClientSmartZoneStatus(tokens, limit) {
      const used = Number(tokens) || 0;
      const cap = Number(limit) > 0 ? Number(limit) : 100000;
      if (used <= 0) return 'unknown';
      if (used > cap) return 'overflow';
      if (used * 100 >= cap * 75) return 'warn';
      return 'ok';
    }

    function formatSmartZoneLabel(tokens, limit, status) {
      const used = Number(tokens) || 0;
      const cap = Number(limit) > 0 ? Number(limit) : 100000;
      if (used <= 0) return '';
      const base = formatTokensK(used) + '/' + formatTokensK(cap);
      return status === 'overflow' ? ('OVERFLOW ' + base) : base;
    }

    function bindDetailState(containerEl) {
      if (!containerEl) return;
      containerEl.querySelectorAll('details[data-detail-key]').forEach((el) => {
        el.addEventListener('toggle', () => {
          const key = el.getAttribute('data-detail-key');
          if (!key) return;
          if (el.open) {
            uiState.openDetails.add(key);
          } else {
            uiState.openDetails.delete(key);
          }
        });
      });
    }

    function renderStreamTab(node, state, bodyEl) {
      const parts = [];
      parts.push(renderPhaseStepper(node));

      const defaultLimit = (state && state.project && state.project.smartZoneLimitTokens) || 100000;
      const agentStats = Array.isArray(node.agentStats) ? node.agentStats : [];
      const activeStats = agentStats.filter((st) => st && (st.runs > 0 || st.maxContextTokens > 0 || st.status !== 'pending'));

      if (activeStats.length > 0) {
        const pills = activeStats.map((st) => {
          const szStatus = st.smartZoneStatus || computeClientSmartZoneStatus(st.maxContextTokens, st.smartZoneLimit || defaultLimit);
          const szText = formatSmartZoneLabel(st.maxContextTokens, st.smartZoneLimit || defaultLimit, szStatus);
          const isActiveFilter = uiState.streamAgentFilter === st.role;
          const pillCls = 'agent-sz-pill ' + escapeHtml(szStatus) + (isActiveFilter ? ' active-filter' : '');
          const dotCol = szStatus === 'overflow'
            ? '#e27878'
            : (szStatus === 'warn' ? '#e5a972' : (szStatus === 'ok' ? '#7ec8a0' : roleDotColor(st.role)));
          const label = szText ? (st.role + ' · ' + szText) : (st.role + ' · ' + st.status);
          return '<button type="button" class="' + pillCls + '" data-agent-filter="' + escapeHtml(st.role) + '">' +
            '<span class="agent-sz-dot" style="background:' + dotCol + '"></span>' +
            '<span>' + escapeHtml(label) + '</span>' +
            '</button>';
        });
        const clearBtn = uiState.streamAgentFilter
          ? '<button type="button" class="agent-sz-clear" id="btnClearAgentFilter">Clear</button>'
          : '';
        parts.push('<div class="agent-sz-strip">' + pills.join('') + clearBtn + '</div>');
      }

      const allEvents = Array.isArray(node.events) ? node.events : [];
      const indexedEvents = allEvents.map((ev, origIdx) => ({ ev, origIdx }));
      const filteredEvents = uiState.streamAgentFilter
        ? indexedEvents.filter(({ ev }) => {
            const f = uiState.streamAgentFilter;
            const fromA = String(ev.from_agent || ev.phase || '').toLowerCase();
            const toA = String(ev.to_agent || '').toLowerCase();
            const ph = String(ev.phase || '').toLowerCase();
            return fromA === f || toA === f || ph === f;
          })
        : indexedEvents;

      if (filteredEvents.length === 0) {
        const emptyMsg = uiState.streamAgentFilter
          ? ('No handoff events for ' + escapeHtml(uiState.streamAgentFilter) + ' on ' + escapeHtml(node.id) + '.')
          : ('No agent activity events recorded for ' + escapeHtml(node.id) + ' yet.');
        parts.push('<div class="muted-placeholder">' + emptyMsg + '</div>');
      } else {
        const cards = filteredEvents.map(({ ev, origIdx }) => {
          const phase = String(ev.phase || 'event').toLowerCase();
          const fromAgent = String(ev.from_agent || phase).toLowerCase();
          const toAgent = String(ev.to_agent || '').toLowerCase();
          const fromCls = 'role-badge ' + fromAgent.replace(/[^a-z0-9-]/g, '');
          const toCls = 'role-badge ' + toAgent.replace(/[^a-z0-9-]/g, '');
          const dotColor = roleDotColor(fromAgent);
          const tsLabel = '[' + formatClock(ev.ts) + ']';

          const roleHeaderHtml = toAgent && toAgent !== fromAgent
            ? '<span class="' + fromCls + '">' + escapeHtml(fromAgent) + '</span>' +
              '<span class="handoff-arrow">&rarr;</span>' +
              '<span class="' + toCls + '">' + escapeHtml(toAgent) + '</span>'
            : '<span class="' + fromCls + '">' + escapeHtml(fromAgent) + '</span>';

          const rightPills = [];
          const durStr = formatDurationSec(ev.duration_sec);
          if (durStr) {
            rightPills.push('<span class="worked-pill">Worked ' + escapeHtml(durStr) + '</span>');
          }
          if (Number(ev.context_tokens) > 0) {
            const limit = Number(ev.smart_zone_limit) > 0 ? Number(ev.smart_zone_limit) : defaultLimit;
            const szStatus = ev.smart_zone_status || computeClientSmartZoneStatus(ev.context_tokens, limit);
            const szLabel = formatSmartZoneLabel(ev.context_tokens, limit, szStatus);
            if (szLabel) {
              rightPills.push('<span class="sz-pill ' + escapeHtml(szStatus) + '">' + escapeHtml(szLabel) + '</span>');
            }
          }
          if (ev.verdict) {
            const vNorm = String(ev.verdict).toUpperCase().replace(/[^A-Z0-9_]/g, '');
            rightPills.push('<span class="verdict-badge ' + escapeHtml(vNorm) + '">' + escapeHtml(ev.verdict) + '</span>');
          }

          const metaBits = [];
          if (ev.attempt > 0) {
            metaBits.push('attempt ' + ev.attempt + (ev.max_attempts ? '/' + ev.max_attempts : ''));
          }
          const metaHtml = metaBits.length > 0
            ? '<div class="stream-meta-line">' + escapeHtml(metaBits.join(' · ')) + '</div>'
            : '';
          const detailKey = 'log:' + node.id + ':' + (ev.ts || origIdx) + ':' + phase + ':' + origIdx;
          const isOpen = uiState.openDetails.has(detailKey);
          const logHtml = ev.log_tail
            ? '<details class="stream-log event-log-details" data-detail-key="' + escapeHtml(detailKey) + '"' + (isOpen ? ' open' : '') + '><summary>Log output</summary><div class="md-body stream-log-md">' + renderMarkdown(ev.log_tail) + '</div></details>'
            : '';

          return '<div class="stream-card" style="--dot-color:' + dotColor + '">' +
            '<div class="stream-card-head">' +
            '<div class="stream-head-left">' +
            roleHeaderHtml +
            '<span class="stream-ts">' + escapeHtml(tsLabel) + '</span>' +
            '</div>' +
            (rightPills.length > 0 ? '<div class="stream-head-right">' + rightPills.join('') + '</div>' : '') +
            '</div>' +
            '<div class="stream-msg">' + renderInlineMarkdown(ev.message || ('Phase: ' + phase)) + '</div>' +
            metaHtml +
            logHtml +
            '</div>';
        });
        parts.push('<div class="stream-timeline">' + cards.join('') + '</div>');
      }

      bodyEl.innerHTML = parts.join('');
      bindDetailState(bodyEl);

      bodyEl.querySelectorAll('[data-agent-filter]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const role = btn.getAttribute('data-agent-filter');
          uiState.streamAgentFilter = uiState.streamAgentFilter === role ? null : role;
          renderInspector(state, true);
        });
      });

      const clearEl = document.getElementById('btnClearAgentFilter');
      if (clearEl) {
        clearEl.addEventListener('click', () => {
          uiState.streamAgentFilter = null;
          renderInspector(state, true);
        });
      }
    }

    function agentRoleSvgIcon(role, stroke) {
      const r = String(role || '').toLowerCase();
      if (r === 'orchestrator') {
        return '<circle cx="0" cy="-4.5" r="2.1" fill="none" stroke="' + stroke + '" stroke-width="1.5"/>' +
          '<circle cx="-4.8" cy="4.2" r="2.1" fill="none" stroke="' + stroke + '" stroke-width="1.5"/>' +
          '<circle cx="4.8" cy="4.2" r="2.1" fill="none" stroke="' + stroke + '" stroke-width="1.5"/>' +
          '<path d="M-1.3 -2.6 L-3.6 2.3 M1.3 -2.6 L3.6 2.3" fill="none" stroke="' + stroke + '" stroke-width="1.4" stroke-linecap="round"/>';
      }
      if (r === 'explorer') {
        return '<circle cx="-1.5" cy="-1.5" r="4.8" fill="none" stroke="' + stroke + '" stroke-width="1.6"/>' +
          '<line x1="2.2" y1="2.2" x2="6.2" y2="6.2" stroke="' + stroke + '" stroke-width="1.7" stroke-linecap="round"/>';
      }
      if (r === 'implementer') {
        return '<polyline points="-3,-4 -7,0 -3,4" fill="none" stroke="' + stroke + '" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>' +
          '<polyline points="3,-4 7,0 3,4" fill="none" stroke="' + stroke + '" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>' +
          '<line x1="1.2" y1="-5" x2="-1.2" y2="5" stroke="' + stroke + '" stroke-width="1.5" stroke-linecap="round"/>';
      }
      if (r === 'tester') {
        return '<polyline points="-5.5,0.5 -1.8,4.2 5.8,-4.2" fill="none" stroke="' + stroke + '" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>';
      }
      if (r === 'ui-polisher') {
        return '<path d="M0 -6.8 L1.7 -1.7 L6.8 0 L1.7 1.7 L0 6.8 L-1.7 1.7 L-6.8 0 L-1.7 -1.7 Z" fill="none" stroke="' + stroke + '" stroke-width="1.5" stroke-linejoin="round"/>' +
          '<circle cx="4.8" cy="-4.8" r="1.1" fill="' + stroke + '"/>';
      }
      if (r === 'verify-gate') {
        return '<path d="M0 -6.6 L5.5 -4.2 V0.4 C5.5 3.9, 3.0 6.0, 0 7.0 C-3.0 6.0, -5.5 3.9, -5.5 0.4 V-4.2 Z" fill="none" stroke="' + stroke + '" stroke-width="1.4" stroke-linejoin="round"/>' +
          '<polyline points="-2.7,0.4 -0.7,2.4 3.0,-1.8" fill="none" stroke="' + stroke + '" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>';
      }
      if (r === 'blast-radius') {
        return '<circle cx="0" cy="0" r="6.2" fill="none" stroke="' + stroke + '" stroke-width="1.3" stroke-dasharray="2.5 2"/>' +
          '<circle cx="0" cy="0" r="3.4" fill="none" stroke="' + stroke + '" stroke-width="1.4"/>' +
          '<circle cx="0" cy="0" r="1.2" fill="' + stroke + '"/>';
      }
      if (r === 'live-ui') {
        return '<rect x="-6.5" y="-4.8" width="13" height="9.2" rx="1.6" fill="none" stroke="' + stroke + '" stroke-width="1.5"/>' +
          '<line x1="-6.5" y1="-1.8" x2="6.5" y2="-1.8" stroke="' + stroke + '" stroke-width="1.2"/>' +
          '<line x1="-2.5" y1="6.4" x2="2.5" y2="6.4" stroke="' + stroke + '" stroke-width="1.5" stroke-linecap="round"/>';
      }
      if (r === 'prove-it') {
        return '<path d="M0 -6.2 L6.4 5.2 H-6.4 Z" fill="none" stroke="' + stroke + '" stroke-width="1.5" stroke-linejoin="round"/>' +
          '<line x1="0" y1="-2.2" x2="0" y2="1.4" stroke="' + stroke + '" stroke-width="1.6" stroke-linecap="round"/>' +
          '<circle cx="0" cy="3.5" r="0.9" fill="' + stroke + '"/>';
      }
      if (r === 'reviewer') {
        return '<path d="M-7.5 0 C-4.8 -4.8, 4.8 -4.8, 7.5 0 C4.8 4.8, -4.8 4.8, -7.5 0 Z" fill="none" stroke="' + stroke + '" stroke-width="1.6"/>' +
          '<circle cx="0" cy="0" r="2.2" fill="none" stroke="' + stroke + '" stroke-width="1.6"/>';
      }
      if (r === 'rev-spec') {
        return '<rect x="-5.2" y="-6.2" width="10.4" height="12.4" rx="1.5" fill="none" stroke="' + stroke + '" stroke-width="1.4"/>' +
          '<line x1="-2.6" y1="-2.4" x2="2.8" y2="-2.4" stroke="' + stroke + '" stroke-width="1.4" stroke-linecap="round"/>' +
          '<line x1="-2.6" y1="0.4" x2="2.8" y2="0.4" stroke="' + stroke + '" stroke-width="1.4" stroke-linecap="round"/>' +
          '<line x1="-2.6" y1="3.2" x2="1.2" y2="3.2" stroke="' + stroke + '" stroke-width="1.4" stroke-linecap="round"/>';
      }
      if (r === 'rev-arch') {
        return '<polygon points="0,-6.4 6.2,-3.2 0,0 -6.2,-3.2" fill="none" stroke="' + stroke + '" stroke-width="1.4" stroke-linejoin="round"/>' +
          '<polyline points="-6.2,0.4 0,3.6 6.2,0.4" fill="none" stroke="' + stroke + '" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>' +
          '<polyline points="-6.2,3.4 0,6.6 6.2,3.4" fill="none" stroke="' + stroke + '" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>';
      }
      if (r === 'merger') {
        return '<circle cx="-4.2" cy="-4.5" r="2" fill="none" stroke="' + stroke + '" stroke-width="1.5"/>' +
          '<circle cx="-4.2" cy="4.5" r="2" fill="none" stroke="' + stroke + '" stroke-width="1.5"/>' +
          '<circle cx="4.5" cy="2" r="2" fill="none" stroke="' + stroke + '" stroke-width="1.5"/>' +
          '<path d="M-4.2 -2.5 L-4.2 2.5 M-2.2 -3.5 C1.5 -3.5, 4.5 -1.8, 4.5 0" fill="none" stroke="' + stroke + '" stroke-width="1.5" stroke-linecap="round"/>';
      }
      if (r === 'security-auditor') {
        return '<path d="M0 -6.8 L5.8 -4.2 V0.4 C5.8 4.2, 3.2 6.4, 0 7.4 C-3.2 6.4, -5.8 4.2, -5.8 0.4 V-4.2 Z" fill="none" stroke="' + stroke + '" stroke-width="1.6" stroke-linejoin="round"/>';
      }
      return '<polygon points="-1,-6.5 -5.5,0.8 -0.5,0.8 -2,6.5 5.5,-1.2 0.5,-1.2" fill="none" stroke="' + stroke + '" stroke-width="1.5" stroke-linejoin="round"/>';
    }

    function computeAgentGraphLayout(graphNodes) {
      const pos = new Map();
      const ids = new Set(graphNodes.map((n) => n.id));
      const hasExplorer = ids.has('explorer');
      const hasUiPolisher = ids.has('ui-polisher');
      const ox = hasExplorer ? 128 : 0;
      const midY = hasUiPolisher ? 196 : 166;

      pos.set('orchestrator', { cx: 70, cy: midY });
      if (hasExplorer) {
        pos.set('explorer', { cx: 198, cy: midY });
      }
      const implX = 204 + ox;
      const evalX = implX + 168;
      const mergerX = evalX + 168;

      pos.set('implementer', { cx: implX, cy: midY });
      if (hasUiPolisher) {
        pos.set('tester', { cx: evalX, cy: 84 });
        pos.set('ui-polisher', { cx: evalX, cy: 196 });
        pos.set('reviewer', { cx: evalX, cy: 308 });
      } else {
        pos.set('tester', { cx: evalX, cy: 96 });
        pos.set('reviewer', { cx: evalX, cy: 236 });
      }
      pos.set('merger', { cx: mergerX, cy: midY });

      const extraRoles = graphNodes.filter((n) => !pos.has(n.id));
      extraRoles.forEach((n, idx) => {
        pos.set(n.id, { cx: implX + idx * 140, cy: hasUiPolisher ? 404 : 336 });
      });

      let minX = Infinity;
      let minY = Infinity;
      let maxX = -Infinity;
      let maxY = -Infinity;
      for (const p of pos.values()) {
        if (p.cx - 68 < minX) minX = p.cx - 68;
        if (p.cy - 76 < minY) minY = p.cy - 76;
        if (p.cx + 68 > maxX) maxX = p.cx + 68;
        if (p.cy + 80 > maxY) maxY = p.cy + 80;
      }
      if (!Number.isFinite(minX)) {
        return { pos, groups: [], bounds: { minX: 0, minY: 0, maxX: 560, maxY: 320 } };
      }
      return { pos, groups: [], bounds: { minX, minY, maxX, maxY } };
    }

    function computeDetailedAgentGraphLayout(graphNodes) {
      const pos = new Map();
      const ids = new Set(graphNodes.map((n) => n.id));
      const hasExplorer = ids.has('explorer');
      const hasUiPolisher = ids.has('ui-polisher');
      const ox = hasExplorer ? 132 : 0;
      const midY = hasUiPolisher ? 304 : 258;

      pos.set('orchestrator', { cx: 72, cy: midY });
      if (hasExplorer) {
        pos.set('explorer', { cx: 204, cy: midY });
      }
      pos.set('implementer', { cx: 208 + ox, cy: midY });
      pos.set('verify-gate', { cx: 352 + ox, cy: midY });

      pos.set('blast-radius', { cx: 528 + ox, cy: 96 });
      pos.set('live-ui', { cx: 692 + ox, cy: 96 });
      pos.set('prove-it', { cx: 610 + ox, cy: 194 });

      if (hasUiPolisher) {
        pos.set('ui-polisher', { cx: 610 + ox, cy: 304 });
      }

      const revBaseY = hasUiPolisher ? 380 : 284;
      pos.set('rev-spec', { cx: 610 + ox, cy: revBaseY + 62 });
      pos.set('rev-arch', { cx: 610 + ox, cy: revBaseY + 166 });
      pos.set('merger', { cx: 882 + ox, cy: midY });

      const extraRoles = graphNodes.filter((n) => !pos.has(n.id));
      extraRoles.forEach((n, idx) => {
        pos.set(n.id, { cx: 352 + ox + idx * 144, cy: revBaseY + 270 });
      });

      const groups = [
        {
          id: 'tester-group',
          label: 'TESTER PIPELINE',
          x: 448 + ox,
          y: 26,
          width: 326,
          height: 224,
        },
        {
          id: 'reviewer-group',
          label: 'REVIEWER 2-AXIS',
          x: 488 + ox,
          y: revBaseY,
          width: 244,
          height: 232,
        },
      ];

      let minX = Infinity;
      let minY = Infinity;
      let maxX = -Infinity;
      let maxY = -Infinity;
      for (const p of pos.values()) {
        if (p.cx - 80 < minX) minX = p.cx - 80;
        if (p.cy - 68 < minY) minY = p.cy - 68;
        if (p.cx + 80 > maxX) maxX = p.cx + 80;
        if (p.cy + 74 > maxY) maxY = p.cy + 74;
      }
      for (const g of groups) {
        if (g.x - 16 < minX) minX = g.x - 16;
        if (g.y - 16 < minY) minY = g.y - 16;
        if (g.x + g.width + 28 > maxX) maxX = g.x + g.width + 28;
        if (g.y + g.height + 16 > maxY) maxY = g.y + g.height + 16;
      }
      if (!Number.isFinite(minX)) {
        return { pos, groups, bounds: { minX: 0, minY: 0, maxX: 960, maxY: 600 } };
      }
      return { pos, groups, bounds: { minX, minY, maxX, maxY } };
    }

    function applyAgentGraphTransform() {
      const vp = document.getElementById('agentGraphG');
      if (vp) {
        vp.setAttribute(
          'transform',
          'translate(' + uiState.agentGraphPanX.toFixed(1) + ',' + uiState.agentGraphPanY.toFixed(1) + ') scale(' + uiState.agentGraphZoom.toFixed(3) + ')'
        );
      }
    }

    function fitAgentGraph(bounds, containerEl) {
      if (!containerEl || !bounds) return;
      const w = containerEl.clientWidth || 420;
      const h = containerEl.clientHeight || 360;
      const padBottom = 54;
      const bw = Math.max(120, bounds.maxX - bounds.minX);
      const bh = Math.max(120, (bounds.maxY + padBottom) - bounds.minY);
      const scale = Math.min(1.15, Math.max(0.32, Math.min((w - 24) / bw, (h - 24) / bh)));
      uiState.agentGraphZoom = scale;
      uiState.agentGraphPanX = (w - bw * scale) / 2 - bounds.minX * scale;
      uiState.agentGraphPanY = (h - bh * scale) / 2 - bounds.minY * scale;
      applyAgentGraphTransform();
    }

    function renderGraphTab(node, state, bodyEl) {
      const graph = node.agentGraph || { nodes: [], edges: [] };
      const isDetailed = uiState.agentGraphMode !== 'abstract';
      const activeGraph = (isDetailed && graph.detailed && Array.isArray(graph.detailed.nodes) && graph.detailed.nodes.length > 0)
        ? graph.detailed
        : graph;
      const graphNodes = Array.isArray(activeGraph.nodes) ? activeGraph.nodes : [];
      const graphEdges = Array.isArray(activeGraph.edges) ? activeGraph.edges : [];
      const defaultLimit = (state && state.project && state.project.smartZoneLimitTokens) || 100000;

      if (graphNodes.length === 0) {
        bodyEl.innerHTML = '<div class="muted-placeholder">No agent execution graph available for ' + escapeHtml(node.id) + '.</div>';
        return;
      }

      if (!uiState.selectedAgentRole || !graphNodes.some((n) => n.id === uiState.selectedAgentRole)) {
        const activeNode = graphNodes.find((n) => n.status === 'active')
          || graphNodes.find((n) => n.status === 'failed')
          || [...graphNodes].reverse().find((n) => n.runs > 0 || n.status === 'done')
          || graphNodes[0];
        uiState.selectedAgentRole = activeNode ? activeNode.id : null;
      }

      const layout = isDetailed
        ? computeDetailedAgentGraphLayout(graphNodes)
        : computeAgentGraphLayout(graphNodes);
      const { pos, groups, bounds } = layout;
      const R = 22;
      const R_OUTER = 27;

      const svgParts = [];
      svgParts.push('<svg class="agent-graph-svg" id="agentGraphSvg">');
      svgParts.push(
        '<defs>' +
        '<marker id="agArrowMuted" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">' +
        '<path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#4f4f5c"/>' +
        '</marker>' +
        '<marker id="agArrowMint" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">' +
        '<path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#7ec8a0"/>' +
        '</marker>' +
        '<marker id="agArrowAccent" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">' +
        '<path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#a3d5f5"/>' +
        '</marker>' +
        '<marker id="agArrowAmber" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">' +
        '<path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#e5a972"/>' +
        '</marker>' +
        '<marker id="agArrowRose" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">' +
        '<path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#e27878"/>' +
        '</marker>' +
        '</defs>'
      );
      svgParts.push('<g id="agentGraphG" transform="translate(' + uiState.agentGraphPanX.toFixed(1) + ',' + uiState.agentGraphPanY.toFixed(1) + ') scale(' + uiState.agentGraphZoom.toFixed(3) + ')">');

      for (const grp of groups) {
        svgParts.push(
          '<g class="agent-subgraph-group">' +
          '<rect x="' + grp.x + '" y="' + grp.y + '" width="' + grp.width + '" height="' + grp.height + '" rx="14" fill="rgba(20, 20, 24, 0.55)" stroke="#2e2e36" stroke-width="1.2" stroke-dasharray="5 4" />' +
          '<text class="agent-subgraph-label" x="' + (grp.x + 14) + '" y="' + (grp.y + 18) + '">' + escapeHtml(grp.label) + '</text>' +
          '</g>'
        );
      }

      for (const edge of graphEdges) {
        const p1 = pos.get(edge.from);
        const p2 = pos.get(edge.to);
        if (!p1 || !p2) continue;

        let pathD = '';
        let pillX = (p1.cx + p2.cx) / 2;
        let pillY = (p1.cy + p2.cy) / 2;

        if (isDetailed && edge.from === 'live-ui' && edge.to === 'prove-it') {
          const sx = p1.cx - 18;
          const sy = p1.cy + 20;
          const ex = p2.cx + R_OUTER + 5;
          const ey = p2.cy;
          pathD = 'M ' + sx + ' ' + sy + ' C ' + (p1.cx - 48) + ' ' + (p1.cy + 38) + ', ' + (ex + 34) + ' ' + ey + ', ' + ex + ' ' + ey;
          pillX = (p1.cx + p2.cx) / 2 + 12;
          pillY = p2.cy - 34;
        } else if (isDetailed && edge.from === 'verify-gate' && (edge.to === 'blast-radius' || edge.to === 'ui-polisher' || edge.to === 'rev-spec' || edge.to === 'rev-arch')) {
          const sx = p1.cx + R_OUTER + 2;
          const sy = p1.cy;
          const ex = p2.cx - R_OUTER - 5;
          const ey = p2.cy;
          const mx = (sx + ex) / 2;
          pathD = 'M ' + sx + ' ' + sy + ' C ' + mx + ' ' + sy + ', ' + mx + ' ' + ey + ', ' + ex + ' ' + ey;
          pillX = mx;
          pillY = (sy + ey) / 2;
        } else if (isDetailed && (edge.from === 'live-ui' || edge.from === 'ui-polisher' || edge.from === 'rev-spec' || edge.from === 'rev-arch') && edge.to === 'merger') {
          const sx = p1.cx + R_OUTER + 2;
          const sy = p1.cy;
          const ex = p2.cx - R_OUTER - 5;
          const ey = p2.cy;
          const mx = (sx + ex) / 2;
          pathD = 'M ' + sx + ' ' + sy + ' C ' + mx + ' ' + sy + ', ' + mx + ' ' + ey + ', ' + ex + ' ' + ey;
          pillX = mx;
          pillY = (sy + ey) / 2;
        } else if (isDetailed && edge.isCycle && edge.from === 'prove-it' && edge.to === 'implementer') {
          const sx = p1.cx - R_OUTER - 2;
          const sy = p1.cy;
          const ex = p2.cx + 8;
          const ey = p2.cy - R_OUTER - 4;
          const c1x = p2.cx + 128;
          const c1y = sy;
          const c2x = ex + 4;
          const c2y = sy - 16;
          pathD = 'M ' + sx + ' ' + sy + ' C ' + c1x + ' ' + c1y + ', ' + c2x + ' ' + c2y + ', ' + ex + ' ' + ey;
          pillX = (sx + ex) / 2 - 44;
          pillY = sy - 10;
        } else if (isDetailed && edge.isCycle && edge.from === 'verify-gate' && edge.to === 'implementer') {
          const sx = p1.cx - 8;
          const sy = p1.cy - R_OUTER - 2;
          const ex = p2.cx + 8;
          const ey = p2.cy - R_OUTER - 4;
          const archY = p1.cy - 68;
          pathD = 'M ' + sx + ' ' + sy + ' C ' + (sx - 12) + ' ' + archY + ', ' + (ex + 12) + ' ' + archY + ', ' + ex + ' ' + ey;
          pillX = (sx + ex) / 2;
          pillY = archY + 10;
        } else if (isDetailed && edge.isCycle && edge.from === 'ui-polisher' && edge.to === 'implementer') {
          const sx = p1.cx - R_OUTER - 2;
          const sy = p1.cy + 10;
          const ex = p2.cx + 16;
          const ey = p2.cy + R_OUTER + 4;
          const archY = p1.cy + 58;
          pathD = 'M ' + sx + ' ' + sy + ' C ' + (sx - 72) + ' ' + archY + ', ' + (ex + 54) + ' ' + archY + ', ' + ex + ' ' + ey;
          pillX = (sx + ex) / 2 + 12;
          pillY = archY - 6;
        } else if (isDetailed && edge.isCycle && edge.from === 'rev-spec' && edge.to === 'implementer') {
          const sx = p1.cx - R_OUTER - 2;
          const sy = p1.cy;
          const ex = p2.cx - 6;
          const ey = p2.cy + R_OUTER + 4;
          const c1x = p2.cx + 96;
          const c1y = sy + 10;
          const c2x = ex - 10;
          const c2y = sy - 16;
          pathD = 'M ' + sx + ' ' + sy + ' C ' + c1x + ' ' + c1y + ', ' + c2x + ' ' + c2y + ', ' + ex + ' ' + ey;
          pillX = (sx + ex) / 2 - 40;
          pillY = sy + 4;
        } else if (!isDetailed && edge.from === 'implementer' && (edge.to === 'tester' || edge.to === 'ui-polisher' || edge.to === 'reviewer')) {
          const sx = p1.cx + R_OUTER + 2;
          const sy = p1.cy;
          const ex = p2.cx - R_OUTER - 5;
          const ey = p2.cy;
          const mx = (sx + ex) / 2;
          pathD = 'M ' + sx + ' ' + sy + ' C ' + mx + ' ' + sy + ', ' + mx + ' ' + ey + ', ' + ex + ' ' + ey;
          pillX = mx;
          pillY = (sy + ey) / 2;
        } else if (!isDetailed && (edge.from === 'tester' || edge.from === 'ui-polisher' || edge.from === 'reviewer') && edge.to === 'merger') {
          const sx = p1.cx + R_OUTER + 2;
          const sy = p1.cy;
          const ex = p2.cx - R_OUTER - 5;
          const ey = p2.cy;
          const mx = (sx + ex) / 2;
          pathD = 'M ' + sx + ' ' + sy + ' C ' + mx + ' ' + sy + ', ' + mx + ' ' + ey + ', ' + ex + ' ' + ey;
          pillX = mx;
          pillY = (sy + ey) / 2;
        } else if (edge.isCycle && edge.from === 'tester' && edge.to === 'implementer') {
          const sx = p1.cx - 10;
          const sy = p1.cy - R_OUTER - 2;
          const ex = p2.cx - 2;
          const ey = p2.cy - R_OUTER - 4;
          const archY = p1.cy - 60;
          pathD = 'M ' + sx + ' ' + sy + ' C ' + (sx - 44) + ' ' + archY + ', ' + (ex - 10) + ' ' + archY + ', ' + ex + ' ' + ey;
          pillX = (sx + ex) / 2 - 10;
          pillY = archY + 12;
        } else if (edge.isCycle && edge.from === 'ui-polisher' && edge.to === 'implementer') {
          const sx = p1.cx - R_OUTER - 2;
          const sy = p1.cy - 10;
          const ex = p2.cx + 16;
          const ey = p2.cy - R_OUTER - 2;
          const archY = p1.cy - 54;
          pathD = 'M ' + sx + ' ' + sy + ' C ' + (sx - 36) + ' ' + archY + ', ' + (ex + 36) + ' ' + archY + ', ' + ex + ' ' + ey;
          pillX = (sx + ex) / 2 + 8;
          pillY = archY + 6;
        } else if (edge.isCycle && edge.from === 'reviewer' && edge.to === 'implementer') {
          const sx = p1.cx - 10;
          const sy = p1.cy + R_OUTER + 2;
          const ex = p2.cx - 2;
          const ey = p2.cy + R_OUTER + 4;
          const archY = p1.cy + 60;
          pathD = 'M ' + sx + ' ' + sy + ' C ' + (sx - 44) + ' ' + archY + ', ' + (ex - 10) + ' ' + archY + ', ' + ex + ' ' + ey;
          pillX = (sx + ex) / 2 - 10;
          pillY = archY - 12;
        } else if (edge.isCycle) {
          const sx = p1.cx;
          const sy = p1.cy - R_OUTER;
          const ex = p2.cx;
          const ey = p2.cy - R_OUTER;
          const archY = Math.min(p1.cy, p2.cy) - 66;
          pathD = 'M ' + sx + ' ' + sy + ' C ' + sx + ' ' + archY + ', ' + ex + ' ' + archY + ', ' + ex + ' ' + ey;
          pillX = (sx + ex) / 2;
          pillY = archY + 12;
        } else {
          const dx = p2.cx - p1.cx;
          const dy = p2.cy - p1.cy;
          const dist = Math.hypot(dx, dy) || 1;
          const ux = dx / dist;
          const uy = dy / dist;
          const sx = p1.cx + ux * (R_OUTER + 2);
          const sy = p1.cy + uy * (R_OUTER + 2);
          const ex = p2.cx - ux * (R_OUTER + 5);
          const ey = p2.cy - uy * (R_OUTER + 5);
          if (Math.abs(dy) < 10) {
            const mx = (sx + ex) / 2;
            pathD = 'M ' + sx.toFixed(1) + ' ' + sy.toFixed(1) + ' C ' + mx.toFixed(1) + ' ' + sy.toFixed(1) + ', ' + mx.toFixed(1) + ' ' + ey.toFixed(1) + ', ' + ex.toFixed(1) + ' ' + ey.toFixed(1);
          } else {
            const c1x = sx + dx * 0.25;
            const c1y = sy + dy * 0.55;
            const c2x = ex - dx * 0.25;
            const c2y = ey - dy * 0.55;
            pathD = 'M ' + sx.toFixed(1) + ' ' + sy.toFixed(1) + ' C ' + c1x.toFixed(1) + ' ' + c1y.toFixed(1) + ', ' + c2x.toFixed(1) + ' ' + c2y.toFixed(1) + ', ' + ex.toFixed(1) + ' ' + ey.toFixed(1);
          }
        }

        const triggered = edge.count > 0;
        const isFailBranch = Boolean(edge.isFailureBranch);
        let stroke = '#34343d';
        let marker = 'url(#agArrowMuted)';
        let strokeWidth = 1.4;
        let dashAttr = (edge.isCycle || isFailBranch) ? ' stroke-dasharray="4 3"' : '';
        let opacity = triggered ? '0.92' : '0.42';

        if (edge.active) {
          if (isFailBranch) {
            stroke = '#e27878';
            marker = 'url(#agArrowRose)';
          } else {
            stroke = edge.isCycle ? '#e5a972' : '#a3d5f5';
            marker = edge.isCycle ? 'url(#agArrowAmber)' : 'url(#agArrowAccent)';
          }
          strokeWidth = 2.1;
          opacity = '1';
        } else if (triggered) {
          if (isFailBranch) {
            stroke = '#e27878';
            marker = 'url(#agArrowRose)';
          } else {
            stroke = edge.isCycle ? '#e5a972' : '#7ec8a0';
            marker = edge.isCycle ? 'url(#agArrowAmber)' : 'url(#agArrowMint)';
          }
          strokeWidth = 1.8;
        }

        svgParts.push(
          '<path d="' + pathD + '" fill="none" stroke="' + stroke + '" stroke-width="' + strokeWidth + '" stroke-opacity="' + opacity + '"' + dashAttr + ' marker-end="' + marker + '" />'
        );

        const pillBase = edge.label || (edge.count > 1 ? ('×' + edge.count) : '');
        if (pillBase) {
          const pillText = edge.label
            ? (edge.count > 0 ? (edge.label + ' ×' + edge.count) : edge.label)
            : pillBase;
          const pillW = Math.max(42, pillText.length * 6.1 + 14);
          const pillStroke = triggered
            ? (isFailBranch ? '#e27878' : (edge.isCycle ? '#e5a972' : '#7ec8a0'))
            : '#2b2b34';
          const pillColor = triggered
            ? (isFailBranch ? '#e27878' : (edge.isCycle ? '#e5a972' : '#f2f2f4'))
            : '#757582';
          svgParts.push(
            '<g transform="translate(' + pillX.toFixed(1) + ',' + pillY.toFixed(1) + ')">' +
            '<rect x="' + (-pillW / 2).toFixed(1) + '" y="-9" width="' + pillW.toFixed(1) + '" height="18" rx="9" fill="#161619" stroke="' + pillStroke + '" stroke-width="1" stroke-opacity="' + (triggered ? '0.75' : '0.65') + '" />' +
            '<text x="0" y="3.2" text-anchor="middle" fill="' + pillColor + '" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="9">' + escapeHtml(pillText) + '</text>' +
            '</g>'
          );
        }
      }

      for (const agNode of graphNodes) {
        const p = pos.get(agNode.id);
        if (!p) continue;
        const isSelected = uiState.selectedAgentRole === agNode.id;
        const szStatus = agNode.smartZoneStatus || computeClientSmartZoneStatus(agNode.maxContextTokens, agNode.smartZoneLimit || defaultLimit);
        const isOverflow = szStatus === 'overflow';
        const isFailed = agNode.status === 'failed';
        const isActive = agNode.status === 'active';
        const isDone = agNode.status === 'done';

        let ringStroke = '#2e2e36';
        let outerStroke = '#222228';
        let statusDot = '#52525c';
        let iconStroke = '#7e7e8a';
        let circleFill = '#18181c';

        if (isFailed) {
          ringStroke = '#e27878';
          outerStroke = 'rgba(226, 120, 120, 0.35)';
          statusDot = '#e27878';
          iconStroke = '#e27878';
          circleFill = 'rgba(226, 120, 120, 0.1)';
        } else if (isActive) {
          ringStroke = '#a3d5f5';
          outerStroke = 'rgba(163, 213, 245, 0.45)';
          statusDot = '#a3d5f5';
          iconStroke = '#a3d5f5';
          circleFill = 'rgba(163, 213, 245, 0.12)';
        } else if (isDone) {
          ringStroke = '#7ec8a0';
          outerStroke = 'rgba(126, 200, 160, 0.32)';
          statusDot = '#7ec8a0';
          iconStroke = '#7ec8a0';
          circleFill = 'rgba(126, 200, 160, 0.08)';
        }

        if (isSelected) {
          outerStroke = '#a3d5f5';
        }

        const tokens = Number(agNode.maxContextTokens) || 0;
        const durSec = Math.max(0, Math.round(Number(agNode.totalDurationSec) || 0));
        const durCompact = durSec > 0 ? (durSec + 's') : '';
        const tokCompact = tokens > 0 ? (formatTokensK(tokens) + (isOverflow ? '!' : '')) : '';
        const subBits = [];
        if (tokCompact) subBits.push(tokCompact);
        if (durCompact) subBits.push(durCompact);
        const subLabel = subBits.length > 0 ? subBits.join(' · ') : (agNode.status || 'pending');
        const subColor = isFailed
          ? '#e27878'
          : ((isOverflow || szStatus === 'warn')
            ? '#e5a972'
            : (szStatus === 'ok' ? '#7ec8a0' : (isActive ? '#a3d5f5' : '#757582')));
        const displayTitle = agNode.label || agNode.id;

        svgParts.push('<g class="agent-node-group" data-agent-node="' + escapeHtml(agNode.id) + '" transform="translate(' + p.cx + ',' + p.cy + ')">');
        if (isActive) {
          svgParts.push('<circle class="pulse-ring" cx="0" cy="0" r="32" fill="none" stroke="#a3d5f5" stroke-width="2" />');
        }
        svgParts.push('<circle cx="0" cy="0" r="' + R_OUTER + '" fill="none" stroke="' + outerStroke + '" stroke-width="' + (isSelected ? '1.6' : '1.1') + '" />');
        svgParts.push('<circle cx="0" cy="0" r="' + R + '" fill="#161619" />');
        svgParts.push('<circle cx="0" cy="0" r="' + R + '" fill="' + circleFill + '" stroke="' + ringStroke + '" stroke-width="' + (isSelected ? '2.1' : '1.5') + '" />');
        svgParts.push(agentRoleSvgIcon(agNode.id, iconStroke));
        svgParts.push('<circle cx="15.5" cy="15.5" r="3.8" fill="' + statusDot + '" stroke="#121214" stroke-width="1.6" />');
        svgParts.push('<text class="agent-node-title" x="0" y="40" text-anchor="middle">' + escapeHtml(truncateText(displayTitle, 22)) + '</text>');
        svgParts.push('<text class="agent-node-sub" x="0" y="53" text-anchor="middle" fill="' + subColor + '">' + escapeHtml(truncateText(subLabel, 24)) + '</text>');
        svgParts.push('</g>');
      }

      svgParts.push('</g></svg>');

      const selectedNode = graphNodes.find((n) => n.id === uiState.selectedAgentRole) || graphNodes[0];
      let detailHtml = '';
      if (selectedNode) {
        const szStatus = selectedNode.smartZoneStatus || computeClientSmartZoneStatus(selectedNode.maxContextTokens, selectedNode.smartZoneLimit || defaultLimit);
        const szLabel = formatSmartZoneLabel(selectedNode.maxContextTokens, selectedNode.smartZoneLimit || defaultLimit, szStatus);
        const durStr = formatDurationSec(selectedNode.totalDurationSec);
        const roleCls = 'role-badge ' + selectedNode.id.replace(/[^a-z0-9-]/g, '');
        const statusCls = selectedNode.status === 'done'
          ? 'done'
          : (selectedNode.status === 'active' ? 'in-progress' : (selectedNode.status === 'failed' ? 'failed' : ''));
        const metaPills = [];
        metaPills.push('<span class="mini-pill ' + escapeHtml(statusCls) + '">' + escapeHtml(selectedNode.status) + '</span>');
        if (selectedNode.runs > 0) {
          metaPills.push('<span class="worked-pill">' + selectedNode.runs + (selectedNode.runs === 1 ? ' run' : ' runs') + '</span>');
        }
        if (durStr) {
          metaPills.push('<span class="worked-pill">Worked ' + escapeHtml(durStr) + '</span>');
        }
        if (szLabel) {
          metaPills.push('<span class="sz-pill ' + escapeHtml(szStatus) + '">' + escapeHtml(szLabel) + '</span>');
        }
        if (selectedNode.lastVerdict) {
          const vNorm = String(selectedNode.lastVerdict).toUpperCase().replace(/[^A-Z0-9_]/g, '');
          metaPills.push('<span class="verdict-badge ' + escapeHtml(vNorm) + '">' + escapeHtml(selectedNode.lastVerdict) + '</span>');
        }
        const selectedTitle = selectedNode.label || selectedNode.id;
        const msg = selectedNode.lastMessage || ('No handoff recorded for ' + selectedTitle + ' yet.');
        const tsText = selectedNode.lastTs ? ('[' + formatClock(selectedNode.lastTs) + ']') : '';
        const hasDirectEvents = Array.isArray(node.events) && node.events.some((ev) => {
          const f = String(ev.from_agent || ev.phase || '').toLowerCase();
          const t = String(ev.to_agent || '').toLowerCase();
          const ph = String(ev.phase || '').toLowerCase();
          return f === selectedNode.id || t === selectedNode.id || ph === selectedNode.id;
        });
        const streamTargetRole = hasDirectEvents ? selectedNode.id : (selectedNode.parentRole || selectedNode.id);

        detailHtml =
          '<div class="agent-detail-card">' +
          '<div class="agent-detail-head">' +
          '<div class="stream-head-left">' +
          '<span class="' + roleCls + '">' + escapeHtml(selectedTitle) + '</span>' +
          (selectedNode.parentRole ? '<span class="mini-pill">' + escapeHtml(selectedNode.parentRole) + '</span>' : '') +
          (tsText ? '<span class="stream-ts">' + escapeHtml(tsText) + '</span>' : '') +
          '</div>' +
          '<div class="agent-detail-meta">' + metaPills.join('') + '</div>' +
          '</div>' +
          '<div class="agent-detail-msg">' + renderInlineMarkdown(msg) + '</div>' +
          '<div class="agent-detail-foot">' +
          '<span class="stream-meta-line">Click any agent node to inspect its handoff</span>' +
          '<button type="button" class="agent-stream-btn" id="btnViewAgentStream" data-role="' + escapeHtml(streamTargetRole) + '">View in Stream &rarr;</button>' +
          '</div>' +
          '</div>';
      }

      bodyEl.innerHTML =
        '<div class="agent-graph-panel">' +
        '<div class="agent-graph-shell agent-graph-wrap" id="agentGraphShell">' +
        '<div class="agent-graph-toolbar">' +
        '<div class="agent-graph-seg" role="group" aria-label="Graph View Mode">' +
        '<button type="button" class="agent-graph-seg-btn' + (isDetailed ? ' active' : '') + '" id="btnAgModeDetailed" title="Expanded Detailed Pipeline">Detailed</button>' +
        '<button type="button" class="agent-graph-seg-btn' + (!isDetailed ? ' active' : '') + '" id="btnAgModeAbstract" title="Collapsed Macro Pipeline">Abstract</button>' +
        '</div>' +
        '<span class="agent-graph-sep"></span>' +
        '<button type="button" class="agent-graph-btn" id="btnAgZoomOut" title="Zoom Out">-</button>' +
        '<button type="button" class="agent-graph-btn" id="btnAgZoomIn" title="Zoom In">+</button>' +
        '<button type="button" class="agent-graph-btn" id="btnAgFit" title="Fit Graph">Fit</button>' +
        '</div>' +
        '<div class="agent-graph-viewport" id="agentGraphViewport">' + svgParts.join('') + '</div>' +
        '<div class="agent-graph-legend"><span>Drag to pan · Scroll to zoom</span></div>' +
        '</div>' +
        detailHtml +
        '</div>';

      const shellEl = document.getElementById('agentGraphShell');
      const viewportEl = document.getElementById('agentGraphViewport');
      uiState.agentGraphBounds = bounds;
      const fitKey = node.id + ':' + (isDetailed ? 'detailed' : 'abstract');
      if (uiState.agentGraphFittedFor !== fitKey) {
        uiState.agentGraphFittedFor = fitKey;
        fitAgentGraph(bounds, shellEl);
      } else {
        applyAgentGraphTransform();
      }
      if (agentGraphResizeObserver) {
        agentGraphResizeObserver.disconnect();
        agentGraphResizeObserver = null;
      }
      if (typeof ResizeObserver !== 'undefined' && shellEl) {
        let lastAgW = shellEl.clientWidth;
        let lastAgH = shellEl.clientHeight;
        let agRafId = 0;
        agentGraphResizeObserver = new ResizeObserver(() => {
          const nextW = shellEl.clientWidth;
          const nextH = shellEl.clientHeight;
          if (nextW <= 0 || nextH <= 0 || (nextW === lastAgW && nextH === lastAgH)) {
            return;
          }
          lastAgW = nextW;
          lastAgH = nextH;
          if (agRafId) cancelAnimationFrame(agRafId);
          agRafId = requestAnimationFrame(() => {
            agRafId = 0;
            if (uiState.agentGraphBounds && shellEl.isConnected) {
              fitAgentGraph(uiState.agentGraphBounds, shellEl);
            }
          });
        });
        agentGraphResizeObserver.observe(shellEl);
      }

      if (viewportEl) {
        let dragging = false;
        let moved = false;
        let startX = 0;
        let startY = 0;
        let originX = 0;
        let originY = 0;

        viewportEl.addEventListener('pointerdown', (e) => {
          if (e.target.closest('[data-agent-node]')) {
            return;
          }
          dragging = true;
          moved = false;
          startX = e.clientX;
          startY = e.clientY;
          originX = uiState.agentGraphPanX;
          originY = uiState.agentGraphPanY;
          viewportEl.classList.add('dragging');
          viewportEl.setPointerCapture(e.pointerId);
        });

        viewportEl.addEventListener('pointermove', (e) => {
          if (!dragging) return;
          const dx = e.clientX - startX;
          const dy = e.clientY - startY;
          if (Math.abs(dx) > 2 || Math.abs(dy) > 2) moved = true;
          uiState.agentGraphPanX = originX + dx;
          uiState.agentGraphPanY = originY + dy;
          applyAgentGraphTransform();
        });

        const endDrag = () => {
          if (!dragging) return;
          dragging = false;
          viewportEl.classList.remove('dragging');
        };
        viewportEl.addEventListener('pointerup', endDrag);
        viewportEl.addEventListener('pointercancel', endDrag);

        viewportEl.addEventListener('wheel', (e) => {
          e.preventDefault();
          const rect = viewportEl.getBoundingClientRect();
          const mx = e.clientX - rect.left;
          const my = e.clientY - rect.top;
          const factor = e.deltaY < 0 ? 1.12 : 0.89;
          const nextZoom = Math.max(0.35, Math.min(2.2, uiState.agentGraphZoom * factor));
          const ratio = nextZoom / uiState.agentGraphZoom;
          uiState.agentGraphPanX = mx - (mx - uiState.agentGraphPanX) * ratio;
          uiState.agentGraphPanY = my - (my - uiState.agentGraphPanY) * ratio;
          uiState.agentGraphZoom = nextZoom;
          applyAgentGraphTransform();
        }, { passive: false });

        viewportEl.querySelectorAll('[data-agent-node]').forEach((el) => {
          el.addEventListener('click', (e) => {
            if (moved) return;
            e.stopPropagation();
            const role = el.getAttribute('data-agent-node');
            if (role) {
              uiState.selectedAgentRole = role;
              renderInspector(state, true);
            }
          });
        });
      }

      const btnDetailed = document.getElementById('btnAgModeDetailed');
      const btnAbstract = document.getElementById('btnAgModeAbstract');
      if (btnDetailed) {
        btnDetailed.addEventListener('click', () => {
          if (uiState.agentGraphMode === 'detailed') return;
          if (uiState.selectedAgentRole === 'tester') {
            uiState.selectedAgentRole = 'verify-gate';
          } else if (uiState.selectedAgentRole === 'reviewer') {
            uiState.selectedAgentRole = 'rev-spec';
          }
          uiState.agentGraphMode = 'detailed';
          uiState.agentGraphFittedFor = null;
          renderInspector(state, true);
        });
      }
      if (btnAbstract) {
        btnAbstract.addEventListener('click', () => {
          if (uiState.agentGraphMode === 'abstract') return;
          if (selectedNode && selectedNode.parentRole) {
            uiState.selectedAgentRole = selectedNode.parentRole;
          }
          uiState.agentGraphMode = 'abstract';
          uiState.agentGraphFittedFor = null;
          renderInspector(state, true);
        });
      }

      const btnOut = document.getElementById('btnAgZoomOut');
      const btnIn = document.getElementById('btnAgZoomIn');
      const btnFit = document.getElementById('btnAgFit');
      if (btnOut) {
        btnOut.addEventListener('click', () => {
          uiState.agentGraphZoom = Math.max(0.35, uiState.agentGraphZoom * 0.86);
          applyAgentGraphTransform();
        });
      }
      if (btnIn) {
        btnIn.addEventListener('click', () => {
          uiState.agentGraphZoom = Math.min(2.2, uiState.agentGraphZoom * 1.16);
          applyAgentGraphTransform();
        });
      }
      if (btnFit) {
        btnFit.addEventListener('click', () => {
          fitAgentGraph(bounds, shellEl);
        });
      }

      const viewStreamBtn = document.getElementById('btnViewAgentStream');
      if (viewStreamBtn) {
        viewStreamBtn.addEventListener('click', () => {
          const role = viewStreamBtn.getAttribute('data-role') || null;
          uiState.streamAgentFilter = role;
          uiState.inspectorTab = 'stream';
          renderInspector(state, true);
        });
      }
    }

    function renderSpecTab(node, state, bodyEl) {
      const isRaw = uiState.specMode === 'raw';
      const toolbarHtml =
        '<div class="spec-toolbar">' +
        '<span class="mini-pill ' + (node.mode === 'hitl' ? 'hitl' : 'afk') + '">' + node.mode.toUpperCase() + '</span>' +
        '<div class="spec-toolbar-actions">' +
        '<button class="mini-btn' + (isRaw ? ' active' : '') + '" id="btnToggleRaw">Raw</button>' +
        '<button class="mini-btn" id="btnCopyId">Copy ID</button>' +
        '</div></div>';

      if (isRaw) {
        const rawText = typeof node.rawContent === 'string' && node.rawContent.length > 0
          ? node.rawContent
          : (node.body || '');
        bodyEl.innerHTML = toolbarHtml + '<pre class="spec-md">' + escapeHtml(rawText) + '</pre>';
      } else {
        const statusCls = isDoneStatus(node.effectiveStatus)
          ? 'mint'
          : (node.effectiveStatus === 'in-progress' ? 'accent' : (node.effectiveStatus === 'failed' ? 'rose' : (node.effectiveStatus === 'in-review' ? 'amber' : 'muted')));

        const blockersHtml = node.blockedBy.length > 0
          ? node.blockedBy.map((id) => '<button class="dep-chip" data-jump="' + escapeHtml(id) + '">' + escapeHtml(id) + '</button>').join('')
          : '<span class="spec-v muted">none</span>';

        const blocksHtml = node.blocks.length > 0
          ? node.blocks.map((id) => '<button class="dep-chip" data-jump="' + escapeHtml(id) + '">' + escapeHtml(id) + '</button>').join('')
          : '<span class="spec-v muted">none</span>';

        let checklistHtml = '';
        if (node.checklist && node.checklist.items.length > 0) {
          checklistHtml =
            '<div class="spec-section-label">Acceptance Criteria (' + node.checklist.completed + '/' + node.checklist.total + ')</div>' +
            '<ul class="chk-list">' +
            node.checklist.items.map((item) =>
              '<li><span class="chk-mark' + (item.done ? ' done' : '') + '">' + (item.done ? '[x]' : '[ ]') + '</span><span>' + renderInlineMarkdown(item.text) + '</span></li>'
            ).join('') +
            '</ul>';
        }

        const cleanedBody = stripDuplicatedSpecBody(node.body);

        bodyEl.innerHTML =
          toolbarHtml +
          '<div class="spec-meta">' +
          '<span class="spec-k">title</span><span class="spec-v">' + escapeHtml(node.title) + '</span>' +
          '<span class="spec-k">status</span><span class="spec-v ' + statusCls + '">' + escapeHtml(node.effectiveStatus) + (node.effectiveStatus !== node.status ? ' (raw: ' + escapeHtml(node.status) + ')' : '') + '</span>' +
          '<span class="spec-k">mode</span><span class="spec-v ' + (node.mode === 'hitl' ? 'amber' : 'accent') + '">' + escapeHtml(node.mode.toUpperCase()) + '</span>' +
          '<span class="spec-k">layer</span><span class="spec-v">wave ' + escapeHtml(node.layer) + '</span>' +
          '<span class="spec-k">spec</span><span class="spec-v accent">' + escapeHtml(node.spec || '—') + '</span>' +
          '</div>' +
          '<div class="dep-row"><span class="dep-label">Blocked by</span>' + blockersHtml + '</div>' +
          '<div class="dep-row"><span class="dep-label">Blocks</span>' + blocksHtml + '</div>' +
          checklistHtml +
          (cleanedBody ? '<div class="spec-section-label">Description</div><div class="md-body">' + renderMarkdown(cleanedBody) + '</div>' : '');
      }

      const rawBtn = document.getElementById('btnToggleRaw');
      if (rawBtn) {
        rawBtn.addEventListener('click', () => {
          uiState.specMode = uiState.specMode === 'raw' ? 'parsed' : 'raw';
          renderInspector(state, true);
        });
      }

      const copyBtn = document.getElementById('btnCopyId');
      if (copyBtn) {
        copyBtn.addEventListener('click', () => {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(node.id).catch(() => {});
          }
          copyBtn.textContent = 'Copied';
          setTimeout(() => { copyBtn.textContent = 'Copy ID'; }, 1200);
        });
      }

      bodyEl.querySelectorAll('[data-jump]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const targetId = btn.getAttribute('data-jump');
          if (!targetId) return;
          uiState.selectedId = targetId;
          renderAll();
          centerOnNode(targetId);
        });
      });
    }

    function openLightbox(url, caption) {
      const modal = document.getElementById('lightboxModal');
      const img = document.getElementById('lightboxImg');
      const cap = document.getElementById('lightboxCaption');
      if (!modal || !img || !cap) return;
      img.src = url;
      img.alt = caption || 'Evidence screenshot';
      cap.textContent = caption || '';
      modal.classList.add('open');
    }

    function closeLightbox() {
      const modal = document.getElementById('lightboxModal');
      const img = document.getElementById('lightboxImg');
      if (modal) modal.classList.remove('open');
      if (img) img.src = '';
    }

    function renderEvidenceTab(node, bodyEl) {
      const ev = (node && node.evidence) || { commits: [], proof: null, screenshots: [] };
      const commits = Array.isArray(ev.commits) ? ev.commits : [];
      const proof = ev.proof || null;
      const screenshots = Array.isArray(ev.screenshots) ? ev.screenshots : [];

      if (!proof && commits.length === 0 && screenshots.length === 0) {
        bodyEl.innerHTML = '<div class="muted-placeholder">No linked Git commits, proof.json, or screenshots found for ' + escapeHtml(node.id) + ' yet.</div>';
        return;
      }

      const parts = [];

      if (proof) {
        const verdict = proof.reviewer_verdict || '';
        const verdictCls = verdict.toUpperCase() === 'APPROVED' ? 'mint' : (verdict ? 'amber' : 'muted');
        const prHtml = proof.pr_url && isSafeHttpUrl(proof.pr_url)
          ? '<a class="ev-proof-link" href="' + escapeHtml(proof.pr_url) + '" target="_blank" rel="noopener noreferrer">' + escapeHtml(proof.pr_url) + '</a>'
          : (proof.pr_url ? escapeHtml(proof.pr_url) : '—');
        parts.push(
          '<div class="ev-section">' +
          '<div class="spec-section-label">Local Proof (proof.json)</div>' +
          '<div class="ev-card">' +
          '<div class="spec-meta" style="margin-bottom:0;padding-bottom:0;border-bottom:none">' +
          (proof.commit_sha ? '<span class="spec-k">commit</span><span class="spec-v accent">' + escapeHtml(proof.commit_sha.slice(0, 12)) + '</span>' : '') +
          (proof.reviewer_verdict ? '<span class="spec-k">verdict</span><span class="spec-v ' + verdictCls + '">' + escapeHtml(verdict) + '</span>' : '') +
          (proof.verify_summary ? '<span class="spec-k">verified</span><span class="spec-v mint">' + escapeHtml(proof.verify_summary) + '</span>' : '') +
          (proof.pr_url ? '<span class="spec-k">pr</span><span class="spec-v">' + prHtml + '</span>' : '') +
          (proof.notes ? '<span class="spec-k">notes</span><span class="spec-v">' + escapeHtml(proof.notes) + '</span>' : '') +
          (proof.captured_at ? '<span class="spec-k">captured</span><span class="spec-v muted">' + escapeHtml(formatRelativeDate(proof.captured_at)) + '</span>' : '') +
          '</div></div></div>'
        );
      }

      if (screenshots.length > 0) {
        parts.push(
          '<div class="ev-section">' +
          '<div class="spec-section-label">Screenshots (' + screenshots.length + ')</div>' +
          '<div class="ev-gallery">' +
          screenshots.map((shot) =>
            '<button class="ev-thumb" data-lightbox-url="' + escapeHtml(shot.url) + '" data-lightbox-name="' + escapeHtml(shot.name) + '">' +
            '<img src="' + escapeHtml(shot.url) + '" alt="' + escapeHtml(shot.name) + '" loading="lazy" />' +
            '<span class="ev-thumb-name">' + escapeHtml(shot.name) + '</span>' +
            '</button>'
          ).join('') +
          '</div></div>'
        );
      }

      if (commits.length > 0) {
        parts.push(
          '<div class="ev-section">' +
          '<div class="spec-section-label">Linked Git Commits (' + commits.length + ')</div>' +
          commits.map((c) => {
            const tr = c.trailers || {};
            const trailerPills = [];
            if (tr.ticket) trailerPills.push('<span class="ev-trailer">Ticket: ' + escapeHtml(tr.ticket) + '</span>');
            if (tr.verified) trailerPills.push('<span class="ev-trailer mint">Verified: ' + escapeHtml(tr.verified) + '</span>');
            if (tr.reviewed) trailerPills.push('<span class="ev-trailer lilac">Reviewed: ' + escapeHtml(tr.reviewed) + '</span>');
            if (tr.pr) trailerPills.push('<span class="ev-trailer accent">PR: ' + escapeHtml(tr.pr) + '</span>');

            const files = Array.isArray(c.files) ? c.files : [];
            const fileCount = Number(c.fileCount) || files.length;
            const hasDiff = (c.totalAdded || 0) > 0 || (c.totalDeleted || 0) > 0 || fileCount > 0;
            const diffHtml = hasDiff
              ? '<span class="ev-diff-pill"><span class="ev-add">+' + (c.totalAdded || 0) + '</span><span class="ev-del">-' + (c.totalDeleted || 0) + '</span></span>'
              : '';
            const detailKey = 'files:' + node.id + ':' + (c.sha || '');
            const isOpen = uiState.openDetails.has(detailKey);
            const filesHtml = files.length > 0
              ? '<details class="ev-files" data-detail-key="' + escapeHtml(detailKey) + '"' + (isOpen ? ' open' : '') + '><summary>' + fileCount + (fileCount === 1 ? ' file changed' : ' files changed') + '</summary><div class="ev-file-list">' +
                files.map((f) =>
                  '<div class="ev-file-row">' +
                  '<span class="ev-file-path" title="' + escapeHtml(f.path) + '">' + escapeHtml(f.path) + '</span>' +
                  '<span class="ev-file-stat"><span class="ev-add">+' + (f.added || 0) + '</span><span class="ev-del">-' + (f.deleted || 0) + '</span></span>' +
                  '</div>'
                ).join('') +
                '</div></details>'
              : '';

            const relDate = formatRelativeDate(c.date);
            const isoDay = c.date ? c.date.slice(0, 10) : '';
            const metaText = (c.author || 'unknown') + (relDate ? ' · ' + relDate : '') + (isoDay && relDate !== isoDay ? ' (' + isoDay + ')' : '');

            return '<div class="ev-card">' +
              '<div class="ev-commit-head">' +
              '<button class="ev-sha-btn" data-copy-sha="' + escapeHtml(c.sha) + '" title="Copy full SHA ' + escapeHtml(c.sha) + '">' + escapeHtml(c.shortSha || c.sha.slice(0, 7)) + '</button>' +
              diffHtml +
              '</div>' +
              '<div class="ev-subject">' + escapeHtml(c.subject) + '</div>' +
              '<div class="ev-meta">' + escapeHtml(metaText) + '</div>' +
              (trailerPills.length > 0 ? '<div class="ev-trailers">' + trailerPills.join('') + '</div>' : '') +
              filesHtml +
              '</div>';
          }).join('') +
          '</div>'
        );
      }

      bodyEl.innerHTML = parts.join('');
      bindDetailState(bodyEl);

      bodyEl.querySelectorAll('[data-copy-sha]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const sha = btn.getAttribute('data-copy-sha') || '';
          const orig = btn.textContent;
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(sha).catch(() => {});
          }
          btn.textContent = 'Copied';
          setTimeout(() => { btn.textContent = orig; }, 1100);
        });
      });

      bodyEl.querySelectorAll('[data-lightbox-url]').forEach((btn) => {
        btn.addEventListener('click', () => {
          openLightbox(btn.getAttribute('data-lightbox-url') || '', btn.getAttribute('data-lightbox-name') || '');
        });
      });
    }

    function computeInspectorSignature(node, state) {
      if (!node) {
        return 'empty:' + uiState.inspectorTab;
      }
      const smartZoneLimit = (state && state.project && state.project.smartZoneLimitTokens) || 100000;
      return JSON.stringify({
        tab: uiState.inspectorTab,
        specMode: uiState.specMode,
        streamAgentFilter: uiState.streamAgentFilter,
        selectedAgentRole: uiState.selectedAgentRole,
        agentGraphMode: uiState.agentGraphMode,
        smartZoneLimit,
        node,
      });
    }

    function renderInspector(state, force = false) {
      const dotEl = document.getElementById('inspectorTopicDot');
      const idEl = document.getElementById('inspectorTicketId');
      const badgesEl = document.getElementById('inspectorBadges');
      const titleEl = document.getElementById('inspectorTicketTitle');
      const bodyEl = document.getElementById('inspectorBody');
      const evCountEl = document.getElementById('evidenceTabCount');

      document.querySelectorAll('[data-inspector-tab]').forEach((btn) => {
        const tab = btn.getAttribute('data-inspector-tab');
        const active = tab === uiState.inspectorTab;
        btn.classList.toggle('active', active);
        btn.setAttribute('aria-selected', String(active));
      });

      const node = (state.nodes || []).find((n) => n.id === uiState.selectedId);
      if (!node) {
        const emptySig = computeInspectorSignature(null, state);
        if (!force && uiState.lastInspectorSignature === emptySig) {
          return;
        }
        uiState.lastInspectorSignature = emptySig;
        dotEl.style.background = '#5d5d66';
        idEl.textContent = 'No ticket selected';
        badgesEl.innerHTML = '';
        titleEl.textContent = 'Select a node on the DAG to inspect activity, spec, and evidence.';
        evCountEl.style.display = 'none';
        bodyEl.innerHTML = '<div class="muted-placeholder">Select any ticket node in the DAG canvas.</div>';
        return;
      }

      if (uiState.lastInspectorTicketId !== node.id) {
        uiState.lastInspectorTicketId = node.id;
        uiState.streamAgentFilter = null;
        uiState.selectedAgentRole = null;
        uiState.agentGraphFittedFor = null;
        uiState.lastInspectorSignature = '';
      }

      const nextSig = computeInspectorSignature(node, state);
      if (!force && uiState.lastInspectorSignature === nextSig) {
        return;
      }

      dotEl.style.background = node.topicColor || '#7a7a85';
      idEl.textContent = node.id;
      titleEl.textContent = node.title;
      const stCls = isDoneStatus(node.effectiveStatus) ? 'done' : node.effectiveStatus;
      badgesEl.innerHTML =
        '<span class="mini-pill ' + escapeHtml(stCls) + '">' + escapeHtml(node.effectiveStatus) + '</span>' +
        '<span class="mini-pill ' + (node.mode === 'hitl' ? 'hitl' : 'afk') + '">' + node.mode.toUpperCase() + '</span>';

      const ev = node.evidence || { commits: [], proof: null, screenshots: [] };
      const evTotal = (Array.isArray(ev.commits) ? ev.commits.length : 0)
        + (Array.isArray(ev.screenshots) ? ev.screenshots.length : 0)
        + (ev.proof ? 1 : 0);
      if (evTotal > 0) {
        evCountEl.textContent = String(evTotal);
        evCountEl.style.display = '';
      } else {
        evCountEl.style.display = 'none';
      }

      if (uiState.inspectorTab === 'graph') {
        renderGraphTab(node, state, bodyEl);
      } else if (uiState.inspectorTab === 'spec') {
        renderSpecTab(node, state, bodyEl);
      } else if (uiState.inspectorTab === 'evidence') {
        renderEvidenceTab(node, bodyEl);
      } else {
        renderStreamTab(node, state, bodyEl);
      }

      uiState.lastInspectorSignature = computeInspectorSignature(node, state);
    }

    function getSearchMatches() {
      if (!uiState.data || !Array.isArray(uiState.data.nodes)) return [];
      const q = uiState.searchQuery.trim().toLowerCase();
      const all = uiState.data.nodes;
      if (!q) return all.slice(0, 12);
      return all.filter((n) => {
        const hay = (n.id + ' ' + n.title + ' ' + n.effectiveStatus + ' ' + n.mode + ' ' + (n.specGroup || '')).toLowerCase();
        return hay.indexOf(q) !== -1;
      }).slice(0, 16);
    }

    function selectSearchMatch(ticketId) {
      if (!uiState.data) return;
      const node = (uiState.data.nodes || []).find((n) => n.id === ticketId);
      if (!node) return;
      if (uiState.selectedSpec !== 'all' && (node.specGroup || 'standalone') !== uiState.selectedSpec) {
        uiState.selectedSpec = 'all';
        uiState.hasFitted = false;
      }
      uiState.selectedId = node.id;
      uiState.searchOpen = false;
      uiState.searchQuery = '';
      const input = document.getElementById('searchInput');
      if (input) {
        input.value = '';
        input.blur();
      }
      renderSearchPopover();
      renderAll();
      centerOnNode(node.id);
    }

    function renderSearchPopover() {
      const pop = document.getElementById('searchPopover');
      const box = document.getElementById('searchBox');
      if (box) box.classList.toggle('expanded', Boolean(uiState.searchOpen));
      if (!pop) return;
      if (!uiState.searchOpen) {
        pop.classList.remove('open');
        return;
      }
      const matches = getSearchMatches();
      if (matches.length === 0) {
        pop.innerHTML = '<div class="search-empty">No matching tickets</div>';
        pop.classList.add('open');
        return;
      }
      if (uiState.searchIndex >= matches.length) {
        uiState.searchIndex = 0;
      }
      pop.innerHTML = matches.map((n, idx) =>
        '<button class="search-item' + (idx === uiState.searchIndex ? ' active' : '') + '" data-search-pick="' + escapeHtml(n.id) + '">' +
        '<span class="search-dot" style="background:' + escapeHtml(n.topicColor || '#7a7a85') + '"></span>' +
        '<div class="search-item-main">' +
        '<div class="search-item-top"><span class="search-item-id">' + escapeHtml(n.id) + '</span></div>' +
        '<div class="search-item-title">' + escapeHtml(n.title) + '</div>' +
        '</div>' +
        '<div class="search-item-meta">' +
        '<span class="search-item-status">' + escapeHtml(n.effectiveStatus) + '</span>' +
        '<span class="search-item-topic">' + escapeHtml(n.specGroup || 'standalone') + '</span>' +
        '</div></button>'
      ).join('');
      pop.classList.add('open');

      pop.querySelectorAll('[data-search-pick]').forEach((btn) => {
        btn.addEventListener('mousedown', (ev) => {
          ev.preventDefault();
          selectSearchMatch(btn.getAttribute('data-search-pick'));
        });
      });
    }

    function renderAll() {
      if (!uiState.data) return;
      ensureSelection(uiState.data);
      renderControls(uiState.data);
      renderTopicLegend(uiState.data);
      renderDag(uiState.data);
      renderAnalyticsDock(uiState.data);
      renderInspector(uiState.data);
      applyLayoutPrefs();
    }

    async function fetchState() {
      try {
        const url = '/api/state?source=' + encodeURIComponent(uiState.selectedSource || 'current');
        const res = await fetch(url, { cache: 'no-store' });
        if (!res.ok) throw new Error('HTTP ' + res.status);
        const json = await res.json();
        uiState.offline = false;
        uiState.data = json;
        renderAll();
      } catch {
        uiState.offline = true;
        if (uiState.data) {
          renderControls(uiState.data);
        }
      }
    }

    function startPolling() {
      if (uiState.pollTimer) clearInterval(uiState.pollTimer);
      uiState.pollTimer = setInterval(() => {
        if (!uiState.paused) {
          fetchState();
        }
      }, 2500);
    }

    function togglePause() {
      uiState.paused = !uiState.paused;
      if (uiState.data) renderControls(uiState.data);
      if (!uiState.paused) fetchState();
    }

    function setupCanvasInteractions() {
      const viewport = document.getElementById('canvasViewport');
      let dragging = false;
      let startX = 0;
      let startY = 0;
      let origPanX = 0;
      let origPanY = 0;

      viewport.addEventListener('mousedown', (e) => {
        if (e.button !== 0) return;
        if (e.target && e.target.closest && e.target.closest('.node-group')) return;
        dragging = true;
        startX = e.clientX;
        startY = e.clientY;
        origPanX = uiState.panX;
        origPanY = uiState.panY;
        viewport.classList.add('dragging');
      });

      window.addEventListener('mousemove', (e) => {
        if (!dragging) return;
        uiState.panX = origPanX + (e.clientX - startX);
        uiState.panY = origPanY + (e.clientY - startY);
        applyViewportTransform();
      });

      window.addEventListener('mouseup', () => {
        if (!dragging) return;
        dragging = false;
        viewport.classList.remove('dragging');
      });

      viewport.addEventListener('wheel', (e) => {
        e.preventDefault();
        const rect = viewport.getBoundingClientRect();
        const mx = e.clientX - rect.left;
        const my = e.clientY - rect.top;
        const factor = e.deltaY < 0 ? 1.1 : 0.9;
        const nextZoom = Math.min(2.2, Math.max(0.25, uiState.zoom * factor));
        const ratio = nextZoom / uiState.zoom;
        uiState.panX = mx - (mx - uiState.panX) * ratio;
        uiState.panY = my - (my - uiState.panY) * ratio;
        uiState.zoom = nextZoom;
        applyViewportTransform();
      }, { passive: false });
    }

    function setupSplitters() {
      const splitterH = document.getElementById('splitterH');
      const splitterV = document.getElementById('splitterV');
      const mainCol = document.getElementById('mainCol');
      const studioRoot = document.getElementById('studioRoot');

      splitterH.addEventListener('pointerdown', (e) => {
        e.preventDefault();
        splitterH.classList.add('dragging');
        document.body.classList.add('resizing-h');
        const rect = mainCol.getBoundingClientRect();

        const onMove = (ev) => {
          const nextDock = Math.round(rect.bottom - ev.clientY - 6);
          uiState.dockHeight = clampDockHeight(nextDock);
          applyLayoutPrefs();
        };

        const onUp = () => {
          splitterH.classList.remove('dragging');
          document.body.classList.remove('resizing-h');
          window.removeEventListener('pointermove', onMove);
          window.removeEventListener('pointerup', onUp);
          saveLayoutPrefs();
        };

        window.addEventListener('pointermove', onMove);
        window.addEventListener('pointerup', onUp);
      });

      splitterV.addEventListener('pointerdown', (e) => {
        e.preventDefault();
        splitterV.classList.add('dragging');
        document.body.classList.add('resizing-v');
        const rect = studioRoot.getBoundingClientRect();

        const onMove = (ev) => {
          const nextInspector = Math.round(rect.right - ev.clientX - 18);
          uiState.inspectorWidth = clampInspectorWidth(nextInspector);
          applyLayoutPrefs();
        };

        const onUp = () => {
          splitterV.classList.remove('dragging');
          document.body.classList.remove('resizing-v');
          window.removeEventListener('pointermove', onMove);
          window.removeEventListener('pointerup', onUp);
          saveLayoutPrefs();
        };

        window.addEventListener('pointermove', onMove);
        window.addEventListener('pointerup', onUp);
      });

      window.addEventListener('resize', () => {
        applyLayoutPrefs();
      });
    }

    let agentGraphResizeObserver = null;

    function setupResizeObservers() {
      const canvasShell = document.getElementById('canvasShell');
      if (typeof ResizeObserver === 'undefined' || !canvasShell) return;
      let lastW = canvasShell.clientWidth;
      let lastH = canvasShell.clientHeight;
      let rafId = 0;
      const observer = new ResizeObserver(() => {
        const nextW = canvasShell.clientWidth;
        const nextH = canvasShell.clientHeight;
        if (nextW <= 0 || nextH <= 0 || (nextW === lastW && nextH === lastH)) {
          return;
        }
        const widthChanged = nextW !== lastW;
        lastW = nextW;
        lastH = nextH;
        if (rafId) cancelAnimationFrame(rafId);
        rafId = requestAnimationFrame(() => {
          rafId = 0;
          if (widthChanged && uiState.data) {
            renderTopicLegend(uiState.data);
          }
          if (uiState.hasFitted && uiState.data) {
            fitView();
          }
        });
      });
      observer.observe(canvasShell);
    }

    loadLayoutPrefs();
    applyLayoutPrefs();
    setupCanvasInteractions();
    setupSplitters();
    setupResizeObservers();

    document.getElementById('sourceSelect').addEventListener('change', (e) => {
      uiState.selectedSource = e.currentTarget.value || 'current';
      uiState.hasFitted = false;
      fetchState();
    });

    document.getElementById('specSelect').addEventListener('change', (e) => {
      uiState.selectedSpec = e.currentTarget.value || 'all';
      uiState.hasFitted = false;
      renderAll();
    });

    document.getElementById('btnCritical').addEventListener('click', () => {
      uiState.highlightCritical = !uiState.highlightCritical;
      renderAll();
    });

    document.getElementById('btnFocusChain').addEventListener('click', () => {
      uiState.focusChain = !uiState.focusChain;
      uiState.hasFitted = false;
      renderAll();
    });

    document.getElementById('btnZoomIn').addEventListener('click', () => {
      const viewport = document.getElementById('canvasViewport');
      const rect = viewport.getBoundingClientRect();
      const cx = rect.width / 2;
      const cy = rect.height / 2;
      const nextZoom = Math.min(2.2, uiState.zoom * 1.18);
      const ratio = nextZoom / uiState.zoom;
      uiState.panX = cx - (cx - uiState.panX) * ratio;
      uiState.panY = cy - (cy - uiState.panY) * ratio;
      uiState.zoom = nextZoom;
      applyViewportTransform();
    });

    document.getElementById('btnZoomOut').addEventListener('click', () => {
      const viewport = document.getElementById('canvasViewport');
      const rect = viewport.getBoundingClientRect();
      const cx = rect.width / 2;
      const cy = rect.height / 2;
      const nextZoom = Math.max(0.25, uiState.zoom / 1.18);
      const ratio = nextZoom / uiState.zoom;
      uiState.panX = cx - (cx - uiState.panX) * ratio;
      uiState.panY = cy - (cy - uiState.panY) * ratio;
      uiState.zoom = nextZoom;
      applyViewportTransform();
    });

    document.getElementById('btnFit').addEventListener('click', () => {
      fitView();
    });

    document.querySelectorAll('[data-inspector-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const nextTab = btn.getAttribute('data-inspector-tab') || 'stream';
        if (uiState.inspectorTab !== nextTab) {
          uiState.inspectorTab = nextTab;
          if (uiState.data) renderInspector(uiState.data, true);
        }
      });
    });

    const searchBox = document.getElementById('searchBox');
    const searchInput = document.getElementById('searchInput');
    if (searchBox) {
      searchBox.addEventListener('click', () => {
        searchInput.focus();
      });
    }
    searchInput.addEventListener('focus', () => {
      uiState.searchOpen = true;
      uiState.searchIndex = 0;
      renderSearchPopover();
    });
    searchInput.addEventListener('input', (e) => {
      uiState.searchQuery = e.currentTarget.value;
      uiState.searchOpen = true;
      uiState.searchIndex = 0;
      renderSearchPopover();
    });
    searchInput.addEventListener('keydown', (e) => {
      const matches = getSearchMatches();
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        if (matches.length > 0) {
          uiState.searchIndex = (uiState.searchIndex + 1) % matches.length;
          renderSearchPopover();
        }
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        if (matches.length > 0) {
          uiState.searchIndex = (uiState.searchIndex - 1 + matches.length) % matches.length;
          renderSearchPopover();
        }
      } else if (e.key === 'Enter') {
        e.preventDefault();
        if (matches[uiState.searchIndex]) {
          selectSearchMatch(matches[uiState.searchIndex].id);
        }
      } else if (e.key === 'Escape') {
        uiState.searchOpen = false;
        searchInput.blur();
        renderSearchPopover();
      }
    });

    document.addEventListener('click', (e) => {
      const wrap = document.getElementById('searchWrap');
      if (wrap && !wrap.contains(e.target)) {
        if (uiState.searchOpen) {
          uiState.searchOpen = false;
          renderSearchPopover();
        }
      }
      if (uiState.topicsPopoverOpen) {
        const pop = document.getElementById('topicsPopover');
        const moreBtn = document.getElementById('btnMoreTopics');
        if ((!pop || !pop.contains(e.target)) && (!moreBtn || !moreBtn.contains(e.target))) {
          closeTopicsPopover();
        }
      }
    });

    document.addEventListener('keydown', (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        searchInput.focus();
        searchInput.select();
        uiState.searchOpen = true;
        renderSearchPopover();
      } else if (e.key === 'Escape') {
        if (uiState.topicsPopoverOpen) {
          closeTopicsPopover();
        }
        closeLightbox();
      }
    });

    document.getElementById('lightboxClose').addEventListener('click', closeLightbox);
    document.getElementById('lightboxModal').addEventListener('click', (e) => {
      if (e.target === e.currentTarget) closeLightbox();
    });

    document.getElementById('btnRefresh').addEventListener('click', () => {
      fetchState();
    });

    document.getElementById('btnPause').addEventListener('click', togglePause);
    document.getElementById('livePill').addEventListener('click', togglePause);

    fetchState();
    startPolling();
  </script>
</body>
</html>`;
}

function serveEvidenceImage(repoRoot, pathname, req, res) {
  const rest = pathname.slice('/api/evidence/'.length);
  const parts = rest.split('/');
  if (parts.length !== 2) {
    res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({ error: 'Not Found' }));
    return;
  }

  let ticketId = '';
  let filename = '';
  try {
    ticketId = decodeURIComponent(parts[0]);
    filename = decodeURIComponent(parts[1]);
  } catch {
    res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({ error: 'Not Found' }));
    return;
  }

  if (!isSafePathSegment(ticketId) || !isSafePathSegment(filename)) {
    res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({ error: 'Not Found' }));
    return;
  }

  const ext = path.extname(filename).toLowerCase();
  const contentType = IMAGE_MIME_TYPES[ext];
  if (!contentType) {
    res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({ error: 'Not Found' }));
    return;
  }

  const evidenceBase = path.resolve(repoRoot, '.agents', 'evidence');
  const targetPath = path.resolve(evidenceBase, ticketId, filename);
  if (!targetPath.startsWith(`${evidenceBase}${path.sep}`)) {
    res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({ error: 'Not Found' }));
    return;
  }

  try {
    const stat = fs.statSync(targetPath);
    if (!stat.isFile()) {
      res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
      res.end(JSON.stringify({ error: 'Not Found' }));
      return;
    }
    const bytes = fs.readFileSync(targetPath);
    res.writeHead(200, {
      'Content-Type': contentType,
      'Content-Length': String(bytes.length),
      'Cache-Control': 'no-store',
    });
    res.end(req.method === 'HEAD' ? undefined : bytes);
  } catch {
    res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({ error: 'Not Found' }));
  }
}

function startServer(repoRoot, host, port) {
  const html = renderDashboardHtml();
  const server = http.createServer((req, res) => {
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      res.writeHead(405, { 'Content-Type': 'application/json; charset=utf-8' });
      res.end(JSON.stringify({ error: 'Method Not Allowed' }));
      return;
    }

    const url = new URL(req.url || '/', `http://${host}:${port}`);
    if (url.pathname === '/api/state') {
      const sourceParam = url.searchParams.get('source') || 'current';
      const state = buildDashboardState(repoRoot, sourceParam);
      const body = JSON.stringify(state);
      res.writeHead(200, {
        'Content-Type': 'application/json; charset=utf-8',
        'Cache-Control': 'no-store',
      });
      res.end(req.method === 'HEAD' ? undefined : body);
      return;
    }

    if (url.pathname.startsWith('/api/evidence/')) {
      serveEvidenceImage(repoRoot, url.pathname, req, res);
      return;
    }

    if (url.pathname === '/' || url.pathname === '/index.html') {
      res.writeHead(200, {
        'Content-Type': 'text/html; charset=utf-8',
        'Cache-Control': 'no-store',
      });
      res.end(req.method === 'HEAD' ? undefined : html);
      return;
    }

    res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({ error: 'Not Found' }));
  });

  server.listen(port, host, () => {
    const addr = server.address();
    const activePort = typeof addr === 'object' && addr ? addr.port : port;
    process.stdout.write(`Agents Workflow Dashboard listening at http://${host}:${activePort} (root: ${repoRoot})\n`);
  });

  const shutdown = () => {
    server.close(() => process.exit(0));
  };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}

const cli = parseCliArgs(process.argv.slice(2));
const repoRoot = resolveRepoRoot(cli.root);

if (cli.once) {
  const state = buildDashboardState(repoRoot);
  fs.writeSync(1, `${JSON.stringify(state, null, 2)}\n`);
} else {
  startServer(repoRoot, cli.host, cli.port);
}
