/**
 * AutoBridge Labs - Online Trial IP Limiter & Offline Home Gate Helper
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
    el.className = "max-w-4xl mx-auto px-5 pt-4";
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
      modal.className = "fixed inset-0 z-50 bg-black/85 backdrop-blur-sm flex items-center justify-center p-4";
      modal.innerHTML = `
        <div class="w-full max-w-md bg-[#0A0A0A] border border-[#262626] rounded-2xl p-6 sm:p-7 space-y-5 shadow-2xl text-[#EDEDED]">
          <div class="inline-flex items-center gap-2 px-2.5 py-1 rounded bg-[#E5484D]/15 border border-[#E5484D]/30 text-[#E5484D] font-mono text-xs">
            <span>ONLINE IP LIMIT REACHED (3 / 3)</span>
          </div>
          <h2 class="text-xl font-bold text-white tracking-tight" id="trialLimitTitle">Free Online Limit Reached</h2>
          <p class="text-xs sm:text-sm text-[#888888] leading-relaxed" id="trialLimitMsg"></p>
          <div class="flex flex-col gap-2.5 pt-1">
            <a href="pricing.html" class="w-full py-3 px-4 rounded-xl bg-white hover:bg-[#E5E5E5] text-black font-bold text-xs text-center transition">
              Complete Billing & Get 1-Time License Key →
            </a>
            <a href="https://github.com/gana04982-ship-it/autobridge/releases/latest/download/AutoBridgeLabs.exe"
               class="w-full py-2.5 px-4 rounded-xl bg-[#111111] hover:bg-[#191919] border border-[#262626] text-white font-mono text-xs text-center transition">
              Download AutoBridgeLabs.exe (Offline App)
            </a>
            <button type="button" id="closeTrialModalBtn" class="text-xs font-mono text-[#888888] hover:text-white pt-1 cursor-pointer">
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
      <div class="rounded-xl border border-[#262626] bg-[#0A0A0A] px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
        <span class="text-[#888888]">
          Online IP Trial: <strong class="text-white">${filesLeft}/3</strong> files remaining
          • <strong class="text-white">${certsLeft}/3</strong> certificates remaining
        </span>
        <div class="flex items-center gap-3">
          <a href="pricing.html" class="text-[#30A46C] hover:underline">Get Unlimited Key →</a>
          <a href="https://github.com/gana04982-ship-it/autobridge/releases/latest/download/AutoBridgeLabs.exe" class="text-white hover:underline">Download .EXE</a>
        </div>
      </div>`;
  }

  async function initSessionMode() {
    if (isLoopback) {
      // Offline app: verify local license and hide web billing nav links
      document.querySelectorAll('a[href*="pricing.html"], a[href*="download.html"], a[href*="activate.html"]').forEach((a) => {
        a.classList.add("hidden");
      });
      try {
        const resp = await fetch("/api/license");
        const data = await resp.json();
        if (!data.valid) {
          window.location.replace("/locked.html");
        }
      } catch (_) {}
      return;
    }

    // Online website: fetch IP trial status from Cloudflare Edge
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
      // Fallback local counter strictly if edge host unreachable before DNS/deploy settles
      const storeKey = kind === "certificate" ? "ab_local_certs" : "ab_local_files";
      const used = Number(localStorage.getItem(storeKey) || "0");
      if (used >= 3) {
        showLockModal(kind);
        return false;
      }
      localStorage.setItem(storeKey, String(used + 1));
      return true;
    }
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initSessionMode);
  } else {
    initSessionMode();
  }
})();
