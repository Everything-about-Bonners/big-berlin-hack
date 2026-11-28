import { spawn } from 'child_process';
import { readFileSync, readdirSync, statSync, existsSync } from 'fs';
import { join, relative } from 'path';

const ROOT = process.cwd();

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
  console.error('Error: AIKIDO_API_KEY environment variable not set.');
  process.exit(1);
}

function getAllFiles(dir, fileList = []) {
  const files = readdirSync(dir);
  for (const file of files) {
    if (['.git', 'node_modules', '__pycache__', '.venv', 'venv'].includes(file)) continue;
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

const allFiles = getAllFiles(ROOT);
const scanExtensions = ['.py', '.js', '.html', '.css', '.json', '.yml', '.yaml', '.toml', '.sh', 'Dockerfile'];
const filesToScan = allFiles.filter(f => scanExtensions.some(ext => f.endsWith(ext) || f.endsWith('Dockerfile')));

const child = spawn('npx', ['-y', '@aikidosec/mcp@latest'], {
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

  child.kill();
  process.exit(0);
}

run().catch(err => {
  console.error(err);
  child.kill();
  process.exit(1);
});
