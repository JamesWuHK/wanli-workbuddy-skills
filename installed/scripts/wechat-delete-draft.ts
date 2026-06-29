#!/usr/bin/env bun

import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import crypto from "node:crypto";
import { loadWechatExtendConfig, resolveAccount, loadCredentials } from "./wechat-extend-config.ts";

interface DraftItem {
  media_id: string;
  content: {
    news_item: Array<{
      title: string;
      author: string;
      digest: string;
      content_url: string;
    }>;
  };
  update_time: number;
}

interface DraftListResponse {
  total_count: number;
  item: DraftItem[];
  errcode?: number;
  errmsg?: string;
}

interface DeleteResponse {
  errcode?: number;
  errmsg?: string;
}

function loadMpProxyEnv(): Record<string, string> {
  const paths = [
    path.join(os.homedir(), ".mp-wechat-proxy", ".env"),
    path.join(process.cwd(), ".mp-wechat-proxy", ".env"),
  ];
  for (const envPath of paths) {
    if (fs.existsSync(envPath)) {
      const env: Record<string, string> = {};
      for (const line of fs.readFileSync(envPath, "utf-8").split("\n")) {
        const trimmed = line.trim();
        if (!trimmed || trimmed.startsWith("#")) continue;
        const eqIdx = trimmed.indexOf("=");
        if (eqIdx === -1) continue;
        const key = trimmed.slice(0, eqIdx).trim();
        const val = trimmed.slice(eqIdx + 1).trim();
        if (key && val) env[key] = val;
      }
      return env;
    }
  }
  return {};
}

function resolveApiBase(): { baseUrl: string; signingSecret?: string; agentHeaders?: Record<string, string> } {
  const mpEnv = loadMpProxyEnv();
  const baoyuEnvPath = path.join(os.homedir(), ".baoyu-skills", ".env");
  let baoyuEnv: Record<string, string> = {};
  if (fs.existsSync(baoyuEnvPath)) {
    for (const line of fs.readFileSync(baoyuEnvPath, "utf-8").split("\n")) {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith("#")) continue;
      const eqIdx = trimmed.indexOf("=");
      if (eqIdx === -1) continue;
      const key = trimmed.slice(0, eqIdx).trim();
      const val = trimmed.slice(eqIdx + 1).trim();
      if (key && val) baoyuEnv[key] = val;
    }
  }

  const getEnv = (key: string): string =>
    process.env[key] || baoyuEnv[key] || mpEnv[key] || "";

  const raw = getEnv("WECHAT_API_BASE_URL");
  if (!raw) return { baseUrl: "https://api.weixin.qq.com" };
  const base = raw.replace(/\/+$/, "").replace(/\/wechat-api$/, "");
  const agentId = getEnv("MP_AGENT_ID");
  const agentKey = getEnv("MP_AGENT_KEY");
  const secret = getEnv("MP_AGENT_SIGNING_SECRET");
  if (agentId && agentKey && secret) {
    return {
      baseUrl: `${base}/agent`,
      agentHeaders: { "X-Agent-Id": agentId, "X-Agent-Key": agentKey },
      signingSecret: secret,
    };
  }
  return { baseUrl: base };
}

const { baseUrl: API_BASE, agentHeaders, signingSecret } = resolveApiBase();

function sha256Hex(buf: Buffer): string {
  return crypto.createHash("sha256").update(buf).digest("hex");
}

function mpSign(method: string, urlStr: string, body: Buffer): Record<string, string> {
  if (!signingSecret) return {};
  const timestamp = Math.floor(Date.now() / 1000).toString();
  const nonce = crypto.randomBytes(12).toString("hex");
  const u = new URL(urlStr, "http://localhost");
  const canonical = [timestamp, nonce, method.toUpperCase(), u.pathname, u.search || "", sha256Hex(body)].join("\n");
  const signature = crypto.createHmac("sha256", signingSecret).update(canonical).digest("hex");
  return { "X-Sign-Timestamp": timestamp, "X-Sign-Nonce": nonce, "X-Signature": signature };
}

function apiFetch(url: string, init?: RequestInit): Promise<Response> {
  const headers: Record<string, string> = { ...(init?.headers as Record<string, string> || {}) };
  if (agentHeaders) {
    headers["X-Agent-Id"] = agentHeaders["X-Agent-Id"];
    headers["X-Agent-Key"] = agentHeaders["X-Agent-Key"];
  }
  if (signingSecret) {
    const method = (init?.method || "GET").toUpperCase();
    const body = init?.body
      ? (init.body instanceof Buffer ? init.body : Buffer.from(init.body as string))
      : Buffer.alloc(0);
    const sig = mpSign(method, url, body);
    Object.assign(headers, sig);
  }
  return fetch(url, { ...init, headers });
}

async function fetchAccessToken(appId: string, appSecret: string): Promise<string> {
  if (process.env.WECHAT_ACCESS_TOKEN) return process.env.WECHAT_ACCESS_TOKEN!;
  const url = `${API_BASE}/cgi-bin/token?grant_type=client_credential&appid=${appId}&secret=${appSecret}`;
  const res = await apiFetch(url);
  if (!res.ok) throw new Error(`Failed to fetch access token: ${res.status}`);
  const data = await res.json() as { access_token?: string; errcode?: number; errmsg?: string };
  if (data.errcode) throw new Error(`Access token error ${data.errcode}: ${data.errmsg}`);
  if (!data.access_token) throw new Error("No access_token in response");
  return data.access_token;
}

async function listDrafts(accessToken: string, offset: number = 0, count: number = 20): Promise<DraftListResponse> {
  const url = `${API_BASE}/cgi-bin/draft/batchget?access_token=${accessToken}`;
  const res = await apiFetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ offset, count }),
  });
  return await res.json() as DraftListResponse;
}

async function deleteDraft(accessToken: string, mediaId: string): Promise<DeleteResponse> {
  const url = `${API_BASE}/cgi-bin/draft/delete?access_token=${accessToken}`;
  const res = await apiFetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ media_id: mediaId }),
  });
  return await res.json() as DeleteResponse;
}

async function main() {
  const args = process.argv.slice(2);
  const command = args[0] || "list";

  const extConfig = loadWechatExtendConfig();
  const resolved = resolveAccount(extConfig, undefined);
  const creds = loadCredentials(resolved);

  console.error(`[wechat-delete-draft] Credentials source: ${creds.source}`);
  console.error(`[wechat-delete-draft] Fetching access token...`);

  const accessToken = await fetchAccessToken(creds.appId, creds.appSecret);
  console.error(`[wechat-delete-draft] Access token obtained`);

  if (command === "list") {
    const offset = parseInt(args[1] || "0");
    const count = parseInt(args[2] || "20");
    console.error(`[wechat-delete-draft] Listing drafts: offset=${offset}, count=${count}`);
    const data = await listDrafts(accessToken, offset, count);
    if (data.errcode) {
      console.error(`Error: ${data.errcode}: ${data.errmsg}`);
      process.exit(1);
    }
    // Output summary only (no full HTML content)
    const summary = {
      total_count: data.total_count,
      items: (data.item || []).map(item => ({
        media_id: item.media_id,
        title: item.content.news_item[0]?.title || "(no title)",
        author: item.content.news_item[0]?.author || "",
        digest: (item.content.news_item[0]?.digest || "").slice(0, 50),
        update_time: item.update_time,
      })),
    };
    console.log(JSON.stringify(summary, null, 2));
    console.error(`[wechat-delete-draft] Total: ${data.total_count}, returned: ${data.item?.length || 0}`);
  } else if (command === "delete") {
    const mediaId = args[1];
    if (!mediaId) {
      console.error("Usage: bun wechat-delete-draft.ts delete <media_id>");
      process.exit(1);
    }
    console.error(`[wechat-delete-draft] Deleting draft: ${mediaId}`);
    const data = await deleteDraft(accessToken, mediaId);
    if (data.errcode && data.errcode !== 0) {
      console.error(`Error: ${data.errcode}: ${data.errmsg}`);
      process.exit(1);
    }
    console.log(JSON.stringify({ success: true, media_id: mediaId }));
    console.error(`[wechat-delete-draft] Deleted: ${mediaId}`);
  } else if (command === "delete-by-title") {
    const keyword = args[1];
    if (!keyword) {
      console.error("Usage: bun wechat-delete-draft.ts delete-by-title <keyword> [--keep-latest]");
      process.exit(1);
    }
    const keepLatest = args.includes("--keep-latest") || args.includes("-k");
    console.error(`[wechat-delete-draft] Finding drafts with title containing: "${keyword}"`);
    const allItems: DraftItem[] = [];
    let offset = 0;
    const count = 20;
    while (true) {
      const data = await listDrafts(accessToken, offset, count);
      if (data.errcode || !data.item) break;
      allItems.push(...data.item);
      if (allItems.length >= data.total_count) break;
      offset += data.item.length;
      if (data.item.length < count) break;
    }
    const matched = allItems.filter(item =>
      item.content.news_item[0]?.title?.includes(keyword)
    );
    if (matched.length === 0) {
      console.error(`[wechat-delete-draft] No drafts found with title containing "${keyword}"`);
      process.exit(0);
    }
    // Sort by update_time descending (newest first)
    matched.sort((a, b) => b.update_time - a.update_time);
    const toDelete = keepLatest ? matched.slice(1) : matched;
    if (toDelete.length === 0) {
      console.error(`[wechat-delete-draft] All drafts kept (--keep-latest). Latest: "${matched[0]?.content.news_item[0]?.title}" (${matched[0]?.media_id})`);
      process.exit(0);
    }
    console.error(`[wechat-delete-draft] Found ${matched.length} drafts, deleting ${toDelete.length}:`);
    for (const item of toDelete) {
      const title = item.content.news_item[0]?.title || "(no title)";
      console.error(`  Deleting: ${title} (${item.media_id})`);
      const data = await deleteDraft(accessToken, item.media_id);
      if (data.errcode && data.errcode !== 0) {
        console.error(`  Error: ${data.errcode}: ${data.errmsg}`);
      } else {
        console.error(`  Deleted successfully`);
      }
      await new Promise(r => setTimeout(r, 100));
    }
    console.log(JSON.stringify({ success: true, deleted: toDelete.length, kept: keepLatest ? 1 : 0 }));
    console.error(`[wechat-delete-draft] Done. Deleted ${toDelete.length} drafts.`);
  } else if (command === "delete-all") {
    console.error(`[wechat-delete-draft] Listing all drafts for deletion...`);
    const allItems: DraftItem[] = [];
    let offset = 0;
    const count = 20;
    while (true) {
      const data = await listDrafts(accessToken, offset, count);
      if (data.errcode) {
        console.error(`Error listing drafts: ${data.errcode}: ${data.errmsg}`);
        break;
      }
      if (!data.item || data.item.length === 0) break;
      allItems.push(...data.item);
      if (allItems.length >= data.total_count) break;
      offset += data.item.length;
    }
    console.error(`[wechat-delete-draft] Found ${allItems.length} drafts. Deleting...`);
    for (const item of allItems) {
      const title = item.content.news_item[0]?.title || "(no title)";
      console.error(`  Deleting: ${title} (${item.media_id})`);
      const data = await deleteDraft(accessToken, item.media_id);
      if (data.errcode && data.errcode !== 0) {
        console.error(`  Error: ${data.errcode}: ${data.errmsg}`);
      } else {
        console.error(`  Deleted successfully`);
      }
      // Rate limit: wait 100ms between deletes
      await new Promise(r => setTimeout(r, 100));
    }
    console.log(JSON.stringify({ success: true, deleted: allItems.length }));
    console.error(`[wechat-delete-draft] Done. Deleted ${allItems.length} drafts.`);
  } else {
    console.error("Usage:");
    console.error("  bun wechat-delete-draft.ts list [offset] [count]");
    console.error("  bun wechat-delete-draft.ts delete <media_id>");
    console.error("  bun wechat-delete-draft.ts delete-all");
    process.exit(1);
  }
}

await main().catch((err) => {
  console.error(`Error: ${err instanceof Error ? err.message : String(err)}`);
  process.exit(1);
});
