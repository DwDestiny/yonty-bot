// PSS 测量：假开放平台 + 1/5 个长连接应用；不连真飞书、不用真凭据。
// Input:  无命令行参数；启本地 gateway.mjs 和假开放平台，分别测 1/5 个长连接应用
// Output: stdout 两行 JSON（apps、pss_kb、rss_kb）
// Pos:    飞书共享网关的离线 PSS 测量脚本

import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { FakeOpenPlatform } from './test/fake-open-platform.mjs';

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function launch(config) {
  const child = spawn(process.execPath, [path.join(ROOT, 'gateway.mjs')], {
    cwd: ROOT,
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  const lines = [];
  let rest = '';
  child.stdout.on('data', (buf) => {
    rest += buf.toString('utf8');
    let at;
    while ((at = rest.indexOf('\n')) >= 0) {
      const line = rest.slice(0, at);
      rest = rest.slice(at + 1);
      try { lines.push(JSON.parse(line)); } catch {}
    }
  });
  child.stdin.write(JSON.stringify(config) + '\n');
  return { child, lines };
}

function waitLine(gw, pred, label, timeout = 5000) {
  const hit = gw.lines.find(pred);
  if (hit) return Promise.resolve(hit);
  return new Promise((resolve, reject) => {
    const started = Date.now();
    const timer = setInterval(() => {
      const got = gw.lines.find(pred);
      if (got) {
        clearInterval(timer);
        resolve(got);
      } else if (Date.now() - started > timeout) {
        clearInterval(timer);
        reject(new Error(`等${label}超时：${JSON.stringify(gw.lines)}`));
      }
    }, 20);
  });
}

async function measure(fake, count) {
  const apps = Array.from({ length: count }, (_, i) => ({
    name: `m${i}`,
    app_id: 'cli_' + String(i + 1).padStart(16, '0'),
    app_secret: `measure-secret-${i + 1}`,
  }));
  const gw = launch({ domain: fake.domain, apps });
  try {
    await waitLine(gw, (x) => x.type === 'ready', 'ready');
    await Promise.all(apps.map((app) => fake.waitConnected(app.app_id)));
    await sleep(500);
    gw.child.stdin.write(JSON.stringify({ id: `pss-${count}`, op: 'pss' }) + '\n');
    const got = await waitLine(gw, (x) => x.type === 'result' && x.id === `pss-${count}`, 'PSS 结果');
    return { apps: count, pss_kb: got.data.pss_kb, rss_kb: got.data.rss_kb };
  } finally {
    gw.child.kill('SIGTERM');
    await sleep(100);
    if (!gw.child.killed) gw.child.kill('SIGKILL');
  }
}

const fake = new FakeOpenPlatform();
await fake.start();
try {
  const one = await measure(fake, 1);
  console.log(JSON.stringify(one));
  const five = await measure(fake, 5);
  console.log(JSON.stringify(five));
} finally {
  await fake.close();
}
