#!/usr/bin/env node
// 飞书多应用网关：stdin 第一行配置、之后一行一个命令；stdout 一行一个 JSON 事件或结果。
// 只用官方 @larksuiteoapi/node-sdk 和官方开放接口形状，不读文件、不连实例、不写凭据。
// Input:  stdin 第一行 JSON 配置（domain、apps），之后一行一个 JSON 命令
// Output: stdout 一行一个 JSON 事件或结果；错误也走 JSON 行，启动失败退出码 1
// Pos:    飞书共享网关的 Node 进程入口，由渠道层起子进程调用

import readline from 'node:readline';
import { readFile } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import * as lark from '@larksuiteoapi/node-sdk';

const EVENT_TYPES = [
  'im.message.receive_v1',
  'im.message.recalled_v1',
  'card.action.trigger',
  'application.bot.menu_v6',
  'task.task.update_user_access_v2',
];

const silentLogger = {
  trace() {}, debug() {}, info() {}, warn() {}, error() {},
};

const apps = new Map();
const histories = new Map();   // `${app}:${chat_id 或 thread_id}` -> 最近 50 条收发
const streams = new Map();     // stream_id -> 流式卡片状态
const STREAMS_MAX = 200;       // 流式状态上限兜底：正常关闭即删，这张表只兜着漏掉的；超了丢最老的
const closedStreams = new Map();  // stream_id -> true：关过的留着认门（重复 stream_end 幂等成功），先进先出限 500
const secrets = [];
const appSecrets = new Set();   // 初始 app_secret 永不淘汰
const SECRETS_DYNAMIC_MAX = 64;   // 动态 token 只留最近 64 条，长期运行不随轮换无限涨
let cardRule = { toast: '已收到，正在处理' };
const cardRules = new Map();   // 卡片消息/实体 ID -> 这张卡片点下去的同步应答；按钮值里不夹带规则键
let started = false;
let readyPromise = null;
const streamQueues = new Map();   // stream_id / card_id -> 这条流自己的串行链；完成即删，不跟着进程越积越多

function rememberSecret(value, { fixed = false } = {}) {
  if (typeof value !== 'string' || !value) return;
  if (fixed) appSecrets.add(value);
  if (secrets.includes(value)) return;
  secrets.push(value);
  let extra = secrets.filter((x) => !appSecrets.has(x)).length - SECRETS_DYNAMIC_MAX;
  for (let i = 0; i < secrets.length && extra > 0; ) {
    if (appSecrets.has(secrets[i])) { i += 1; continue; }
    secrets.splice(i, 1);
    extra -= 1;
  }
}

function scrubString(s) {
  let out = String(s);
  for (const secret of secrets) {
    if (secret) out = out.split(secret).join('***');
  }
  return out;
}

function scrub(value) {
  if (typeof value === 'string') return scrubString(value);
  if (Array.isArray(value)) return value.map(scrub);
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, scrub(v)]));
  }
  return value;
}

let outputQueue = Promise.resolve();

function writeNow(obj) {
  const line = JSON.stringify(scrub(obj)) + '\n';
  return new Promise((resolve) => process.stdout.write(line, resolve));
}

function writeLine(obj) {
  // stdout 也排队：卡片事件为等同步应答晚一点写时，后到的事件和命令结果仍排在它后面。
  outputQueue = outputQueue.then(() => writeNow(obj));
  return outputQueue;
}

function writeEventLineAfter(obj, after) {
  outputQueue = outputQueue.then(() => after).then(() => writeNow(obj));
  return outputQueue;
}

function writeError(error, extra = {}) {
  writeLine({ type: 'error', error: error?.message || String(error), ...extra });
}

let exiting = false;
function fatalError(error, extra = {}) {
  /** 启动失败要真的死掉：只置 exitCode 时 readline 还开着，服务看到的会是一个永远不 ready 的孤儿。 */
  if (exiting) return;
  exiting = true;
  const line = JSON.stringify(scrub({ type: 'error', error: error?.message || String(error), ...extra })) + '\n';
  outputQueue = outputQueue.then(() => new Promise((resolve) => process.stdout.write(line, resolve))).then(() => process.exit(1));   // 致命错误也排在已收到的事件后写出
  setTimeout(() => process.exit(1), 200);
}

class SecretCache {
  /** node-sdk 的令牌缓存，顺手把缓存进去的 tenant/app access token 登记进打码清单；app_id 不是秘密，不打。 */
  constructor(remember) {
    this.values = new Map();
    this.remember = remember;
  }

  cacheKey(key, options) {
    const ns = options && options.namespace;
    return ns ? `${ns}/${String(key)}` : key;
  }

  async get(key, options) {
    const k = this.cacheKey(key, options);
    const data = this.values.get(k);
    if (!data) return undefined;
    if (!data.expiredTime || data.expiredTime - Date.now() > 0) return data.value;
    this.values.delete(k);
    return undefined;
  }

  async set(key, value, expiredTime, options) {
    if (typeof value === 'string' && value.length >= 8) this.remember(value);
    this.values.set(this.cacheKey(key, options), { value, expiredTime });
    return true;
  }
}

function needApp(cmd) {
  const app = apps.get(cmd.app);
  if (!app) throw new Error(`未知应用：${cmd.app || '(空)'}`);
  return app;
}

function streamQueueKey(cmd) {
  const op = cmd && cmd.op;
  if (op === 'stream_start' || op === 'stream_push' || op === 'stream_end') {
    return cmd.stream_id ? `stream:${cmd.stream_id}` : '';
  }
  if (op === 'stream_end_card') {
    if (!cmd.card_id) return '';
    for (const [streamId, stream] of streams.entries()) {
      if (stream.card_id === cmd.card_id) return `stream:${streamId}`;   // 正在用的卡：和它的 push/end 同一条链
    }
    return `card:${cmd.card_id}`;   // 重启后不认识的旧卡：按卡片实体自己串行
  }
  return '';
}

function enqueueStream(key, run) {
  if (!key) return run();
  const prev = streamQueues.get(key) || Promise.resolve();
  const next = prev.catch(() => {}).then(run);
  const tail = next.catch(() => {});
  streamQueues.set(key, tail);
  tail.then(() => { if (streamQueues.get(key) === tail) streamQueues.delete(key); });
  return next;
}

function historyKey(appName, chatId) {
  return `${appName}:${chatId}`;
}

function remember(appName, chatId, item) {
  if (!chatId) return;
  const key = historyKey(appName, chatId);
  const list = histories.get(key) || [];
  const row = { at: Date.now(), ...item };
  const old = row.message_id ? list.findIndex((x) => x.message_id === row.message_id) : -1;
  if (old >= 0) list[old] = row;
  else list.push(row);
  while (list.length > 50) list.shift();
  histories.set(key, list);
}

function memoryHistory(appName, chatId) {
  return histories.get(historyKey(appName, chatId)) || [];
}

function markRecalled(appName, data) {
  // 撤回事件：内存里那条标 deleted，取前文和引用时跳过（接口路径本来就跳过 deleted；内存不标的话那条一直带正文进智能体）。
  // 话题里的内存按 thread_id 分容器，撤回事件只带 chat_id：聊天那一层找不到时扫这个应用的其余容器。
  const mid = data?.message_id || data?.message?.message_id || '';
  if (!mid) return;
  const chatId = data?.chat_id || data?.message?.chat_id || '';
  const direct = chatId ? memoryHistory(appName, chatId).find((x) => x.message_id === mid) : undefined;
  if (direct) { direct.deleted = true; return; }
  for (const [key, list] of histories.entries()) {
    if (!key.startsWith(`${appName}:`)) continue;
    const hit = list.find((x) => x.message_id === mid);
    if (hit) { hit.deleted = true; return; }
  }
}

function memoryMessage(appName, messageId) {
  for (const [key, list] of histories.entries()) {
    if (!key.startsWith(`${appName}:`)) continue;
    const hit = [...list].reverse().find((x) => x.message_id === messageId);
    if (hit) return hit;
  }
  return undefined;
}

function memoryContainerFor(appName, messageId) {
  const hit = memoryMessage(appName, messageId);
  return hit?.thread_id || hit?.chat_id || '';
}

function ensureOk(res, what) {
  if (res && res.code !== undefined && Number(res.code) !== 0) {
    throw new Error(`${what}失败：code=${res.code} ${res.msg || ''}`.trim());
  }
  return res;
}

function contentOf(cmd) {
  if (cmd.content !== undefined) return typeof cmd.content === 'string' ? cmd.content : JSON.stringify(cmd.content);
  if (cmd.text !== undefined) return JSON.stringify({ text: cmd.text });
  return JSON.stringify({ text: '' });
}

function eventChatId(eventType, data) {
  if (eventType === 'im.message.receive_v1') return data?.message?.chat_id;
  if (eventType === 'card.action.trigger') return data?.context?.open_chat_id || data?.open_chat_id;
  return data?.chat_id || data?.context?.open_chat_id;
}

function rememberIncoming(appName, eventType, data) {
  if (eventType !== 'im.message.receive_v1') return;
  const m = data?.message || {};
  remember(appName, m.thread_id || m.chat_id, {
    ...m,
    direction: 'in',
    msg_type: m.message_type,
    sender: data?.sender,
    event_id: data?.event_id,
  });
}

function actionRule(data) {
  const ctx = data?.context || {};
  const ids = [
    ctx.open_message_id,
    data?.open_message_id,
    ctx.card_id,
    data?.card_id,
    ctx.card_entity_id,
    data?.card_entity_id,
  ].filter(Boolean);
  for (const id of ids) {
    const keyed = cardRules.get(id);
    if (keyed) return keyed;
  }
  return cardRule;
}

function immediateCard(card) {
  if (!card) return undefined;
  if (card.type && card.data !== undefined) return card;
  return { type: 'raw', data: card };
}

function scheduleSecondaryWsRetry(app) {
  if (app.wsRetryTimer) return;
  const delay = Math.min(30000, 1000 * (2 ** Math.min((app.wsFailures || 1) - 1, 5)));
  app.wsRetryTimer = setTimeout(() => {
    app.wsRetryTimer = null;
    app.ws.start({ eventDispatcher: app.eventDispatcher });
  }, delay);
}

function secondaryWsError(app, err) {
  app.wsFailures = (app.wsFailures || 0) + 1;
  writeError(err, { op: 'ws', app: app.name, failures: app.wsFailures });
  scheduleSecondaryWsRetry(app);   // SDK 把非 5xx 的端点错误当终止错误；副应用不能因为一次暂时故障静默躺到下次整网关重启
}

function clearWsFailure(app) {
  app.wsFailures = 0;
  if (app.wsRetryTimer) {
    clearTimeout(app.wsRetryTimer);
    app.wsRetryTimer = null;
  }
}

function makeEventDispatcher(app) {
  const handles = {};
  for (const eventType of EVENT_TYPES) {
    handles[eventType] = async (data) => {
      if (eventType === 'im.message.recalled_v1') markRecalled(app.name, data);
      rememberIncoming(app.name, eventType, data);
      const line = {
        type: 'event',
        app: app.name,
        event_type: eventType,
        chat_id: eventChatId(eventType, data),
        event: data,
      };
      if (eventType === 'card.action.trigger') {
        const rule = actionRule(data);
        const response = {
          toast: {
            type: rule.type || 'info',
            content: rule.toast || '已收到，处理中',
          },
        };
        const card = immediateCard(rule.card);
        if (card) response.card = card;
        // 先让同步应答出去，再把事件交给 bot：延时更新按官方要求必须发生在应答之后。
        writeEventLineAfter(line, new Promise((resolve) => setTimeout(resolve, 0)));
        return response;
      }
      writeLine(line);
      return undefined;
    };
  }
  return new lark.EventDispatcher({ logger: silentLogger, loggerLevel: lark.LoggerLevel.error }).register(handles);
}

async function startGateway(config) {
  if (!config || !Array.isArray(config.apps) || !config.apps.length) throw new Error('第一行配置要有 apps 数组');
  const mainApp = config.main_app || (config.apps.some((x) => x?.name === 'main') ? 'main' : config.apps[0]?.name);
  for (const raw of config.apps) {
    if (!raw?.name || !raw?.app_id || !raw?.app_secret) throw new Error('每个应用要有 name、app_id、app_secret');
    if (apps.has(raw.name)) throw new Error(`应用名重复：${raw.name}`);
    rememberSecret(raw.app_secret, { fixed: true });
    const domain = raw.domain || config.domain;
    const cache = new SecretCache((x) => rememberSecret(x));
    const common = {
      appId: raw.app_id,
      appSecret: raw.app_secret,
      logger: silentLogger,
      loggerLevel: lark.LoggerLevel.error,
      cache,
      ...(domain ? { domain } : {}),
    };
    const app = {
      ...raw,
      domain,
      wsReadyAt: 0,   // 这个应用的主长连接最近一次就绪的时刻；重连/重启重新记，用来判断内存里 after 某个消息之后有没有断档
      client: new lark.Client({ ...common, disableTokenCache: false }),
      ws: null,
    };
    app.ws = new lark.WSClient({
      ...common,
      autoReconnect: true,
      handshakeTimeoutMs: 5000,
      onReady: () => { app.wsReadyAt = Date.now(); clearWsFailure(app); writeLine({ type: 'ws_ready', app: app.name }); },
      onReconnected: () => { app.wsReadyAt = Date.now(); clearWsFailure(app); writeLine({ type: 'ws_ready', app: app.name }); },
      onError: (err) => (app.name === mainApp ? fatalError(err, { op: 'ws', app: app.name }) : secondaryWsError(app, err)),   // 副应用坏了不拖死主应用；错误行带应用名和连续失败次数
    });
    app.eventDispatcher = makeEventDispatcher(app);
    apps.set(raw.name, app);
  }
  if (config.card_response) cardRule = { ...cardRule, ...config.card_response };
  await Promise.all([...apps.values()].map((app) => app.ws.start({ eventDispatcher: app.eventDispatcher })));
  writeLine({ type: 'ready', apps: [...apps.keys()] });
}

async function sendMessage(app, cmd) {
  const receiveId = cmd.receive_id || cmd.chat_id;
  if (!receiveId) throw new Error('send 要 receive_id 或 chat_id');
  const res = ensureOk(await app.client.im.v1.message.create({
    params: { receive_id_type: cmd.receive_id_type || 'chat_id' },
    data: {
      receive_id: receiveId,
      msg_type: cmd.msg_type || 'text',
      content: contentOf(cmd),
      ...(cmd.uuid ? { uuid: String(cmd.uuid).slice(0, 50) } : {}),
    },
  }), '发送消息');
  const m = res?.data || {};
  remember(app.name, m.chat_id || receiveId, {
    ...m,
    direction: 'out',
    message_id: m.message_id,
    chat_id: m.chat_id || receiveId,
    create_time: String(m.create_time || Date.now()),
    msg_type: cmd.msg_type || 'text',
    content: contentOf(cmd),
  });
  return res;
}

async function replyMessage(app, cmd) {
  if (!cmd.message_id) throw new Error('reply 要 message_id');
  const res = ensureOk(await app.client.im.v1.message.reply({
    path: { message_id: cmd.message_id },
    data: {
      msg_type: cmd.msg_type || 'text',
      content: contentOf(cmd),
      ...(cmd.uuid ? { uuid: String(cmd.uuid).slice(0, 50) } : {}),
      ...(cmd.reply_in_thread ? { reply_in_thread: true } : {}),
    },
  }), '回复消息');
  const m = res?.data || {};
  const container = memoryContainerFor(app.name, cmd.message_id) || cmd.chat_id || m.chat_id;
  remember(app.name, container, {
    ...m,
    direction: 'out',
    message_id: m.message_id,
    chat_id: m.chat_id || cmd.chat_id,
    create_time: String(m.create_time || Date.now()),
    msg_type: cmd.msg_type || 'text',
    content: contentOf(cmd),
    reply_to: cmd.message_id,
  });
  return res;
}

function streamCard(elementId, text, title) {
  return {
    schema: '2.0',
    config: { streaming_mode: true, update_multi: true },
    ...(title ? { header: { title: { tag: 'plain_text', content: title } } } : {}),
    body: {
      elements: [
        { tag: 'markdown', element_id: elementId, content: text || '…' },
      ],
    },
  };
}

async function streamStart(app, cmd) {
  const receiveId = cmd.receive_id || cmd.chat_id;
  if (!receiveId && !cmd.message_id) throw new Error('stream_start 要 receive_id、chat_id 或 message_id');
  const elementId = cmd.element_id || 'stream_text';
  const initial = cmd.text || cmd.content || '';
  const created = ensureOk(await app.client.cardkit.v1.card.create({
    data: { type: 'card_json', data: JSON.stringify(streamCard(elementId, initial, cmd.title)) },
  }), '创建卡片实体');
  const cardId = created?.data?.card_id;
  if (!cardId) throw new Error('创建卡片实体没回 card_id');
  const cardContent = JSON.stringify({ type: 'card', data: { card_id: cardId } });
  const sent = cmd.message_id
    ? ensureOk(await app.client.im.v1.message.reply({
      path: { message_id: cmd.message_id },
      data: {
        msg_type: 'interactive',
        content: cardContent,
        ...(cmd.reply_in_thread ? { reply_in_thread: true } : {}),
        ...(cmd.uuid ? { uuid: String(cmd.uuid).slice(0, 50) } : {}),
      },
    }), '回复流式卡片')
    : ensureOk(await app.client.im.v1.message.create({
      params: { receive_id_type: cmd.receive_id_type || 'chat_id' },
      data: {
        receive_id: receiveId,
        msg_type: 'interactive',
        content: cardContent,
        ...(cmd.uuid ? { uuid: String(cmd.uuid).slice(0, 50) } : {}),
      },
    }), '发送流式卡片');
  const messageId = sent?.data?.message_id;
  const streamId = cmd.stream_id || messageId || randomUUID();
  while (streams.size >= STREAMS_MAX) streams.delete(streams.keys().next().value);   // 上限兜底：有漏关的丢最老的，新卡照开
  streams.set(streamId, {
    app: app.name,
    card_id: cardId,
    element_id: elementId,
    message_id: messageId,
    chat_id: sent?.data?.chat_id || receiveId,
    text: initial,
    sequence: 0,
  });
  remember(app.name, memoryContainerFor(app.name, cmd.message_id || '') || sent?.data?.chat_id || receiveId, {
    ...(sent?.data || {}),
    direction: 'out',
    message_id: messageId,
    chat_id: sent?.data?.chat_id || receiveId,
    create_time: String(sent?.data?.create_time || Date.now()),
    msg_type: 'interactive',
    content: cardContent,
    stream_id: streamId,
    ...(cmd.message_id ? { reply_to: cmd.message_id } : {}),
  });
  return { stream_id: streamId, card_id: cardId, message_id: messageId, raw: sent };
}

function needStream(cmd) {
  const stream = streams.get(cmd.stream_id);
  if (!stream) throw new Error(`未知流式卡片：${cmd.stream_id || '(空)'}`);
  return stream;
}

async function streamPush(cmd) {
  const stream = needStream(cmd);
  const app = needApp({ app: stream.app });
  if (cmd.content !== undefined) stream.text = String(cmd.content);
  else if (cmd.text !== undefined) stream.text = String(cmd.text);
  else if (cmd.delta !== undefined) stream.text += String(cmd.delta);
  else throw new Error('stream_push 要 content/text 全量文本或 delta 增量');
  stream.sequence += 1;
  return ensureOk(await app.client.cardkit.v1.cardElement.content({
    path: { card_id: stream.card_id, element_id: stream.element_id },
    data: {
      uuid: `c_${stream.card_id}_${stream.sequence}`,
      content: stream.text,
      sequence: stream.sequence,
    },
  }), '流式更新文本');
}

function streamCloseSettings(cmd, sequence) {
  const config = { streaming_mode: false };
  if (cmd.summary) config.summary = { content: cmd.summary };
  return {
    settings: JSON.stringify({ config }),
    sequence,
  };
}

async function streamEnd(cmd) {
  const stream = streams.get(cmd.stream_id);
  if (!stream) {
    if (closedStreams.has(cmd.stream_id)) return { already_closed: true };   // 关过的重复关闭算成功：调用方超时重试不该再吃错
    throw new Error(`未知流式卡片：${cmd.stream_id || '(空)'}`);
  }
  const app = needApp({ app: stream.app });
  stream.sequence += 1;
  const res = ensureOk(await app.client.cardkit.v1.card.settings({
    path: { card_id: stream.card_id },
    data: {
      uuid: `s_${stream.card_id}_${stream.sequence}`,
      ...streamCloseSettings(cmd, stream.sequence),
    },
  }), '关闭流式更新');
  streams.delete(cmd.stream_id);   // 关闭即删：最终全文不留在这张表里（每条十几 KB，只增不减会把网关撑大）
  closedStreams.set(cmd.stream_id, true);
  if (closedStreams.size > 500) closedStreams.delete(closedStreams.keys().next().value);
  return res;
}

async function streamEndCard(cmd) {
  /** 服务重启后新网关不认识旧 stream_id：卡片实体还在飞书那边，按 card_id 直接关 streaming_mode。
      sequence 只需要严格大于这张卡之前的 OpenAPI 操作序号；旧序号随进程没了，用秒级时间戳兜底（小于 int32 上限，远大于正常推送次数）。 */
  if (!cmd.card_id) throw new Error('stream_end_card 要 card_id');
  const app = needApp(cmd);
  let sequence = Number(cmd.sequence || 0);
  if (!Number.isInteger(sequence) || sequence < 1 || sequence > 2147483647) sequence = Math.floor(Date.now() / 1000);
  const res = ensureOk(await app.client.cardkit.v1.card.settings({
    path: { card_id: cmd.card_id },
    data: {
      uuid: `s_${cmd.card_id}_${sequence}`,
      ...streamCloseSettings(cmd, sequence),
    },
  }), '按卡片实体关闭流式更新');
  for (const [streamId, stream] of streams.entries()) {
    if (stream.card_id !== cmd.card_id) continue;
    streams.delete(streamId);
    closedStreams.set(streamId, true);
    if (closedStreams.size > 500) closedStreams.delete(closedStreams.keys().next().value);
  }
  return res;
}

async function history(app, cmd) {
  const n = Math.min(Math.max(Number(cmd.n || 50), 1), 50);
  const local = memoryHistory(app.name, cmd.thread_id || cmd.chat_id);
  // 完整按覆盖行数算（撤回的那行也算见证过），行内的 deleted 在切片后剔除：撤回的不再进前文
  const slice = local.slice(-n).filter((x) => !x.deleted);
  // 群聊内存永远不算完整：机器人没开“读取群内所有消息”时群里只收得到 @ 它的，
  // 条数凑够也不等于用户视角的全部；判完整只认私聊，同时消掉机器人视角和主人视角的差
  const groupish = local.some((x) => x.chat_type && x.chat_type !== 'p2p');
  if (cmd.memory_only) {
    let complete = !groupish && local.length >= n;
    if (!complete && !groupish) {
      const ids = [];
      if (typeof cmd.since_id === 'string' && cmd.since_id) ids.push(cmd.since_id);
      if (Array.isArray(cmd.since_ids)) ids.push(...cmd.since_ids.filter((x) => typeof x === 'string' && x));
      else if (typeof cmd.since_ids === 'string' && cmd.since_ids) ids.push(cmd.since_ids);
      const readyAt = Number(app.wsReadyAt || 0);
      if (ids.length) {
        const wanted = new Set(ids);
        // 调用方见过的消息还在内存里，且它是在这次长连接就绪之后收到的：之后的消息没有断档（断线重连会刷新 wsReadyAt）
        complete = local.some((x) => x && wanted.has(x.message_id) && (readyAt <= 0 || Number(x.at || 0) >= readyAt));
      }
      if (!complete && cmd.since_ts !== undefined && cmd.since_ts !== null) {
        const sinceTs = Number(cmd.since_ts);
        if (Number.isFinite(sinceTs) && (readyAt <= 0 || sinceTs >= readyAt)) complete = true;
      }
    }
    return { source: 'memory', items: slice.reverse(), complete };
  }
  if (local.length >= n) return { source: 'memory', items: slice.reverse() };
  const containerType = cmd.thread_id ? 'thread' : 'chat';
  const containerId = cmd.thread_id || cmd.chat_id;
  const res = ensureOk(await app.client.im.v1.message.list({
    params: {
      container_id_type: containerType,
      container_id: containerId,
      sort_type: 'ByCreateTimeDesc',
      page_size: n,
    },
  }), '读取会话历史');
  return { source: 'api', items: res?.data?.items || [], raw: res?.data || {} };
}

async function handleCommand(cmd) {
  if (!cmd || typeof cmd !== 'object') throw new Error('命令要是一行 JSON 对象');
  const op = cmd.op;
  if (!op) throw new Error('命令缺 op');
  if (op === 'card_rule') {
    const rule = { ...cmd };
    delete rule.op;
    delete rule.id;
    const key = rule.key;
    delete rule.key;
    if (key) cardRules.set(key, rule);
    else cardRule = { ...cardRule, ...rule };
    if (cardRules.size > 1000) cardRules.delete(cardRules.keys().next().value);
    return { applied: true, keyed: Boolean(key) };
  }
  if (op === 'pss') {
    const text = await readFile('/proc/self/smaps_rollup', 'utf8');
    const pick = (key) => Number((text.match(new RegExp(`^${key}:\\s+(\\d+) kB`, 'm')) || [])[1] || 0);
    return { pss_kb: pick('Pss'), rss_kb: pick('Rss') };
  }
  const app = needApp(cmd);
  if (op === 'send') return sendMessage(app, cmd);
  if (op === 'reply') return replyMessage(app, cmd);
  if (op === 'contact_get') {
    if (!cmd.user_id) throw new Error('contact_get 要 user_id');
    const res = ensureOk(await app.client.contact.v3.user.get({
      path: { user_id: cmd.user_id },
      params: { user_id_type: cmd.user_id_type || 'open_id' },
    }), '读取用户信息');
    return { user: res?.data?.user || res?.data || {} };
  }
  if (op === 'react') {
    if (!cmd.message_id || !cmd.emoji_type) throw new Error('react 要 message_id 和 emoji_type');
    return ensureOk(await app.client.im.v1.messageReaction.create({
      path: { message_id: cmd.message_id },
      data: { reaction_type: { emoji_type: cmd.emoji_type } },
    }), '添加表情');
  }
  if (op === 'message_update') {
    if (!cmd.message_id || cmd.content === undefined) throw new Error('message_update 要 message_id 和 content');
    return ensureOk(await app.client.im.v1.message.update({
      path: { message_id: cmd.message_id },
      data: { content: typeof cmd.content === 'string' ? cmd.content : JSON.stringify(cmd.content) },
    }), '更新消息');
  }
  if (op === 'unreact') {
    if (!cmd.message_id || !cmd.reaction_id) throw new Error('unreact 要 message_id 和 reaction_id');
    return ensureOk(await app.client.im.v1.messageReaction.delete({
      path: { message_id: cmd.message_id, reaction_id: cmd.reaction_id },
    }), '删除表情');
  }
  if (op === 'messages_get') {
    if (!cmd.message_ids) throw new Error('messages_get 要 message_ids');
    const ids = Array.isArray(cmd.message_ids) ? cmd.message_ids : String(cmd.message_ids).split(',').filter(Boolean);
    const items = [];
    let source = 'memory';
    for (const messageId of ids) {
      const hit = memoryMessage(app.name, messageId);
      if (hit) {
        items.push(hit);
        continue;
      }
      if (cmd.memory_only) continue;
      source = 'api';
      const res = ensureOk(await app.client.im.v1.message.get({ path: { message_id: messageId } }), '按编号取消息');
      const got = res?.data?.items || res?.data?.messages || [];
      if (got[0]) items.push(got[0]);
    }
    if (cmd.memory_only) return { source, items, complete: items.length === ids.length };
    return { source, items };
  }
  if (op === 'stream_start') return streamStart(app, cmd);
  if (op === 'stream_push') return streamPush(cmd);
  if (op === 'stream_end') return streamEnd(cmd);
  if (op === 'stream_end_card') return streamEndCard(cmd);
  if (op === 'history') {
    if (!cmd.chat_id && !cmd.thread_id) throw new Error('history 要 chat_id 或 thread_id');
    return history(app, cmd);
  }
  if (op === 'card_update') {
    if (!cmd.token || !cmd.card) throw new Error('card_update 要 token 和 card');
    return ensureOk(await app.client.request({
      method: 'POST',
      url: '/open-apis/interactive/v1/card/update',
      data: { token: cmd.token, card: cmd.card },
    }), '延时更新卡片');
  }
  throw new Error(`未知 op：${op}`);
}

async function handleLine(line) {
  let cmd;
  try {
    cmd = JSON.parse(line);
  } catch (e) {
    writeError(e, { op: 'parse' });
    return;
  }
  try {
    const key = streamQueueKey(cmd);
    const data = key ? await enqueueStream(key, () => handleCommand(cmd)) : await handleCommand(cmd);
    if (cmd.id !== undefined) writeLine({ type: 'result', id: cmd.id, op: cmd.op, app: cmd.app, ok: true, data });
  } catch (e) {
    writeError(e, { id: cmd.id, op: cmd.op, app: cmd.app });
  }
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', (line) => {
  if (!line.trim()) return;
  if (!started) {
    started = true;
    readyPromise = (async () => {
      try {
        await startGateway(JSON.parse(line));
        return true;
      } catch (e) {
        fatalError(e, { op: 'config' });
        return false;
      }
    })();
    return;
  }
  // 只等启动配置完成；之后的命令彼此并发，只有同一条流的操作在 streamQueues 里串行
  const wait = readyPromise || Promise.resolve(false);
  wait.then((ok) => (ok ? handleLine(line) : undefined)).catch((e) => writeError(e, { op: 'unhandled' }));
});
rl.on('close', () => {
  // 服务被 kill -9 时 stdin 的读端先断；网关不退出会留下继续占长连接的孤儿。
  if (!exiting) {
    exiting = true;
    process.exit(0);
  }
});

process.on('unhandledRejection', (err) => writeError(err, { op: 'unhandled' }));
process.on('uncaughtException', (err) => writeError(err, { op: 'uncaught' }));
