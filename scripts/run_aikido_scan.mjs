import { spawn, execSync } from 'child_process';
import { readFileSync, readdirSync, statSync, existsSync } from 'fs';
import { join, resolve } from 'path';

function getRepoRoot() {
  try {
    return execSync('git rev-parse --show-toplevel', { encoding: 'utf8', stdio: ['pipe', 'pipe', 'ignore'] }).trim();
  } catch {
    return process.cwd();
  }
}

const ROOT = getRepoRoot();

function getToken() {
  if (process.env.AIKIDO_API_KEY) return process.env.AIKIDO_API_KEY;
  try {
    const p = join(process.env.HOME || '', '.gemini', 'settings.json');
    if (existsSync(p)) {
      const settings = JSON.parse(readFileSync(p, 'utf8'));
      const val = settings.mcpServers?.aikido?.env?.AIKIDO_API_KEY;
      if (val && !val.startsWith('$')) return val;
    }
  } catch {}
  return undefined;
}

const token = getToken();
if (!token) {
  if (process.env.CI) {
    console.warn('Warning: AIKIDO_API_KEY environment variable not set in CI, skipping Aikido scan.');
    process.exit(0);
  }
  console.error('Error: AIKIDO_API_KEY environment variable not set.');
  process.exit(1);
}

function getAllFiles(dir, fileList = []) {
  const files = readdirSync(dir);
  for (const file of files) {
    if (['.git', 'node_modules', '__pycache__', '.venv', 'venv'].includes(file)) continue;
    if (['fix_', 'patch_', 'format_'].some(p => file.startsWith(p)) || file.endsWith('.tmp') || file.endsWith('.bak')) continue;
    const fullPath = join(dir, file);
    const stat = statSync(fullPath);
    if (stat.isDirectory()) {
      getAllFiles(fullPath, fileList);
    } else {
      fileList.push(fullPath);
    }
  }
  return fileList;
}

function getTrackedFiles(dir) {
  try {
    const stdout = execSync('git ls-files', { cwd: dir, encoding: 'utf8', stdio: ['pipe', 'pipe', 'ignore'] });
    const files = stdout
      .split('\n')
      .map(line => line.trim())
      .filter(Boolean)
      .map(rel => resolve(dir, rel))
      .filter(f => existsSync(f) && statSync(f).isFile());
    if (files.length > 0) return files;
  } catch {}
  return getAllFiles(dir);
}

const allFiles = getTrackedFiles(ROOT);
const scanExtensions = ['.py', '.js', '.html', '.css', '.json', '.yml', '.yaml', '.toml', '.sh', 'Dockerfile'];
const filesToScan = allFiles.filter(f => scanExtensions.some(ext => f.endsWith(ext) || f.endsWith('Dockerfile')));

// Pinned: CI runs this with the AIKIDO_API_KEY secret, so never pull an unreviewed @latest. Bump on purpose.
const child = spawn('npx', ['-y', '@aikidosec/mcp@1.0.36'], {
  env: {
    ...process.env,
    AIKIDO_API_KEY: token,
  },
  stdio: ['pipe', 'pipe', 'inherit'],
});

let buffer = '';
const callbacks = new Map();
let nextId = 1;

child.stdout.on('data', (chunk) => {
  buffer += chunk.toString();
  const lines = buffer.split('\n');
  buffer = lines.pop();
  for (const line of lines) {
    if (!line.trim()) continue;
    try {
      const msg = JSON.parse(line);
      if (msg.id && callbacks.has(msg.id)) {
        const cb = callbacks.get(msg.id);
        callbacks.delete(msg.id);
        cb(msg);
      }
    } catch (e) {
      // ignore non-json log lines
    }
  }
});

function callRpc(method, params) {
  return new Promise((resolve) => {
    const id = nextId++;
    callbacks.set(id, resolve);
    child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id, method, params }) + '\n');
  });
}

async function run() {
  console.log('Initializing Aikido MCP scanner...');
  await callRpc('initialize', {
    protocolVersion: '2024-11-05',
    capabilities: {},
    clientInfo: { name: 'aikido-runner', version: '1.0' },
  });
  child.stdin.write(JSON.stringify({ jsonrpc: '2.0', method: 'notifications/initialized' }) + '\n');

  console.log('\n--- 1. Scanning Open Source Dependencies (SCA) ---');
  const manifests = ['requirements.txt', 'requirements-dev.txt', 'pyproject.toml']
    .map(f => join(ROOT, f))
    .filter(f => existsSync(f));

  const ossResult = await callRpc('tools/call', {
    name: 'aikido_oss_dependency_scan',
    arguments: {
      paths: manifests,
      root: ROOT,
      repository_name: 'Everything-about-Bonners/big-berlin-hack',
    },
  });

  const ossText = ossResult.result?.content?.[0]?.text;
  let ossIssues = [];
  try { ossIssues = JSON.parse(ossText); } catch {}
  console.log(`OSS Scan Found: ${ossIssues.length} issue(s)`);
  for (const issue of ossIssues) {
    console.log(` - [${issue.issue_severity}] ${issue.issue_title}: ${issue.issue_description} in ${issue.issue_file} (${issue.issue_remediation})`);
  }

  console.log(`\n--- 2. Scanning SAST, Secrets & IaC (${filesToScan.length} files) ---`);
  const sastResult = await callRpc('tools/call', {
    name: 'aikido_scan_paths',
    arguments: {
      paths: filesToScan,
      root: ROOT,
      repository_name: 'Everything-about-Bonners/big-berlin-hack',
    },
  });

  const sastText = sastResult.result?.content?.[0]?.text;
  let sastData = { issues: [] };
  try { sastData = JSON.parse(sastText); } catch {}
  console.log(`SAST/IaC/Secrets Scan Found: ${sastData.issues.length} issue(s)`);
  for (const issue of sastData.issues) {
    console.log(` - [Sev ${issue.issue_severity}] ${issue.issue_title} (${issue.issue_file}:${issue.issue_start_line})`);
  }

  const allIssues = [...ossIssues, ...sastData.issues];
  function normalizeSeverity(sev) {
    if (typeof sev === 'number') return sev;
    if (typeof sev === 'string') {
      const num = Number(sev);
      if (!isNaN(num)) return num;
      const lower = sev.toLowerCase();
      if (lower.includes('critical')) return 100;
      if (lower.includes('high')) return 70;
      if (lower.includes('medium')) return 50;
      if (lower.includes('low')) return 25;
    }
    return 0;
  }

  // Filter out findings accepted and documented in docs/DECISIONS.md (#40)
  const triagedRules = new Set(['AIK_yaml_github-workflow-action-commit-hash']);
  const untriagedIssues = allIssues.filter(issue => !triagedRules.has(issue.issue_rule_id));
  const maxSev = untriagedIssues.reduce((max, issue) => Math.max(max, normalizeSeverity(issue.issue_severity)), 0);

  if (maxSev >= 50) {
    console.error(`\nError: Found untriaged vulnerabilities with severity 50 or higher (max found: ${maxSev}). Failing build.`);
    child.kill();
    process.exit(1);
  }

  child.kill();
  process.exit(0);
}

run().catch(err => {
  console.error(err);
  child.kill();
  process.exit(1);
});
