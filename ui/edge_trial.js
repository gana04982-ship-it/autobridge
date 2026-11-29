/**
 * AutoBridge Labs - Online IP Trial Limiter & Offline Home Gate Helper
 * - On loopback (127.0.0.1 / localhost): verifies local home license & hides web billing links.
 * - On public domain (autobridge.sarkaargroups.com): enforces strict 3-file & 3-cert IP quota
 *   via Cloudflare Worker edge API before allowing inspection or certificate export.
 */
(function () {
  const EDGE_API = "https://autobridge-edge.gana04982-ship-it.workers.dev";
  const isLoopback = ["localhost", "127.0.0.1", "[::1]"].includes(window.location.hostname);

  window.AUTOBRIDGE_IS_OFFLINE = isLoopback;
  window.AUTOBRIDGE_EDGE_API = EDGE_API;

  function ensureBannerElement() {
    let el = document.getElementById("edgeQuotaBanner");
    if (el) return el;
    el = document.createElement("div");
    el.id = "edgeQuotaBanner";
    el.className = "wrap-md";
    el.style.paddingTop = "16px";
    const main = document.querySelector("main");
    if (main && main.parentNode) {
      main.parentNode.insertBefore(el, main);
    }
    return el;
  }

  function showLockModal(kind, message) {
    let modal = document.getElementById("trialLimitModal");
    if (!modal) {
      modal = document.createElement("div");
      modal.id = "trialLimitModal";
      modal.className = "modal-backdrop";
      modal.innerHTML = `
        <div class="card card-pad stack-md" style="width: 100%; max-width: 440px;">
          <div>
            <span class="badge badge-crimson">ONLINE IP LIMIT REACHED (3 / 3)</span>
          </div>
          <h2 id="trialLimitTitle" style="margin: 0; font-size: 20px; color: #ffffff;">Free Online Limit Reached</h2>
          <p id="trialLimitMsg" class="muted" style="margin: 0; font-size: 13px;"></p>
          <div class="stack-sm">
            <a href="pricing.html" class="btn btn-primary btn-block">
              Complete Billing &amp; Get 1-Time License Key &rarr;
            </a>
            <a href="https://github.com/gana04982-ship-it/autobridge/releases/latest/download/AutoBridgeLabs.exe"
               class="btn btn-secondary btn-block mono">
              Download AutoBridgeLabs.exe (Offline App)
            </a>
            <button type="button" id="closeTrialModalBtn" class="btn btn-ghost btn-block btn-sm mono">
              Close
            </button>
          </div>
        </div>`;
      document.body.appendChild(modal);
      document.getElementById("closeTrialModalBtn").addEventListener("click", () => {
        modal.classList.add("hidden");
      });
    }
    document.getElementById("trialLimitTitle").textContent =
      kind === "certificate" ? "3/3 Free Online Certificates Used" : "3/3 Free Online File Audits Used";
    document.getElementById("trialLimitMsg").textContent =
      message || "This device IP has used all 3 free online allowances. Complete billing to unlock unlimited air-gapped processing in AutoBridgeLabs.exe.";
    modal.classList.remove("hidden");
  }

  function renderQuotaBanner(status) {
    const el = ensureBannerElement();
    if (!el) return;
    const filesLeft = status.files_remaining ?? 3;
    const certsLeft = status.certs_remaining ?? 3;
    el.innerHTML = `
      <div class="card row-between mono" style="padding: 10px 14px; font-size: 12px;">
        <span class="muted">
          Online IP Trial: <strong class="text-white">${filesLeft}/3</strong> files left
          &bull; <strong class="text-white">${certsLeft}/3</strong> certificates left
        </span>
        <div class="row" style="gap: 14px;">
          <a href="pricing.html" class="text-sage" style="text-decoration: underline;">Get Unlimited Key &rarr;</a>
          <a href="https://github.com/gana04982-ship-it/autobridge/releases/latest/download/AutoBridgeLabs.exe" class="text-white" style="text-decoration: underline;">Download .EXE</a>
        </div>
      </div>`;
  }

  function renderOfflineStatusPill(lic) {
    const pill = document.getElementById("offlineLicenseStatus");
    if (!pill || !lic) return;
    const exp = lic.valid_until_iso ? lic.valid_until_iso.slice(0, 10) : "ACTIVE";
    pill.textContent = `Offline Home Lock: Valid until ${exp}`;
    pill.className = "badge badge-sage";
    pill.classList.remove("hidden");
  }

  async function initSessionMode() {
    if (isLoopback) {
      document.querySelectorAll('a[href*="pricing.html"], a[href*="download.html"], a[href*="activate.html"], .web-only-ui').forEach((node) => {
        node.classList.add("hidden");
      });
      document.querySelectorAll('a[href="index.html"]').forEach((a) => {
        a.setAttribute("href", "inspector.html");
      });
      try {
        const resp = await fetch("/api/license");
        const data = await resp.json();
        if (!data.valid) {
          window.location.replace("/locked.html");
          return;
        }
        renderOfflineStatusPill(data.license_payload);
      } catch (_) {}
      return;
    }

    try {
      const resp = await fetch(`${EDGE_API}/api/trial/status`);
      if (resp.ok) {
        renderQuotaBanner(await resp.json());
      }
    } catch (_) {}
  }

  window.consumeOnlineQuota = async function (kind) {
    if (isLoopback) return true;
    try {
      const resp = await fetch(`${EDGE_API}/api/trial/consume`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind }),
      });
      const data = await resp.json();
      renderQuotaBanner(data);
      if (resp.ok && data.allowed) {
        return true;
      }
      showLockModal(kind, data.message);
      return false;
    } catch (_) {
      const storeKey = kind === "certificate" ? "ab_local_certs" : "ab_local_files";
      const used = Number(localStorage.getItem(storeKey) || "0");
      if (used >= 3) {
        showLockModal(kind);
        return false;
      }
      localStorage.setItem(storeKey, String(used + 1));
      const filesUsed = Number(localStorage.getItem("ab_local_files") || "0");
      const certsUsed = Number(localStorage.getItem("ab_local_certs") || "0");
      renderQuotaBanner({
        files_remaining: Math.max(0, 3 - filesUsed),
        certs_remaining: Math.max(0, 3 - certsUsed),
      });
      return true;
    }
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initSessionMode);
  } else {
    initSessionMode();
  }
})();
