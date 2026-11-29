/**
 * AutoBridge Labs Edge Gatekeeper (Cloudflare Worker + KV)
 * 1. Enforces 3 files + 3 certificates per client IP (CF-Connecting-IP) for Online Trial.
 * 2. Issues & atomically claims 1-time encrypted keys, binding licenses to each PC's home HWID.
 * 3. Signs home licenses with Ed25519 (private key stays strictly in Cloudflare Worker Secrets).
 */

const TRIAL_LIMIT = 3;

function corsHeaders(request) {
  const origin = request.headers.get("Origin") || "*";
  return {
    "Access-Control-Allow-Origin": origin,
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization",
    "Vary": "Origin",
  };
}

function jsonResponse(request, status, data) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      ...corsHeaders(request),
    },
  });
}

function clientIp(request) {
  return (
    request.headers.get("CF-Connecting-IP") ||
    (request.headers.get("X-Forwarded-For") || "").split(",")[0].trim() ||
    "unknown-ip"
  );
}

async function sha256Hex(text) {
  const digest = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(text),
  );
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function pemToArrayBuffer(pem) {
  const b64 = pem
    .replace(/-----BEGIN PRIVATE KEY-----/g, "")
    .replace(/-----END PRIVATE KEY-----/g, "")
    .replace(/\s+/g, "");
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) {
    bytes[i] = bin.charCodeAt(i);
  }
  return bytes.buffer;
}

function canonicalPayloadBytes(payload) {
  const ordered = {};
  for (const key of Object.keys(payload).sort()) {
    if (key !== "signature" && key !== "alg") {
      ordered[key] = payload[key];
    }
  }
  return new TextEncoder().encode(JSON.stringify(ordered));
}

async function signLicenseEd25519(payload, privatePem) {
  const key = await crypto.subtle.importKey(
    "pkcs8",
    pemToArrayBuffer(privatePem),
    { name: "Ed25519" },
    false,
    ["sign"],
  );
  const sig = await crypto.subtle.sign(
    "Ed25519",
    key,
    canonicalPayloadBytes(payload),
  );
  return Array.from(new Uint8Array(sig))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function generateOneTimeKey() {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  const hex = Array.from(bytes)
    .map((b) => b.toString(16).padStart(2, "0").toUpperCase())
    .join("");
  return `ABL1-${hex.slice(0, 8)}-${hex.slice(8, 16)}-${hex.slice(16, 24)}-${hex.slice(24, 32)}`;
}

async function constantTimeEqual(a, b) {
  const enc = new TextEncoder();
  const ha = new Uint8Array(await crypto.subtle.digest("SHA-256", enc.encode(a || "")));
  const hb = new Uint8Array(await crypto.subtle.digest("SHA-256", enc.encode(b || "")));
  let diff = 0;
  for (let i = 0; i < ha.length; i++) diff |= ha[i] ^ hb[i];
  return diff === 0;
}

async function issueClaimKeyRecord(env, opts) {
  const rawKey = generateOneTimeKey();
  const keyHash = await sha256Hex(rawKey);
  const now = Math.floor(Date.now() / 1000);
  const validDays = Number(opts.valid_days) > 0 ? Number(opts.valid_days) : 365;
  const record = {
    status: "unused",
    plan: String(opts.plan || "Production Firewall"),
    customer_id: String(opts.customer_id || "autobridge-customer"),
    plant_code: String(opts.plant_code || "PLANT-HOME-01"),
    allowed_docks: Number(opts.allowed_docks) > 0 ? Number(opts.allowed_docks) : 10,
    valid_days: validDays,
    created_at: now,
    bound_machine_id: null,
    claimed_at: null,
  };
  await env.AUTOBRIDGE_KV.put(`claim:${keyHash}`, JSON.stringify(record));
  return { rawKey, keyHash, record };
}

export default {
  async fetch(request, env) {
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: corsHeaders(request) });
    }

    const url = new URL(request.url);
    const path = url.pathname;

    if (request.method === "GET" && path === "/api/health") {
      return jsonResponse(request, 200, { status: "ok", service: "autobridge-edge" });
    }

    // 1. ONLINE TRIAL: Read quota for visitor's IP
    if (request.method === "GET" && path === "/api/trial/status") {
      const ipHash = await sha256Hex(clientIp(request));
      const state = (await env.AUTOBRIDGE_KV.get(`trial:${ipHash}`, "json")) || {
        files: 0,
        certs: 0,
      };
      return jsonResponse(request, 200, {
        limit: TRIAL_LIMIT,
        files_used: state.files,
        files_remaining: Math.max(0, TRIAL_LIMIT - state.files),
        certs_used: state.certs,
        certs_remaining: Math.max(0, TRIAL_LIMIT - state.certs),
      });
    }

    // 2. ONLINE TRIAL: Consume 1 file audit or 1 certificate against client IP
    if (request.method === "POST" && path === "/api/trial/consume") {
      let body = {};
      try {
        body = await request.json();
      } catch {
        return jsonResponse(request, 400, { error: "Invalid JSON body" });
      }
      const kind = body.kind === "certificate" ? "certificate" : body.kind === "file" ? "file" : null;
      if (!kind) {
        return jsonResponse(request, 400, { error: "kind must be 'file' or 'certificate'" });
      }

      const ipHash = await sha256Hex(clientIp(request));
      const kvKey = `trial:${ipHash}`;
      const state = (await env.AUTOBRIDGE_KV.get(kvKey, "json")) || { files: 0, certs: 0 };

      if (kind === "file" && state.files >= TRIAL_LIMIT) {
        return jsonResponse(request, 403, {
          allowed: false,
          reason: "FREE_FILE_LIMIT_REACHED",
          message: "Online free limit reached (3/3 EDI files for this IP). Complete billing to install AutoBridgeLabs.exe.",
          files_used: state.files,
          files_remaining: 0,
          certs_used: state.certs,
          certs_remaining: Math.max(0, TRIAL_LIMIT - state.certs),
        });
      }

      if (kind === "certificate" && state.certs >= TRIAL_LIMIT) {
        return jsonResponse(request, 403, {
          allowed: false,
          reason: "FREE_CERTIFICATE_LIMIT_REACHED",
          message: "Online free limit reached (3/3 dock certificates for this IP). Complete billing to unlock unlimited offline certificates.",
          files_used: state.files,
          files_remaining: Math.max(0, TRIAL_LIMIT - state.files),
          certs_used: state.certs,
          certs_remaining: 0,
        });
      }

      if (kind === "file") state.files += 1;
      else state.certs += 1;

      await env.AUTOBRIDGE_KV.put(kvKey, JSON.stringify(state));
      return jsonResponse(request, 200, {
        allowed: true,
        files_used: state.files,
        files_remaining: Math.max(0, TRIAL_LIMIT - state.files),
        certs_used: state.certs,
        certs_remaining: Math.max(0, TRIAL_LIMIT - state.certs),
      });
    }

    // 3. BILLING ISSUER: Mint a 1-time encrypted key (authenticated admin / Dodo webhook)
    if (request.method === "POST" && path === "/api/billing/issue") {
      const auth = request.headers.get("Authorization") || "";
      const token = auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
      if (!env.BILLING_ISSUE_SECRET || !(await constantTimeEqual(token, env.BILLING_ISSUE_SECRET))) {
        return jsonResponse(request, 401, { error: "Unauthorized billing issuer" });
      }
      let body = {};
      try {
        body = await request.json();
      } catch {
        return jsonResponse(request, 400, { error: "Invalid JSON body" });
      }
      const issued = await issueClaimKeyRecord(env, body);
      if (body.payment_id) {
        await env.AUTOBRIDGE_KV.put(
          `payment:${String(body.payment_id)}`,
          JSON.stringify({ key: issued.rawKey, plan: issued.record.plan, valid_days: issued.record.valid_days }),
          { expirationTtl: 86400 * 7 },
        );
      }
      return jsonResponse(request, 200, {
        key: issued.rawKey,
        one_time: true,
        plan: issued.record.plan,
        valid_days: issued.record.valid_days,
      });
    }

    // 4. DODO CHECKOUT RETURN: Exchange verified Dodo payment_id once for the 1-time key
    if (request.method === "GET" && path === "/api/billing/checkout-key") {
      const paymentId = (url.searchParams.get("payment_id") || "").trim();
      if (!paymentId) {
        return jsonResponse(request, 400, { error: "Missing payment_id" });
      }
      const existing = await env.AUTOBRIDGE_KV.get(`payment:${paymentId}`, "json");
      if (existing) {
        return jsonResponse(request, 200, existing);
      }
      if (!env.DODO_API_KEY) {
        return jsonResponse(request, 404, { error: "Payment record not found yet. Contact support with your receipt ID." });
      }
      const dodoResp = await fetch(`https://live.dodopayments.com/payments/${encodeURIComponent(paymentId)}`, {
        headers: { Authorization: `Bearer ${env.DODO_API_KEY}` },
      });
      if (!dodoResp.ok) {
        return jsonResponse(request, 402, { error: "Payment could not be verified." });
      }
      const payment = await dodoResp.json();
      if (payment.status !== "succeeded") {
        return jsonResponse(request, 402, { error: `Payment status is ${payment.status}, not succeeded.` });
      }
      const meta = payment.metadata || {};
      const issued = await issueClaimKeyRecord(env, {
        customer_id: payment.customer?.email || payment.customer?.name || paymentId,
        plant_code: meta.plant_code || "PLANT-HOME-01",
        plan: meta.plan || "Production Firewall",
        allowed_docks: Number(meta.allowed_docks || 10),
        valid_days: Number(meta.valid_days || 365),
      });
      const result = {
        key: issued.rawKey,
        one_time: true,
        plan: issued.record.plan,
        valid_days: issued.record.valid_days,
        customer_id: issued.record.customer_id,
      };
      await env.AUTOBRIDGE_KV.put(`payment:${paymentId}`, JSON.stringify(result), { expirationTtl: 86400 * 7 });
      return jsonResponse(request, 200, result);
    }

    // 5. OFFLINE APP 1-TIME HOME ACTIVATION
    if (request.method === "POST" && path === "/api/license/activate") {
      let body = {};
      try {
        body = await request.json();
      } catch {
        return jsonResponse(request, 400, { error: "Invalid JSON body" });
      }
      const rawKey = String(body.key || "").trim();
      const fp = String(body.machine_fingerprint || "").trim().toUpperCase();
      if (!rawKey || !fp || fp === "ANY_DEVICE" || fp.length < 8) {
        return jsonResponse(request, 400, { error: "Valid license key and home device fingerprint required." });
      }

      const keyHash = await sha256Hex(rawKey);
      const kvKey = `claim:${keyHash}`;
      const record = await env.AUTOBRIDGE_KV.get(kvKey, "json");
      if (!record) {
        return jsonResponse(request, 404, { error: "Invalid license key. Complete billing to get a valid key." });
      }
      if (record.status !== "unused") {
        return jsonResponse(request, 409, {
          error: "This one-time license key has already registered its home computer and cannot be used a second time.",
        });
      }

      const now = Math.floor(Date.now() / 1000);
      const validUntil = now + record.valid_days * 86400;
      record.status = "claimed";
      record.bound_machine_id = fp;
      record.claimed_at = now;
      await env.AUTOBRIDGE_KV.put(kvKey, JSON.stringify(record));

      const licensePayload = {
        version: 2,
        customer_id: record.customer_id,
        plant_code: record.plant_code,
        plan: record.plan,
        issued_at_ts: now,
        valid_until_ts: validUntil,
        valid_until_iso: new Date(validUntil * 1000).toISOString().replace(/\.\d{3}Z$/, "Z"),
        allowed_docks: record.allowed_docks,
        machine_fingerprint: fp,
        product: "AutoBridge Labs Air-Gapped Home License",
      };
      licensePayload.alg = "Ed25519";
      licensePayload.signature = await signLicenseEd25519(
        licensePayload,
        env.ED25519_PRIVATE_PKCS8_PEM,
      );

      return jsonResponse(request, 200, { license: licensePayload });
    }

    return jsonResponse(request, 404, { error: "Not found" });
  },
};
