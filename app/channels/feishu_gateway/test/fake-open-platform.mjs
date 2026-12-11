// 假开放平台：只在本机回环地址模拟 HTTP API 和长连接帧，不连真飞书。

import http from 'node:http';
import { EventEmitter } from 'node:events';
import { WebSocketServer } from 'ws';
import protobuf from 'protobufjs';

const root = protobuf.Root.fromJSON({
  nested: {
    pbbp2: {
      nested: {
        Header: { fields: { key: { type: 'string', id: 1 }, value: { type: 'string', id: 2 } } },
        Frame: {
          fields: {
            SeqID: { type: 'uint64', id: 1 },
            LogID: { type: 'uint64', id: 2 },
            service: { type: 'int32', id: 3 },
            method: { type: 'int32', id: 4 },
            headers: { rule: 'repeated', type: 'Header', id: 5 },
            payloadEncoding: { type: 'string', id: 6 },
            payloadType: { type: 'string', id: 7 },
            payload: { type: 'bytes', id: 8 },
            LogIDNew: { type: 'string', id: 9 },
          },
        },
      },
    },
  },
});
const Frame = root.lookupType('pbbp2.Frame');

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    req.on('data', (x) => chunks.push(x));
    req.on('end', () => {
      if (!chunks.length) return resolve({});
      try { resolve(JSON.parse(Buffer.concat(chunks).toString('utf8'))); }
      catch (e) { reject(e); }
    });
    req.on('error', reject);
  });
}

function writeJson(res, obj, status = 200) {
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify(obj));
}

export class FakeOpenPlatform extends EventEmitter {
  constructor() {
    super();
    this.server = http.createServer((req, res) => this.handleHttp(req, res));
    this.wss = new WebSocketServer({ server: this.server, path: '/ws' });
    this.wss.on('connection', (ws, req) => this.handleWs(ws, req));
    this.port = 0;
    this.apiLog = [];
    this.endpointHits = new Map();
    this.endpointErrors = new Map();
    this.tokenHits = new Map();
    this.wsByApp = new Map();
    this.pendingResponses = new Map();
    this.messages = new Map();
    this.nextEvent = 1;
    this.nextMessage = 1;
    this.nextCard = 1;
    this.apiHistory = new Map();
    this.users = [];
  }

  setUser(appId, user) {
    this.users.push({ appId, user: { ...user } });
  }

  async start() {
    await new Promise((resolve) => this.server.listen(0, '127.0.0.1', resolve));
    this.port = this.server.address().port;
    this.domain = `http://127.0.0.1:${this.port}`;
  }

  async close() {
    for (const ws of this.wsByApp.values()) {
      try { ws.terminate(); } catch {}
    }
    await new Promise((resolve) => this.wss.close(resolve));
    await new Promise((resolve) => this.server.close(resolve));
  }

  tokenCount(appId) {
    return this.tokenHits.get(appId) || 0;
  }

  connected(appId) {
    return this.wsByApp.has(appId);
  }

  waitConnected(appId, timeout = 5000) {
    if (this.connected(appId)) return Promise.resolve();
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`等 ${appId} 长连接超时`)), timeout);
      const onConnect = (got) => {
        if (got === appId) {
          clearTimeout(timer);
          this.off('ws-connect', onConnect);
          resolve();
        }
      };
      this.on('ws-connect', onConnect);
    });
  }

  handleWs(ws, req) {
    const url = new URL(req.url, this.domain);
    const appId = url.searchParams.get('device_id');
    this.wsByApp.set(appId, ws);
    this.emit('ws-connect', appId);
    ws.on('message', (buf) => {
      let frame;
      try { frame = Frame.decode(buf); } catch { return; }
      if (Number(frame.method) !== 1 || !frame.payload?.length) return;
      let payload;
      try { payload = JSON.parse(Buffer.from(frame.payload).toString('utf8')); } catch { return; }
      const headers = Object.fromEntries((frame.headers || []).map((h) => [h.key, h.value]));
      const messageId = headers.message_id;
      const waiters = this.pendingResponses.get(messageId) || [];
      this.pendingResponses.delete(messageId);
      for (const resolve of waiters) resolve({ headers, payload, raw: frame });
    });
  }

  sendEvent(appId, event) {
    const ws = this.wsByApp.get(appId);
    if (!ws) throw new Error(`${appId} 还没连上假长连接`);
    const messageId = `evt-frame-${this.nextEvent++}`;
    const frame = {
      SeqID: 0,
      LogID: 0,
      service: 1,
      method: 1,
      headers: [
        { key: 'type', value: 'event' },
        { key: 'message_id', value: messageId },
        { key: 'sum', value: '1' },
        { key: 'seq', value: '0' },
        { key: 'trace_id', value: `trace-${messageId}` },
      ],
      payload: Buffer.from(JSON.stringify(event)),
    };
    const response = new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`等 ${messageId} 应答超时`)), 3000);
      const waiters = this.pendingResponses.get(messageId) || [];
      waiters.push((x) => {
        clearTimeout(timer);
        resolve(x);
      });
      this.pendingResponses.set(messageId, waiters);
    });
    ws.send(Frame.encode(frame).finish());
    return { messageId, response };
  }

  recordApi(req, body) {
    const url = new URL(req.url, this.domain);
    this.apiLog.push({ method: req.method, path: url.pathname, query: Object.fromEntries(url.searchParams), body });
  }

  async handleHttp(req, res) {
    try {
      const url = new URL(req.url, this.domain);
      const body = req.method === 'GET' ? {} : await readBody(req);
      if (req.method === 'POST' && url.pathname === '/callback/ws/endpoint') {
        const appId = body.AppID;
        this.endpointHits.set(appId, (this.endpointHits.get(appId) || 0) + 1);
        const endpointError = this.endpointErrors.get(appId);
        if (endpointError) return writeJson(res, { code: endpointError.code, msg: endpointError.msg, data: {} });
        return writeJson(res, {
          code: 0,
          msg: 'ok',
          data: {
            URL: `ws://127.0.0.1:${this.port}/ws?device_id=${encodeURIComponent(appId)}&service_id=1`,
            ClientConfig: { PingInterval: 300, ReconnectCount: 3, ReconnectInterval: 1, ReconnectNonce: 0 },
          },
        });
      }
      if (req.method === 'POST' && url.pathname === '/open-apis/auth/v3/tenant_access_token/internal') {
        this.tokenHits.set(body.app_id, (this.tokenHits.get(body.app_id) || 0) + 1);
        return writeJson(res, { code: 0, msg: 'ok', tenant_access_token: `t-${body.app_id}`, expire: 7200 });
      }

      this.recordApi(req, body);

      const contactUser = url.pathname.match(/^\/open-apis\/contact\/v3\/users\/([^/]+)$/);
      if (req.method === 'GET' && contactUser) {
        const token = String(req.headers.authorization || '').replace(/^Bearer\s+/i, '');
        const appId = token.startsWith('t-') ? token.slice(2) : '';
        const idType = url.searchParams.get('user_id_type') || 'open_id';
        const want = decodeURIComponent(contactUser[1]);
        const hit = this.users.find((x) => x.appId === appId && String(x.user[idType] || '') === want);
        if (!hit) return writeJson(res, { code: 40401, msg: 'user not found', data: {} }, 404);
        return writeJson(res, { code: 0, msg: 'ok', data: { user: hit.user } });
      }

      if (req.method === 'POST' && url.pathname === '/open-apis/im/v1/messages') {
        const id = `om_fake_${this.nextMessage++}`;
        const item = {
          message_id: id,
          chat_id: body.receive_id,
          msg_type: body.msg_type,
          body: { content: body.content },
          create_time: String(Date.now()),
        };
        this.messages.set(id, item);
        return writeJson(res, { code: 0, msg: 'ok', data: item });
      }
      const reply = url.pathname.match(/^\/open-apis\/im\/v1\/messages\/([^/]+)\/reply$/);
      if (req.method === 'POST' && reply) {
        const id = `om_fake_${this.nextMessage++}`;
        const parent = this.messages.get(reply[1]) || {};
        const item = {
          message_id: id,
          chat_id: parent.chat_id || 'oc_reply',
          msg_type: body.msg_type,
          body: { content: body.content },
          create_time: String(Date.now()),
        };
        this.messages.set(id, item);
        return writeJson(res, { code: 0, msg: 'ok', data: item });
      }
      const reaction = url.pathname.match(/^\/open-apis\/im\/v1\/messages\/([^/]+)\/reactions$/);
      if (req.method === 'POST' && reaction) {
        return writeJson(res, { code: 0, msg: 'ok', data: { reaction_id: 'reaction_fake_1', reaction_type: body.reaction_type } });
      }
      if (req.method === 'GET' && url.pathname === '/open-apis/im/v1/messages') {
        const chat = url.searchParams.get('container_id');
        const items = this.apiHistory.get(chat) || [
          { message_id: 'om_api_1', chat_id: chat, msg_type: 'text', body: { content: JSON.stringify({ text: '接口历史' }) } },
        ];
        return writeJson(res, { code: 0, msg: 'ok', data: { has_more: false, items } });
      }
      if (req.method === 'POST' && url.pathname === '/open-apis/cardkit/v1/cards') {
        return writeJson(res, { code: 0, msg: 'ok', data: { card_id: `card_fake_${this.nextCard++}` } });
      }
      const content = url.pathname.match(/^\/open-apis\/cardkit\/v1\/cards\/([^/]+)\/elements\/([^/]+)\/content$/);
      if (req.method === 'PUT' && content) return writeJson(res, { code: 0, msg: 'ok', data: {} });
      const settings = url.pathname.match(/^\/open-apis\/cardkit\/v1\/cards\/([^/]+)\/settings$/);
      if (req.method === 'PATCH' && settings) return writeJson(res, { code: 0, msg: 'ok', data: {} });
      if (req.method === 'POST' && url.pathname === '/open-apis/interactive/v1/card/update') {
        return writeJson(res, { code: 0, msg: 'ok', data: {} });
      }
      writeJson(res, { code: 404, msg: `fake 未实现 ${req.method} ${url.pathname}` }, 404);
    } catch (e) {
      writeJson(res, { code: 500, msg: e.message }, 500);
    }
  }
}
