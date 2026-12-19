import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { EventEmitter } from 'node:events';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { FakeOpenPlatform } from './fake-open-platform.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

class GatewayProcess extends EventEmitter {
  constructor(config) {
    super();
    this.child = spawn(process.execPath, [path.join(ROOT, 'gateway.mjs')], {
      cwd: ROOT,
      stdio: ['pipe', 'pipe', 'pipe'],
    });
    this.lines = [];
    this.waiters = [];
    this.stdoutRaw = '';
    this.stderrRaw = '';
    this.rest = '';
    this.child.stdout.on('data', (buf) => {
      this.stdoutRaw += buf.toString('utf8');
      this.rest += buf.toString('utf8');
      let at;
      while ((at = this.rest.indexOf('\n')) >= 0) {
        const line = this.rest.slice(0, at);
        this.rest = this.rest.slice(at + 1);
        if (!line.trim()) continue;
        try {
          const obj = JSON.parse(line);
          this.lines.push(obj);
          this.checkWaiters();
        } catch {}
      }
    });
    this.child.stderr.on('data', (buf) => { this.stderrRaw += buf.toString('utf8'); });
    this.child.stdin.write(JSON.stringify(config) + '\n');
  }

  checkWaiters() {
    this.waiters = this.waiters.filter((w) => {
      const hit = this.lines.find(w.pred);
      if (!hit) return true;
      clearTimeout(w.timer);
      w.resolve(hit);
      return false;
    });
  }

  waitLine(pred, timeout = 5000, label = '一行输出') {
    const hit = this.lines.find(pred);
    if (hit) return Promise.resolve(hit);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`等${label}超时；已见：${JSON.stringify(this.lines)}`)), timeout);
      this.waiters.push({ pred, resolve, timer });
    });
  }

  result(id, timeout = 5000) {
    return this.waitLine((x) => x.type === 'result' && x.id === id, timeout, `结果 ${id}`);
  }

  send(obj) {
    this.child.stdin.write(JSON.stringify(obj) + '\n');
  }

  waitExit(timeout = 2000) {
    if (this.child.exitCode !== null) return Promise.resolve([this.child.exitCode, this.child.signalCode]);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('等网关进程退出超时')), timeout);
      this.child.once('exit', (code, signal) => {
        clearTimeout(timer);
        resolve([code, signal]);
      });
    });
  }

  async stop() {
    if (this.child.exitCode !== null) return;
    this.child.kill('SIGTERM');
    await Promise.race([
      new Promise((resolve) => this.child.once('exit', resolve)),
      new Promise((resolve) => setTimeout(resolve, 1000)),
    ]);
    if (this.child.exitCode === null) this.child.kill('SIGKILL');
  }
}

function eventV2(eventType, event, appId, eventId) {
  return {
    schema: '2.0',
    header: {
      event_id: eventId,
      token: 'verification-token-in-fake-event',
      create_time: '1700000000000000',
      event_type: eventType,
      tenant_key: 'tenant_fake',
      app_id: appId,
    },
    event,
  };
}

test('一个进程收发多个应用：事件、命令、卡片应答、流式、历史和打码', { timeout: 20000 }, async (t) => {
  const fake = new FakeOpenPlatform();
  await fake.start();
  const alpha = { name: 'alpha', app_id: ('cli_' + 'a'.repeat(16)), app_secret: 'sec_alpha_不要外泄' };
  const beta = { name: 'beta', app_id: ('cli_' + 'b'.repeat(16)), app_secret: 'sec_beta_不要外泄' };
  const gw = new GatewayProcess({
    domain: fake.domain,
    apps: [alpha, beta],
    card_response: {
      toast: '已收到，正在处理',
      card: {
        schema: '2.0',
        config: { update_multi: true },
        body: { elements: [{ tag: 'markdown', content: '立即更新的卡片' }] },
      },
    },
  });
  t.after(async () => {
    await gw.stop();
    await fake.close();
  });

  await gw.waitLine((x) => x.type === 'ready' && x.apps?.length === 2, 5000, 'ready');
  await fake.waitConnected(alpha.app_id);
  await fake.waitConnected(beta.app_id);

  const msgEvent = eventV2('im.message.receive_v1', {
    sender: { sender_id: { open_id: 'ou_user' }, sender_type: 'user' },
    message: {
      message_id: 'om_in_1',
      chat_id: 'oc_chat_1',
      chat_type: 'p2p',
      message_type: 'text',
      content: JSON.stringify({ text: '主人消息' }),
      create_time: '1700000000000',
    },
  }, alpha.app_id, 'evt_msg_1');
  fake.sendEvent(alpha.app_id, msgEvent);
  const msgLine = await gw.waitLine((x) => x.type === 'event' && x.event_type === 'im.message.receive_v1' && x.app === 'alpha');
  assert.equal(msgLine.chat_id, 'oc_chat_1');
  assert.equal(msgLine.event.message.message_id, 'om_in_1');

  const cardEvent = eventV2('card.action.trigger', {
    operator: { open_id: 'ou_user', user_id: 'u_user', tenant_key: 'tenant_fake' },
    token: 'card-token-1',
    action: { tag: 'button', value: { ok: 1 }, name: 'Button_1' },
    host: 'im_message',
    context: { open_message_id: 'om_card_1', open_chat_id: 'oc_chat_1' },
  }, alpha.app_id, 'evt_card_1');
  const cardStart = Date.now();
  const cardPush = fake.sendEvent(alpha.app_id, cardEvent);
  const cardAck = await cardPush.response;
  const elapsed = Date.now() - cardStart;
  assert.ok(elapsed < 3000, `卡片应答 ${elapsed}ms`);
  console.log(`card_ack_ms=${elapsed}`);
  assert.equal(cardAck.payload.code, 200);
  const ackBody = JSON.parse(Buffer.from(cardAck.payload.data, 'base64').toString('utf8'));
  assert.equal(ackBody.toast.content, '已收到，正在处理');
  assert.equal(ackBody.card.type, 'raw');
  assert.equal(ackBody.card.data.schema, '2.0');
  await gw.waitLine((x) => x.type === 'event' && x.event_type === 'card.action.trigger' && x.app === 'alpha');

  const processingCard = {
    schema: '2.0',
    body: { elements: [{ tag: 'button', text: { tag: 'plain_text', content: '允许一次' }, type: 'primary', disabled: true, disabled_tips: '已收到，正在处理' }] },
  };
  gw.send({ id: 'rule-1', op: 'card_rule', app: 'alpha', key: 'om_card_keyed', toast: '已收到，正在处理', card: processingCard });
  await gw.result('rule-1');
  const keyedEvent = eventV2('card.action.trigger', {
    operator: { open_id: 'ou_user' }, token: 'card-token-keyed',
    action: { tag: 'button', value: { perm: 'p1', c: 'once', n: 'nonce-1' } },
    context: { open_message_id: 'om_card_keyed', open_chat_id: 'oc_chat_1' },
  }, alpha.app_id, 'evt_card_keyed');
  const keyedAck = await fake.sendEvent(alpha.app_id, keyedEvent).response;
  const keyedBody = JSON.parse(Buffer.from(keyedAck.payload.data, 'base64').toString('utf8'));
  assert.equal(keyedBody.toast.content, '已收到，正在处理');
  assert.equal(keyedBody.card.data.body.elements[0].disabled, true, '规则按消息 ID 另存并查到；同步卡片只把按钮置成处理中');
  assert.equal(keyedBody.card.data.body.elements[0].text.content, '允许一次', '不预先写成批准或拒绝');

  gw.send({ id: 'rule-toast-only', op: 'card_rule', app: 'alpha', key: 'om_card_toast_only', toast: '已收到，正在处理' });
  await gw.result('rule-toast-only');
  const toastOnlyEvent = eventV2('card.action.trigger', {
    operator: { open_id: 'ou_user' }, token: 'card-token-toast-only',
    action: { tag: 'button', value: { cmd: '/tasks' } },
    context: { open_message_id: 'om_card_toast_only', open_chat_id: 'oc_chat_1' },
  }, alpha.app_id, 'evt_card_toast_only');
  const toastOnlyAck = await fake.sendEvent(alpha.app_id, toastOnlyEvent).response;
  const toastOnlyBody = JSON.parse(Buffer.from(toastOnlyAck.payload.data, 'base64').toString('utf8'));
  assert.equal(toastOnlyBody.toast.content, '已收到，正在处理');
  assert.equal(Object.hasOwn(toastOnlyBody, 'card'), false, '规则不带卡片时同步应答只回 toast，不禁用非权限卡的按钮');

  const unregistered = eventV2('card.action.trigger', {
    operator: { open_id: 'ou_user' }, token: 'card-token-restarted',
    action: { tag: 'button', value: { perm: 'p2', c: 'deny', _fcb_toast: '已拒绝', _fcb_rule: 'perm-yes' } },
    context: { open_message_id: 'om_card_restart', open_chat_id: 'oc_chat_1' },
  }, alpha.app_id, 'evt_card_restart');
  const restartedAck = await fake.sendEvent(alpha.app_id, unregistered).response;
  const restartedBody = JSON.parse(Buffer.from(restartedAck.payload.data, 'base64').toString('utf8'));
  assert.equal(restartedBody.toast.content, '已收到，正在处理', '按钮值里就算夹带旧私有键也不信：结果只能由 bot 校验后延时更新');

  fake.sendEvent(beta.app_id, eventV2('application.bot.menu_v6', {
    event_key: 'menu_1',
    operator: {
      operator_name: '张三',
      operator_id: { union_id: 'on_user', user_id: 'u_user', open_id: 'ou_user' },
    },
    timestamp: 1700000000,
  }, beta.app_id, 'evt_menu_1'));
  fake.sendEvent(beta.app_id, eventV2('task.task.update_user_access_v2', {
    task_guid: 'task_1', user_id: 'ou_user', access_role: 'viewer',
  }, beta.app_id, 'evt_task_1'));
  const menuLine = await gw.waitLine((x) => x.type === 'event' && x.event_type === 'application.bot.menu_v6' && x.app === 'beta');
  const taskLine = await gw.waitLine((x) => x.type === 'event' && x.event_type === 'task.task.update_user_access_v2' && x.app === 'beta');
  assert.equal(menuLine.event.event_key, 'menu_1');
  assert.equal(taskLine.event.task_guid, 'task_1');

  assert.equal(fake.tokenCount(alpha.app_id), 0);
  gw.send({ id: 'send-1', op: 'send', app: 'alpha', chat_id: 'oc_chat_1', text: '第一条外发' });
  const send1 = await gw.result('send-1');
  assert.equal(send1.ok, true);
  gw.send({ id: 'send-2', op: 'send', app: 'alpha', chat_id: 'oc_chat_1', text: '第二条外发' });
  await gw.result('send-2');
  assert.equal(fake.tokenCount(alpha.app_id), 1, '同一应用多次发送复用缓存租户令牌');

  fake.setUser(alpha.app_id, { open_id: 'ou_owner_alpha', union_id: 'on_owner', user_id: 'u_owner', name: '主人' });
  fake.setUser(beta.app_id, { open_id: 'ou_owner_beta', union_id: 'on_owner', user_id: 'u_owner', name: '主人' });
  gw.send({ id: 'contact-main', op: 'contact_get', app: 'alpha', user_id: 'ou_owner_alpha', user_id_type: 'open_id' });
  const contactMain = await gw.result('contact-main');
  assert.equal(contactMain.data.user.union_id, 'on_owner');
  gw.send({ id: 'contact-beta', op: 'contact_get', app: 'beta', user_id: 'on_owner', user_id_type: 'union_id' });
  const contactBeta = await gw.result('contact-beta');
  assert.equal(contactBeta.data.user.open_id, 'ou_owner_beta', '同一主人的 open_id 按应用不同，contact_get 用调用方指定的应用凭据查');

  const sentId = send1.data.data.message_id;
  gw.send({ id: 'reply-1', op: 'reply', app: 'alpha', message_id: sentId, chat_id: 'oc_chat_1', text: '回复内容' });
  await gw.result('reply-1');
  gw.send({ id: 'react-1', op: 'react', app: 'alpha', message_id: sentId, emoji_type: 'THUMBSUP' });
  await gw.result('react-1');
  gw.send({ id: 'card-up-1', op: 'card_update', app: 'alpha', token: 'card-token-1', card: { schema: '2.0', body: { elements: [] } } });
  await gw.result('card-up-1');
  assert.ok(fake.apiLog.some((x) => x.method === 'POST' && x.path === '/open-apis/interactive/v1/card/update' && x.body.token === 'card-token-1'));

  gw.send({ id: 'stream-start', op: 'stream_start', app: 'alpha', chat_id: 'oc_chat_1', title: '流式原型', text: '' });
  const started = await gw.result('stream-start');
  const streamId = started.data.stream_id;
  assert.ok(started.data.card_id);
  gw.send({ id: 'push-1', op: 'stream_push', app: 'alpha', stream_id: streamId, content: '你好' });
  await gw.result('push-1');
  gw.send({ id: 'push-2', op: 'stream_push', app: 'alpha', stream_id: streamId, content: '你好，世界' });
  await gw.result('push-2');
  gw.send({ id: 'end-1', op: 'stream_end', app: 'alpha', stream_id: streamId, summary: '你好，世界' });
  await gw.result('end-1');

  const pushes = fake.apiLog.filter((x) => x.method === 'PUT' && x.path.endsWith('/content'));
  assert.deepEqual(pushes.map((x) => [x.body.sequence, x.body.content]), [[1, '你好'], [2, '你好，世界']]);
  const settings = fake.apiLog.filter((x) => x.method === 'PATCH' && x.path.endsWith('/settings'));
  assert.equal(settings.length, 1);
  assert.equal(settings[0].body.sequence, 3);
  assert.deepEqual(JSON.parse(settings[0].body.settings), { config: { streaming_mode: false, summary: { content: '你好，世界' } } });

  gw.send({ id: 'stream-reply', op: 'stream_start', app: 'alpha', message_id: sentId, reply_in_thread: true, text: '' });
  const replyStream = await gw.result('stream-reply');
  assert.equal(replyStream.ok, true);
  assert.ok(fake.apiLog.some((x) => x.method === 'POST' && x.path === `/open-apis/im/v1/messages/${sentId}/reply` && x.body.msg_type === 'interactive' && x.body.reply_in_thread === true), '流式卡片可以按原消息引用回复并进话题');
  gw.send({ id: 'stream-reply-end', op: 'stream_end', app: 'alpha', stream_id: replyStream.data.stream_id });
  await gw.result('stream-reply-end');

  gw.send({ id: 'hist-1', op: 'history', app: 'alpha', chat_id: 'oc_chat_1', n: 3 });
  const hist = await gw.result('hist-1');
  assert.equal(hist.data.source, 'memory');
  assert.equal(hist.data.items.length, 3);
  assert.equal(hist.data.items.at(-1).direction, 'out');
  const apiGetsBefore = fake.apiLog.filter((x) => x.method === 'GET' && x.path === '/open-apis/im/v1/messages').length;
  assert.equal(apiGetsBefore, 0, '内存够用时历史不回落接口');
  gw.send({ id: 'hist-2', op: 'history', app: 'alpha', chat_id: 'oc_missing', n: 2 });
  const hist2 = await gw.result('hist-2');
  assert.equal(hist2.data.source, 'api');
  assert.equal(hist2.data.items[0].message_id, 'om_api_1');

  for (let i = 1; i <= 55; i += 1) {
    fake.sendEvent(alpha.app_id, eventV2('im.message.receive_v1', {
      sender: { sender_id: { open_id: 'ou_user' }, sender_type: 'user' },
      message: {
        message_id: `om_cap_${i}`,
        chat_id: 'oc_cap',
        chat_type: 'p2p',
        message_type: 'text',
        content: JSON.stringify({ text: `第${i}条` }),
        create_time: String(1700000000000 + i),
      },
    }, alpha.app_id, `evt_cap_${i}`));
  }
  await gw.waitLine((x) => x.type === 'event' && x.event?.message?.message_id === 'om_cap_55');
  gw.send({ id: 'hist-cap', op: 'history', app: 'alpha', chat_id: 'oc_cap', n: 50 });
  const capHist = await gw.result('hist-cap');
  assert.equal(capHist.data.source, 'memory');
  assert.equal(capHist.data.items.length, 50);
  assert.equal(capHist.data.items.some((x) => x.message_id === 'om_cap_1'), false);
  assert.equal(capHist.data.items.some((x) => x.message_id === 'om_cap_55'), true);
  assert.equal(capHist.data.items[0].message_id, 'om_cap_55', '内存历史按接口同样的新到旧顺序返回');

  gw.send({ id: 'mget-mem', op: 'messages_get', app: 'alpha', message_ids: 'om_cap_55' });
  const mgetMem = await gw.result('mget-mem');
  assert.equal(mgetMem.ok, true);
  assert.equal(mgetMem.data.source, 'memory');
  assert.equal(mgetMem.data.items[0].message_id, 'om_cap_55');
  assert.equal(fake.apiLog.some((x) => x.method === 'GET' && x.path === '/open-apis/im/v1/messages/om_cap_55'), false, '引用消息在内存里时不调单条接口');

  gw.send({ id: 'hist-mem-only', op: 'history', app: 'alpha', chat_id: 'oc_cap', n: 50, memory_only: true });
  const histMemOnly = await gw.result('hist-mem-only');
  assert.equal(histMemOnly.data.source, 'memory');
  assert.equal(histMemOnly.data.complete, true);
  assert.equal(histMemOnly.data.items[0].message_id, 'om_cap_55');
  const apiListsBefore = fake.apiLog.filter((x) => x.method === 'GET' && x.path === '/open-apis/im/v1/messages').length;
  gw.send({ id: 'hist-mem-only-short', op: 'history', app: 'alpha', chat_id: 'oc_missing', n: 2, memory_only: true });
  const histMemOnlyShort = await gw.result('hist-mem-only-short');
  assert.equal(histMemOnlyShort.data.source, 'memory');
  assert.equal(histMemOnlyShort.data.complete, false);
  assert.equal(fake.apiLog.filter((x) => x.method === 'GET' && x.path === '/open-apis/im/v1/messages').length, apiListsBefore, 'memory_only 不完整时不回落机器人接口');
  const missingGetsBefore = fake.apiLog.filter((x) => x.method === 'GET' && x.path === '/open-apis/im/v1/messages/om_missing').length;
  gw.send({ id: 'mget-mem-only-missing', op: 'messages_get', app: 'alpha', message_ids: 'om_missing', memory_only: true });
  const mgetMissing = await gw.result('mget-mem-only-missing');
  assert.equal(mgetMissing.data.complete, false);
  assert.equal(mgetMissing.data.items.length, 0);
  assert.equal(fake.apiLog.filter((x) => x.method === 'GET' && x.path === '/open-apis/im/v1/messages/om_missing').length, missingGetsBefore, 'messages_get memory_only 缺消息时不调单条接口');

  const tenantToken = `t-${alpha.app_id}`;
  fake.sendEvent(alpha.app_id, eventV2('im.message.receive_v1', {
    sender: { sender_id: { open_id: 'ou_user' }, sender_type: 'user' },
    message: {
      message_id: 'om_secret_probe',
      chat_id: 'oc_chat_1',
      chat_type: 'p2p',
      message_type: 'text',
      content: JSON.stringify({ text: `secret=${alpha.app_secret} token=${tenantToken}` }),
      create_time: '1700000001000',
    },
  }, alpha.app_id, 'evt_secret_probe'));
  await gw.waitLine((x) => x.event?.message?.message_id === 'om_secret_probe');
  fake.sendEvent(alpha.app_id, eventV2('im.message.receive_v1', {
    sender: { sender_id: { open_id: 'ou_user' }, sender_type: 'user' },
    message: {
      message_id: 'om_appid_probe',
      chat_id: 'oc_chat_1',
      chat_type: 'p2p',
      message_type: 'text',
      content: JSON.stringify({ text: `app=${alpha.app_id}` }),
      create_time: '1700000001001',
    },
  }, alpha.app_id, 'evt_appid_probe'));
  const appIdLine = await gw.waitLine((x) => x.event?.message?.message_id === 'om_appid_probe');
  assert.equal(JSON.stringify(appIdLine).includes(alpha.app_id), true, 'app_id 不是凭据，事件里出现原样传给 bot');

  const childOutput = gw.stdoutRaw + gw.stderrRaw;
  for (const secret of [alpha.app_secret, beta.app_secret, tenantToken]) {
    assert.equal(childOutput.includes(secret), false, `输出泄漏凭据 ${secret.slice(0, 8)}…`);
  }
});



test('卡片点击和后到消息按事件到达顺序写出', { timeout: 10000 }, async (t) => {
  const fake = new FakeOpenPlatform();
  await fake.start();
  const app = { name: 'alpha', app_id: ('cli_' + 'e'.repeat(16)), app_secret: 'sec_order_不要外泄' };
  const gw = new GatewayProcess({ domain: fake.domain, apps: [app] });
  t.after(async () => {
    await gw.stop();
    await fake.close();
  });
  await gw.waitLine((x) => x.type === 'ready');
  await fake.waitConnected(app.app_id);
  await gw.waitLine((x) => x.type === 'ws_ready' && x.app === 'alpha', 3000, 'ws_ready');

  for (let i = 0; i < 20; i += 1) {
    const cardPush = fake.sendEvent(app.app_id, eventV2('card.action.trigger', {
      operator: { open_id: 'ou_user' }, token: `tok_order_${i}`,
      action: { tag: 'button', value: { n: i } },
      context: { open_message_id: `om_card_order_${i}`, open_chat_id: 'oc_order' },
    }, app.app_id, `evt_card_order_${i}`));
    const msgPush = fake.sendEvent(app.app_id, eventV2('im.message.receive_v1', {
      sender: { sender_id: { open_id: 'ou_user' }, sender_type: 'user' },
      message: {
        message_id: `om_order_${i}`, chat_id: 'oc_order', chat_type: 'p2p', message_type: 'text',
        content: JSON.stringify({ text: `消息${i}` }), create_time: '1700000000000',
      },
    }, app.app_id, `evt_msg_order_${i}`));
    await Promise.all([cardPush.response, msgPush.response]);
  }
  await gw.waitLine((x) => x.type === 'event' && x.event?.message?.message_id === 'om_order_19');
  await gw.waitLine((x) => x.type === 'event' && x.event_type === 'card.action.trigger' && x.event?.token === 'tok_order_19');
  for (let i = 0; i < 20; i += 1) {
    const cardAt = gw.lines.findIndex((x) => x.type === 'event' && x.event_type === 'card.action.trigger' && x.event?.token === `tok_order_${i}`);
    const msgAt = gw.lines.findIndex((x) => x.type === 'event' && x.event?.message?.message_id === `om_order_${i}`);
    assert.ok(cardAt >= 0 && msgAt >= 0, `第 ${i} 对事件都写出`);
    assert.ok(cardAt < msgAt, `第 ${i} 对事件乱序：卡片行 ${cardAt}，消息行 ${msgAt}`);
  }
});


test('副应用长连接失败只写错误，主应用照常接上网关', { timeout: 6000 }, async (t) => {
  const fake = new FakeOpenPlatform();
  await fake.start();
  const alpha = { name: 'alpha', app_id: ('cli_' + 'f'.repeat(16)), app_secret: 'sec_alpha_ws_不要外泄' };
  const beta = { name: 'beta', app_id: ('cli_' + '9'.repeat(16)), app_secret: 'sec_beta_ws_不要外泄' };
  fake.endpointErrors.set(beta.app_id, { code: 10003, msg: 'invalid param' });
  const gw = new GatewayProcess({ domain: fake.domain, apps: [alpha, beta] });
  t.after(async () => {
    await gw.stop();
    await fake.close();
  });
  await gw.waitLine((x) => x.type === 'error' && x.op === 'ws' && x.app === 'beta', 3000, '副应用 ws 错误');
  await gw.waitLine((x) => x.type === 'ws_ready' && x.app === 'alpha', 3000, '主应用 ws_ready');
  await new Promise((resolve) => setTimeout(resolve, 300));
  assert.equal(gw.child.exitCode, null, '副应用连不上不该让整个网关退出');
});


test('副应用端点恢复后按退避重连并接上', { timeout: 8000 }, async (t) => {
  const fake = new FakeOpenPlatform();
  await fake.start();
  const alpha = { name: 'alpha', app_id: ('cli_' + '7'.repeat(16)), app_secret: 'sec_alpha_retry_不要外泄' };
  const beta = { name: 'beta', app_id: ('cli_' + '8'.repeat(16)), app_secret: 'sec_beta_retry_不要外泄' };
  fake.endpointErrors.set(beta.app_id, { code: 10003, msg: 'invalid param' });
  const gw = new GatewayProcess({ domain: fake.domain, apps: [alpha, beta] });
  t.after(async () => {
    await gw.stop();
    await fake.close();
  });
  const firstError = await gw.waitLine((x) => x.type === 'error' && x.op === 'ws' && x.app === 'beta', 3000, '副应用第一次 ws 错误');
  assert.equal(firstError.failures, 1);
  const ready = gw.waitLine((x) => x.type === 'ws_ready' && x.app === 'beta', 6000, '副应用恢复后的 ws_ready');
  setTimeout(() => fake.endpointErrors.delete(beta.app_id), 400);
  await ready;
  assert.equal(gw.child.exitCode, null);
});

test('长连接端点拒绝时网关报错退出，不留在假 ready 状态', { timeout: 5000 }, async (t) => {
  const fake = new FakeOpenPlatform();
  await fake.start();
  t.after(async () => { await fake.close(); });
  const app = { name: 'alpha', app_id: ('cli_' + 'd'.repeat(16)), app_secret: 'sec_ws_bad_不要外泄' };
  fake.endpointErrors.set(app.app_id, { code: 10003, msg: 'invalid param' });
  const gw = new GatewayProcess({ domain: fake.domain, apps: [app] });
  await gw.waitLine((x) => x.type === 'error' && x.op === 'ws', 3000, 'ws 错误');
  const [code] = await gw.waitExit();
  assert.equal(code, 1);
});

test('启动配置坏了立即退出，不留挂着 stdin 的孤儿', { timeout: 5000 }, async () => {
  const gw = new GatewayProcess({ apps: [] });
  await gw.waitLine((x) => x.type === 'error' && x.op === 'config');
  const [code] = await gw.waitExit();
  assert.equal(code, 1);
});

test('stdin 关掉以后网关自己退出', { timeout: 10000 }, async (t) => {
  const fake = new FakeOpenPlatform();
  await fake.start();
  t.after(async () => { await fake.close(); });
  const app = { name: 'alpha', app_id: ('cli_' + 'c'.repeat(16)), app_secret: 'sec_stdin_不要外泄' };
  const gw = new GatewayProcess({ domain: fake.domain, apps: [app] });
  await gw.waitLine((x) => x.type === 'ready');
  gw.child.stdin.end();
  const [code] = await gw.waitExit();
  assert.equal(code, 0);
});

test('流式状态关闭即删：重复关闭幂等成功，未知卡片报错', { timeout: 10000 }, async (t) => {
  const fake = new FakeOpenPlatform();
  await fake.start();
  const alpha = { name: 'alpha', app_id: ('cli_' + 'a'.repeat(16)), app_secret: 'sec_alpha' };
  const gw = new GatewayProcess({ domain: fake.domain, apps: [alpha] });
  t.after(async () => {
    await gw.stop();
    await fake.close();
  });
  await gw.waitLine((x) => x.type === 'ready', 5000, 'ready');
  await fake.waitConnected(alpha.app_id);

  gw.send({ id: 'ss', op: 'stream_start', app: 'alpha', chat_id: 'oc_c', text: '' });
  const started = await gw.result('ss');
  const sid = started.data.stream_id;
  gw.send({ id: 'sp', op: 'stream_push', app: 'alpha', stream_id: sid, content: '半' });
  await gw.result('sp');
  gw.send({ id: 'se', op: 'stream_end', app: 'alpha', stream_id: sid });
  const ended = await gw.result('se');
  assert.equal(ended.ok, true);

  gw.send({ id: 'se2', op: 'stream_end', app: 'alpha', stream_id: sid });
  const again = await gw.result('se2');
  assert.equal(again.ok, true, '重复关闭幂等成功：调用方超时重试不该吃错');

  const settingsBefore = fake.apiLog.filter((x) => x.method === 'PATCH' && x.path.endsWith('/settings')).length;
  assert.equal(settingsBefore, 1, '重复关闭不再调接口');

  gw.send({ id: 'sp2', op: 'stream_push', app: 'alpha', stream_id: sid, content: '关掉以后还推' });
  const pushAfter = await gw.waitLine((x) => x.type === 'error' && x.id === 'sp2');
  assert.ok(pushAfter.error.includes('未知流式卡片'), '关掉以后状态已删：再推报错而不是写到没人看的卡上');

  gw.send({ id: 'se3', op: 'stream_end', app: 'alpha', stream_id: 'stream_不存在的' });
  const missing = await gw.waitLine((x) => x.type === 'error' && x.id === 'se3');
  assert.ok(missing.error.includes('未知流式卡片'), '没开过的卡片关闭照旧报错');
});

test('网关重启后不认识旧流：按 card_id 直接关卡片实体', { timeout: 10000 }, async (t) => {
  const fake = new FakeOpenPlatform();
  await fake.start();
  const alpha = { name: 'alpha', app_id: ('cli_' + '2'.repeat(16)), app_secret: 'sec_alpha_restart' };
  let gw = new GatewayProcess({ domain: fake.domain, apps: [alpha] });
  t.after(async () => {
    await gw.stop();
    await fake.close();
  });
  await gw.waitLine((x) => x.type === 'ready', 5000, 'ready');
  await fake.waitConnected(alpha.app_id);

  gw.send({ id: 'restart-stream-start', op: 'stream_start', app: 'alpha', chat_id: 'oc_restart', text: '' });
  const started = await gw.result('restart-stream-start');
  const cardId = started.data.card_id;
  const streamId = started.data.stream_id;
  gw.send({ id: 'restart-stream-push', op: 'stream_push', app: 'alpha', stream_id: streamId, content: '重启前推到一半的话' });
  await gw.result('restart-stream-push');
  const settingsBefore = fake.apiLog.filter((x) => x.method === 'PATCH' && x.path.endsWith('/settings')).length;
  await gw.stop();

  gw = new GatewayProcess({ domain: fake.domain, apps: [alpha] });
  await gw.waitLine((x) => x.type === 'ready', 5000, '重启后的 ready');
  gw.send({ id: 'close-by-card', op: 'stream_end_card', app: 'alpha', card_id: cardId, summary: '已中断，见下条' });
  const closed = await gw.result('close-by-card');
  assert.equal(closed.ok, true, '新网关不认识旧 stream_id，也要能按 card_id 关旧卡');
  const settings = fake.apiLog.filter((x) => x.method === 'PATCH' && x.path.endsWith('/settings'));
  assert.equal(settings.length, settingsBefore + 1);
  assert.deepEqual(JSON.parse(settings.at(-1).body.settings), { config: { streaming_mode: false, summary: { content: '已中断，见下条' } } });
  assert.ok(settings.at(-1).path.includes(`/${cardId}/settings`));
});

test('撤回事件标 deleted：取前文跳过，接口路径对照', { timeout: 10000 }, async (t) => {
  const fake = new FakeOpenPlatform();
  await fake.start();
  const alpha = { name: 'alpha', app_id: ('cli_' + 'a'.repeat(16)), app_secret: 'sec_alpha' };
  const gw = new GatewayProcess({ domain: fake.domain, apps: [alpha] });
  t.after(async () => {
    await gw.stop();
    await fake.close();
  });
  await gw.waitLine((x) => x.type === 'ready', 5000, 'ready');
  await fake.waitConnected(alpha.app_id);
  await gw.waitLine((x) => x.type === 'ws_ready' && x.app === 'alpha', 5000, 'ws_ready');

  for (let i = 1; i <= 3; i += 1) {
    fake.sendEvent(alpha.app_id, eventV2('im.message.receive_v1', {
      sender: { sender_id: { open_id: 'ou_user' }, sender_type: 'user' },
      message: {
        message_id: `om_r_${i}`,
        chat_id: 'oc_r',
        chat_type: 'p2p',
        message_type: 'text',
        content: JSON.stringify({ text: `第${i}条` }),
        create_time: String(1700000000000 + i),
      },
    }, alpha.app_id, `evt_r_${i}`));
  }
  await gw.waitLine((x) => x.type === 'event' && x.event?.message?.message_id === 'om_r_3');

  fake.sendEvent(alpha.app_id, eventV2('im.message.recalled_v1', {
    message_id: 'om_r_2', chat_id: 'oc_r', recall_time: '1700000000100',
  }, alpha.app_id, 'evt_recall_1'));
  await gw.waitLine((x) => x.type === 'event' && x.event_type === 'im.message.recalled_v1', 5000, '撤回事件照常转发');

  gw.send({ id: 'h1', op: 'history', app: 'alpha', chat_id: 'oc_r', n: 3 });
  const hist = await gw.result('h1');
  const ids = hist.data.items.map((x) => x.message_id);
  assert.deepEqual(ids.sort(), ['om_r_1', 'om_r_3'], '撤回的那条不进前文');
  assert.equal(hist.data.items.some((x) => x.deleted), false);
});

test('话题里撤回的消息也标 deleted，不进话题前文', { timeout: 10000 }, async (t) => {
  const fake = new FakeOpenPlatform();
  await fake.start();
  const alpha = { name: 'alpha', app_id: ('cli_' + '3'.repeat(16)), app_secret: 'sec_alpha_thread_recall' };
  const gw = new GatewayProcess({ domain: fake.domain, apps: [alpha] });
  t.after(async () => {
    await gw.stop();
    await fake.close();
  });
  await gw.waitLine((x) => x.type === 'ready', 5000, 'ready');
  await fake.waitConnected(alpha.app_id);
  await gw.waitLine((x) => x.type === 'ws_ready' && x.app === 'alpha', 5000, 'ws_ready');

  for (let i = 1; i <= 2; i += 1) {
    fake.sendEvent(alpha.app_id, eventV2('im.message.receive_v1', {
      sender: { sender_id: { open_id: 'ou_user' }, sender_type: 'user' },
      message: {
        message_id: `om_t${i}`,
        chat_id: 'oc_topic_parent',
        thread_id: 'omt_topic',
        chat_type: 'group',
        message_type: 'text',
        content: JSON.stringify({ text: `话题第${i}条` }),
        create_time: String(1700000000000 + i),
      },
    }, alpha.app_id, `evt_t_${i}`));
  }
  await gw.waitLine((x) => x.type === 'event' && x.event?.message?.message_id === 'om_t2');

  fake.sendEvent(alpha.app_id, eventV2('im.message.recalled_v1', {
    message_id: 'om_t1', chat_id: 'oc_topic_parent', recall_time: '1700000000100', recall_type: 'message_owner',
  }, alpha.app_id, 'evt_recall_thread'));
  await gw.waitLine((x) => x.type === 'event' && x.event_type === 'im.message.recalled_v1', 5000, '话题撤回事件照常转发');

  gw.send({ id: 'thread-history', op: 'history', app: 'alpha', chat_id: 'oc_topic_parent', thread_id: 'omt_topic', n: 2 });
  const hist = await gw.result('thread-history');
  assert.deepEqual(hist.data.items.map((x) => x.message_id), ['om_t2'], '撤回事件只带 chat_id 时也要找到话题容器里的那条');
});

test('群聊内存判不完整：memory_only 回落，私聊照旧完整', { timeout: 10000 }, async (t) => {
  const fake = new FakeOpenPlatform();
  await fake.start();
  const alpha = { name: 'alpha', app_id: ('cli_' + 'a'.repeat(16)), app_secret: 'sec_alpha' };
  const gw = new GatewayProcess({ domain: fake.domain, apps: [alpha] });
  t.after(async () => {
    await gw.stop();
    await fake.close();
  });
  await gw.waitLine((x) => x.type === 'ready', 5000, 'ready');
  await fake.waitConnected(alpha.app_id);
  await gw.waitLine((x) => x.type === 'ws_ready' && x.app === 'alpha', 5000, 'ws_ready');

  for (const [chat, chatType, tag] of [['oc_grp', 'group', 'g'], ['oc_p2p', 'p2p', 'p']]) {
    for (let i = 1; i <= 3; i += 1) {
      fake.sendEvent(alpha.app_id, eventV2('im.message.receive_v1', {
        sender: { sender_id: { open_id: 'ou_user' }, sender_type: 'user' },
        message: {
          message_id: `om_${tag}_${i}`,
          chat_id: chat,
          chat_type: chatType,
          message_type: 'text',
          content: JSON.stringify({ text: `${tag}${i}` }),
          create_time: String(1700000000000 + i),
        },
      }, alpha.app_id, `evt_${tag}_${i}`));
    }
  }
  await gw.waitLine((x) => x.type === 'event' && x.event?.message?.message_id === 'om_p_3');

  gw.send({ id: 'hg', op: 'history', app: 'alpha', chat_id: 'oc_grp', n: 3, memory_only: true });
  const grp = await gw.result('hg');
  assert.equal(grp.data.complete, false, '群聊条数凑够也不算完整：read_as=user 要回落用户身份接口');
  gw.send({ id: 'hp', op: 'history', app: 'alpha', chat_id: 'oc_p2p', n: 3, memory_only: true });
  const p2p = await gw.result('hp');
  assert.equal(p2p.data.complete, true, '私聊内存照旧完整');
});

test('慢 stream_push 不阻塞其他命令，同流操作仍严格串行且序号单调', { timeout: 15000 }, async (t) => {
  const fake = new FakeOpenPlatform();
  await fake.start();
  const alpha = { name: 'alpha', app_id: ('cli_' + '1'.repeat(16)), app_secret: 'sec_alpha_conc' };
  const gw = new GatewayProcess({ domain: fake.domain, apps: [alpha] });
  t.after(async () => {
    await gw.stop();
    await fake.close();
  });
  await gw.waitLine((x) => x.type === 'ready', 5000, 'ready');
  await fake.waitConnected(alpha.app_id);
  await gw.waitLine((x) => x.type === 'ws_ready' && x.app === 'alpha', 5000, 'ws_ready');

  gw.send({ id: 's-start', op: 'stream_start', app: 'alpha', chat_id: 'oc_conc', text: '开' });
  const started = await gw.result('s-start');
  const streamId = started.data.stream_id;

  const original = fake.handleHttp.bind(fake);
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  let seenResolve;
  const seen = new Promise((resolve) => { seenResolve = resolve; });
  let delay = true;
  fake.handleHttp = async (req, res) => {
    const path = new URL(req.url, fake.domain).pathname;
    if (delay && req.method === 'PUT' && /\/cards\/[^/]+\/elements\/[^/]+\/content$/.test(path)) {
      delay = false;
      seenResolve();
      await gate;
    }
    return original(req, res);
  };
  t.after(() => release());

  gw.send({ id: 's-slow', op: 'stream_push', app: 'alpha', stream_id: streamId, content: '慢帧' });
  await seen;

  const startedAt = Date.now();
  gw.send({ id: 'react-fast', op: 'react', app: 'alpha', message_id: 'om_react_any', emoji_type: 'THUMBSUP' });
  gw.send({ id: 'history-fast', op: 'history', app: 'alpha', chat_id: 'oc_conc', n: 1 });
  const [reactRes, histRes] = await Promise.all([
    gw.result('react-fast', 1500),
    gw.result('history-fast', 1500),
  ]);
  assert.equal(reactRes.ok, true);
  assert.equal(histRes.ok, true);
  assert.equal(histRes.data.source, 'memory');
  assert.ok(Date.now() - startedAt < 1500, '慢推送期间 react / history 立即完成');

  gw.send({ id: 's-next', op: 'stream_push', app: 'alpha', stream_id: streamId, content: '慢帧后' });
  gw.send({ id: 's-end', op: 'stream_end', app: 'alpha', stream_id: streamId, summary: '慢帧后' });
  await new Promise((resolve) => setTimeout(resolve, 150));
  assert.equal(gw.lines.some((x) => x.type === 'result' && x.id === 's-next'), false, '同流下一帧排在慢推送之后');
  assert.equal(gw.lines.some((x) => x.type === 'result' && x.id === 's-end'), false, '同流 stream_end 也排在慢推送之后');

  release();
  await gw.result('s-slow');
  await gw.result('s-next');
  await gw.result('s-end');

  const pushes = fake.apiLog.filter((x) => x.method === 'PUT' && x.path.endsWith('/content'));
  assert.deepEqual(pushes.map((x) => [x.body.sequence, x.body.content]), [[1, '慢帧'], [2, '慢帧后']]);
  const settings = fake.apiLog.filter((x) => x.method === 'PATCH' && x.path.endsWith('/settings'));
  assert.equal(settings.length, 1);
  assert.equal(settings[0].body.sequence, 3);
});

test('私聊 history memory_only 命中 since_ids / since_ts 即完整，群聊仍不完整', { timeout: 10000 }, async (t) => {
  const fake = new FakeOpenPlatform();
  await fake.start();
  const alpha = { name: 'alpha', app_id: ('cli_' + '4'.repeat(16)), app_secret: 'sec_alpha_since' };
  const gw = new GatewayProcess({ domain: fake.domain, apps: [alpha] });
  t.after(async () => {
    await gw.stop();
    await fake.close();
  });
  await gw.waitLine((x) => x.type === 'ready', 5000, 'ready');
  await fake.waitConnected(alpha.app_id);
  await gw.waitLine((x) => x.type === 'ws_ready' && x.app === 'alpha', 5000, 'ws_ready');

  for (const [chat, chatType, tag] of [['oc_p2p_since', 'p2p', 'p'], ['oc_grp_since', 'group', 'g']]) {
    for (let i = 1; i <= 3; i += 1) {
      fake.sendEvent(alpha.app_id, eventV2('im.message.receive_v1', {
        sender: { sender_id: { open_id: 'ou_user' }, sender_type: 'user' },
        message: {
          message_id: `om_${tag}_${i}`,
          chat_id: chat,
          chat_type: chatType,
          message_type: 'text',
          content: JSON.stringify({ text: `${tag}${i}` }),
          create_time: String(1700000000000 + i),
        },
      }, alpha.app_id, `evt_${tag}_${i}`));
    }
  }
  await gw.waitLine((x) => x.type === 'event' && x.event?.message?.message_id === 'om_p_3');
  await gw.waitLine((x) => x.type === 'event' && x.event?.message?.message_id === 'om_g_3');

  gw.send({ id: 'same-p2p', op: 'history', app: 'alpha', chat_id: 'oc_p2p_since', n: 30, memory_only: true, since_ids: ['om_p_2'] });
  const sameP2p = await gw.result('same-p2p');
  assert.equal(sameP2p.data.complete, true, '私聊条数不到 30，命中见过的消息 ID 即完整');
  assert.deepEqual(sameP2p.data.items.map((x) => x.message_id), ['om_p_3', 'om_p_2', 'om_p_1']);

  gw.send({ id: 'same-p2p-single', op: 'history', app: 'alpha', chat_id: 'oc_p2p_since', n: 30, memory_only: true, since_id: 'om_p_3' });
  const sameSingle = await gw.result('same-p2p-single');
  assert.equal(sameSingle.data.complete, true, 'since_id 单个写法同样命中');

  gw.send({ id: 'same-p2p-miss', op: 'history', app: 'alpha', chat_id: 'oc_p2p_since', n: 30, memory_only: true, since_ids: ['om_unknown'] });
  const miss = await gw.result('same-p2p-miss');
  assert.equal(miss.data.complete, false, '没见过的消息 ID 不能当连续');

  const nowMs = Date.now();
  gw.send({ id: 'same-p2p-ts-ok', op: 'history', app: 'alpha', chat_id: 'oc_p2p_since', n: 30, memory_only: true, since_ts: nowMs + 1000 });
  const tsOk = await gw.result('same-p2p-ts-ok');
  assert.equal(tsOk.data.complete, true, 'since_ts 在这次长连接就绪之后算连续');
  gw.send({ id: 'same-p2p-ts-old', op: 'history', app: 'alpha', chat_id: 'oc_p2p_since', n: 30, memory_only: true, since_ts: nowMs - 60000 });
  const tsOld = await gw.result('same-p2p-ts-old');
  assert.equal(tsOld.data.complete, false, 'since_ts 早于就绪时刻可能有断档');

  gw.send({ id: 'same-group', op: 'history', app: 'alpha', chat_id: 'oc_grp_since', n: 30, memory_only: true, since_ids: ['om_g_2'] });
  const group = await gw.result('same-group');
  assert.equal(group.data.complete, false, '群聊即便命中 since_ids 也不放宽');
});
