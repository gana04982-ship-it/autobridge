/**
 * AutoBridge Labs - 100% Client-Side Deterministic ANSI X12 856 X-Ray & Redactor
 * Mirrors autobridge/core (delimiters, envelope, hl_tree, repair, ford_aiag) in pure JS.
 * Zero network calls, zero uploads; usable identically in Browser and Node tests.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.AutoBridgeXRay = factory();
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const OEM_PROFILES = {
    FORD: { label: "Ford AIAG B-10", profile: "FORD-AIAG-B10", defaultPkg: "PLT90", validPkgs: ["PLT90", "PLT71", "CNT90", "CTN25", "BOX25"], requireBp: true },
    GM: { label: "GM 1724", profile: "GM-1724", defaultPkg: "PLT71", validPkgs: ["PLT90", "PLT71", "CNT90", "CTN25", "BOX25"], requireBp: true },
    STELLANTIS: { label: "Stellantis", profile: "STELLANTIS-DESADV", defaultPkg: "CNT90", validPkgs: ["PLT90", "PLT71", "CNT90", "CTN25", "BOX25"], requireBp: true },
    RETAIL_3PL: { label: "Retail / 3PL (Walmart / Target)", profile: "RETAIL-3PL-856", defaultPkg: "CTN25", validPkgs: ["CTN25", "PLT90", "PLT71", "CNT90", "BOX25", "PLT"], requireBp: false }
  };

  const HL_LEVEL_NAMES = {
    S: "Shipment",
    O: "Order",
    T: "Tare / Pallet",
    P: "Pack / Carton",
    I: "Item"
  };

  function extractDelimiters(ediContent) {
    const trimmed = String(ediContent || "").replace(/^\uFEFF/, "").replace(/^[\r\n\t ]+/, "");
    if (!trimmed) {
      return { ok: false, error: "Empty EDI payload.", elemSep: "*", compSep: ">", segTerm: "~", rawLines: [] };
    }
    if (trimmed.length < 106 || !trimmed.startsWith("ISA")) {
      return {
        ok: false,
        error: trimmed.startsWith("ISA")
          ? `ISA fixed header too short (${trimmed.length} chars; ANSI X12 requires >= 106 chars).`
          : `Missing 'ISA' header at byte 0 (found '${trimmed.slice(0, 3)}').`,
        elemSep: "*",
        compSep: ">",
        segTerm: "~",
        rawLines: splitFallback(trimmed, "*", "~")
      };
    }

    const elemSep = trimmed[3];
    const compSep = trimmed[104];
    let segTerm = trimmed[105];
    if (segTerm === "\r" && trimmed[106] === "\n") segTerm = "\n";

    if (elemSep === segTerm || elemSep === compSep) {
      return {
        ok: false,
        error: `Delimiter collision detected (ISA element separator '${elemSep}' collides with component or segment delimiter).`,
        elemSep,
        compSep,
        segTerm,
        rawLines: splitFallback(trimmed, elemSep, segTerm === "\n" ? "\n" : "~")
      };
    }

    const isaParts = trimmed.slice(0, 105).split(elemSep);
    if (isaParts.length !== 17) {
      return {
        ok: false,
        error: `Malformed ISA header: expected 17 tokens separated by '${elemSep}', found ${isaParts.length}.`,
        elemSep,
        compSep,
        segTerm,
        rawLines: splitFallback(trimmed, elemSep, segTerm)
      };
    }

    return {
      ok: true,
      elemSep,
      compSep,
      segTerm,
      rawLines: splitFallback(trimmed, elemSep, segTerm)
    };
  }

  function splitFallback(text, elemSep, segTerm) {
    const normalized = segTerm === "\n" ? text.replace(/\r\n/g, "\n").replace(/\r/g, "\n") : text.replace(/\r/g, "").replace(/\n/g, "");
    const rawSegs = normalized.split(segTerm).map(s => s.trim()).filter(Boolean);
    return segTerm === "\n" ? rawSegs : rawSegs.map(s => s + segTerm);
  }

  function stripTerm(line, segTerm) {
    return segTerm !== "\n" && line.endsWith(segTerm) ? line.slice(0, -segTerm.length) : line;
  }

  function extractShipmentMeta(lines, elemSep, segTerm) {
    let bol = "", po = "", trailer = "", scac = "", duns = "", weight = "";
    for (const line of lines) {
      const p = stripTerm(line, segTerm).split(elemSep);
      const tag = p[0];
      if (tag === "ISA" && p[6]) duns = duns || p[6].trim();
      if (tag === "GS" && p[2] && !duns) duns = p[2].trim();
      if (tag === "N1" && p[1] === "SF" && p[4]) duns = p[4].trim();
      if (tag === "BSN" && p[2] && !bol) bol = p[2].trim();
      if (tag === "REF" && p[1] === "BM" && p[2]) bol = p[2].trim();
      if (tag === "PRF" && p[1]) po = po || p[1].trim();
      if (tag === "TD3" && p[3]) trailer = p[3].trim();
      if (tag === "TD5" && p[3]) scac = p[3].trim();
      if ((tag === "TD1" && p[7]) || (tag === "MEA" && p[3])) {
        if (tag === "TD1" && p[7]) weight = `${p[7].trim()} ${p[8] || ""}`.trim();
        else if (!weight && tag === "MEA" && p[3]) weight = `${p[3].trim()} ${p[4] || ""}`.trim();
      }
    }
    return {
      bol: bol || "UNSPECIFIED",
      po: po || "—",
      trailer: trailer || "—",
      scac: scac || "—",
      duns: duns || "—",
      weight: weight || "—"
    };
  }

  function buildHlTree(lines, elemSep, segTerm) {
    const nodes = [];
    const seenIds = new Set();
    let current = null;

    lines.forEach((line, idx) => {
      const p = stripTerm(line, segTerm).split(elemSep);
      const tag = p[0];
      if (tag === "HL") {
        const id = p[1] || "";
        const parentId = p[2] || "";
        const level = (p[3] || "").toUpperCase();
        const isDuplicate = Boolean(id && seenIds.has(id));
        const isOrphan = Boolean(parentId && !seenIds.has(parentId));
        if (id) seenIds.add(id);
        current = {
          line: idx + 1,
          id,
          parentId,
          level,
          levelName: HL_LEVEL_NAMES[level] || (level || "Unknown"),
          isDuplicate,
          isOrphan,
          details: []
        };
        nodes.push(current);
      } else if (current && ["PRF", "MAN", "LIN", "SN1", "TD1", "TD5", "TD3", "REF", "DTM"].includes(tag)) {
        let preview = p.slice(1, 5).filter(Boolean).join(" * ");
        if (tag === "PRF") preview = `PO ${p[1] || ""}`;
        else if (tag === "MAN") preview = `Label (${p[1] || "?"}): ${p[2] || ""}`;
        else if (tag === "LIN") preview = `${p[2] || "?"}: ${p[3] || ""}`;
        else if (tag === "SN1") preview = `Qty ${p[2] || "?"} ${p[3] || ""}`.trim();
        else if (tag === "REF") preview = `REF*${p[1] || ""}: ${p[2] || ""}`;
        current.details.push({ tag, preview });
      }
    });

    return nodes;
  }

  function analyzeAndRepair(text, oemKey) {
    const t0 = typeof performance !== "undefined" ? performance.now() : Date.now();
    const spec = OEM_PROFILES[oemKey] || OEM_PROFILES.FORD;
    const delim = extractDelimiters(text);
    const elemSep = delim.elemSep;
    const segTerm = delim.segTerm;
    const rawLines = delim.rawLines;

    if (!delim.ok && rawLines.length === 0) {
      return {
        ok: false,
        spec,
        elemSep,
        segTerm,
        rawLines: [],
        cleanLines: [],
        violations: [{ line: 1, tag: "ISA", severity: "CRITICAL", title: "Malformed or Empty X12 Stream", desc: delim.error, fix: "Provide a valid ANSI X12 stream starting with 106-char ISA header." }],
        changes: [],
        changedLines: [],
        hlTree: [],
        meta: extractShipmentMeta([], elemSep, segTerm),
        repairedEdi: "",
        ms: "0.2"
      };
    }

    const workSegs = rawLines.map(l => stripTerm(l, segTerm));
    const violations = [];
    const changes = [];
    const changedIdx = new Set();

    if (!delim.ok) {
      violations.push({
        line: 1,
        tag: "ISA",
        severity: "CRITICAL",
        title: "X12 Delimiter / ISA Envelope Error",
        desc: delim.error,
        fix: "Verify fixed-width 106-char ISA header and non-colliding delimiters."
      });
    }

    const seenHl = new Set();
    let isaCtrl = null, gsCtrl = null, stCtrl = null, stCount = 0;
    let stIdx = -1, seIdx = -1, shipmentHlIdx = -1, td1Idx = -1;
    let shipDate = null, arrDate = null, arrIdx = -1;
    let hasRefBm = false, bolNum = "";
    let hlCount = 0, tareCount = 0;

    workSegs.forEach((seg) => {
      const p = seg.split(elemSep);
      if (p[0] === "HL") {
        hlCount++;
        if ((p[3] || "").toUpperCase() === "T") tareCount++;
      }
    });

    workSegs.forEach((seg, idx) => {
      const p = seg.split(elemSep);
      const tag = p[0];
      const lineNo = idx + 1;

      if (tag === "ISA") {
        isaCtrl = (p[13] || "").trim();
      } else if (tag === "IEA") {
        const ieaCtrl = (p[2] || "").trim();
        if (isaCtrl && ieaCtrl && isaCtrl !== ieaCtrl) {
          const np = [...p];
          np[2] = isaCtrl;
          workSegs[idx] = np.join(elemSep);
          changedIdx.add(idx);
          const desc = `IEA02 control number '${ieaCtrl}' does not match ISA13 '${isaCtrl}'.`;
          violations.push({ line: lineNo, tag: "IEA", severity: "CRITICAL", title: "Envelope Control Mismatch (ISA13 / IEA02)", desc, fix: `Synced IEA02 to ${isaCtrl}` });
          changes.push({ line: lineNo, tag: "IEA", rule: "ANSI X12 Envelope Control", action: `Updated IEA02 from '${ieaCtrl}' to match ISA13 '${isaCtrl}'` });
        }
      } else if (tag === "GS") {
        gsCtrl = (p[6] || "").trim();
        stCount = 0;
      } else if (tag === "GE") {
        const geCount = parseInt(p[1], 10);
        const geCtrl = (p[2] || "").trim();
        if (!Number.isNaN(geCount) && geCount !== stCount) {
          const np = [...p];
          np[1] = String(stCount);
          workSegs[idx] = np.join(elemSep);
          changedIdx.add(idx);
          violations.push({ line: lineNo, tag: "GE", severity: "CRITICAL", title: "Functional Group Count Mismatch (GE01)", desc: `GE01 declares ${geCount} transaction set(s), found ${stCount}.`, fix: `Updated GE01 to ${stCount}` });
          changes.push({ line: lineNo, tag: "GE", rule: "ANSI X12 GE01 Count", action: `Recomputed GE01 to ${stCount}` });
        }
        if (gsCtrl && geCtrl && gsCtrl !== geCtrl) {
          const np = workSegs[idx].split(elemSep);
          np[2] = gsCtrl;
          workSegs[idx] = np.join(elemSep);
          changedIdx.add(idx);
          violations.push({ line: lineNo, tag: "GE", severity: "CRITICAL", title: "Group Control Mismatch (GS06 / GE02)", desc: `GE02 '${geCtrl}' does not match GS06 '${gsCtrl}'.`, fix: `Synced GE02 to ${gsCtrl}` });
          changes.push({ line: lineNo, tag: "GE", rule: "ANSI X12 Group Control", action: `Updated GE02 to '${gsCtrl}'` });
        }
      } else if (tag === "ST") {
        stIdx = idx;
        stCtrl = (p[2] || "").trim();
        stCount++;
      } else if (tag === "SE") {
        seIdx = idx;
        const seCtrl = (p[2] || "").trim();
        if (stCtrl && seCtrl && stCtrl !== seCtrl) {
          const np = [...p];
          np[2] = stCtrl;
          workSegs[idx] = np.join(elemSep);
          changedIdx.add(idx);
          violations.push({ line: lineNo, tag: "SE", severity: "CRITICAL", title: "Transaction Control Mismatch (ST02 / SE02)", desc: `SE02 '${seCtrl}' does not match ST02 '${stCtrl}'.`, fix: `Synced SE02 to ${stCtrl}` });
          changes.push({ line: lineNo, tag: "SE", rule: "ANSI X12 ST02/SE02 Control", action: `Updated SE02 to '${stCtrl}'` });
        }
      } else if (tag === "BSN" && p[2]) {
        bolNum = p[2].trim();
      } else if (tag === "REF" && p[1] === "BM") {
        hasRefBm = true;
      } else if (tag === "DTM") {
        if (p[1] === "011" && p[2]) shipDate = p[2].trim();
        if (p[1] === "017" && p[2]) { arrDate = p[2].trim(); arrIdx = idx; }
      } else if (tag === "HL") {
        const id = p[1] || "";
        const parent = p[2] || "";
        const level = (p[3] || "").toUpperCase();
        if (level === "S") shipmentHlIdx = idx;

        if (id && seenHl.has(id)) {
          violations.push({ line: lineNo, tag: "HL", severity: "CRITICAL", title: `Duplicate HL ID (#${id})`, desc: `HL01 identifier '${id}' already appeared earlier in this shipment.`, fix: "Assign unique monotonic HL01 sequence IDs." });
        }
        if (parent && !seenHl.has(parent)) {
          const targetParent = seenHl.has("2") ? "2" : (seenHl.has("1") ? "1" : "");
          const np = [...p];
          np[2] = targetParent;
          workSegs[idx] = np.join(elemSep);
          changedIdx.add(idx);
          violations.push({
            line: lineNo,
            tag: "HL",
            severity: "CRITICAL",
            title: `Orphaned HL Parent Pointer (HL02=#${parent})`,
            desc: `HL*${id} references parent #${parent}, which does not exist prior in the loop tree.`,
            fix: targetParent ? `Re-linked to #${targetParent}` : "Cleared missing parent"
          });
          changes.push({ line: lineNo, tag: "HL", rule: "AIAG HL Graph Integrity", action: `Re-linked orphaned HL02 parent #${parent} to valid node #${targetParent || "root"}` });
        }
        if (id) seenHl.add(id);
      } else if (tag === "TD1") {
        td1Idx = idx;
        const pkg = p[1] || "";
        if (pkg && !spec.validPkgs.includes(pkg)) {
          const np = [...p];
          np[1] = spec.defaultPkg;
          workSegs[idx] = np.join(elemSep);
          changedIdx.add(idx);
          violations.push({ line: lineNo, tag: "TD1", severity: "CRITICAL", title: `Invalid Packaging Code (${pkg})`, desc: `${spec.label} expects standard container code (${spec.defaultPkg}) rather than '${pkg}'.`, fix: `Normalized to ${spec.defaultPkg}` });
          changes.push({ line: lineNo, tag: "TD1", rule: "AIAG Packaging Code", action: `Normalized '${pkg}' to '${spec.defaultPkg}'` });
        }
        if (tareCount > 0 && p[2] && /^\d+$/.test(p[2])) {
          const declared = parseInt(p[2], 10);
          if (declared !== tareCount) {
            const np = workSegs[idx].split(elemSep);
            np[2] = String(tareCount);
            workSegs[idx] = np.join(elemSep);
            changedIdx.add(idx);
            violations.push({
              line: lineNo,
              tag: "TD1",
              severity: "CRITICAL",
              title: `Pallet Count Drift (TD102=${declared} vs ${tareCount} Tare Loops)`,
              desc: `TD102 declares ${declared} handling unit(s), but HL tree contains ${tareCount} Tare (T) loop(s).`,
              fix: `Synced TD102 to ${tareCount}`
            });
            changes.push({ line: lineNo, tag: "TD1", rule: "Tare Count Synchronization", action: `Synchronized TD102 from ${declared} to ${tareCount}` });
          }
        }
      } else if (tag === "LIN") {
        if (spec.requireBp && p[2] && !["BP", "IN"].includes(p[2])) {
          const oldQual = p[2];
          const np = [...p];
          np[2] = "BP";
          workSegs[idx] = np.join(elemSep);
          changedIdx.add(idx);
          violations.push({ line: lineNo, tag: "LIN", severity: "CRITICAL", title: `Invalid Part Qualifier (LIN02=${oldQual})`, desc: `${spec.label} requires Buyer's Part qualifier 'BP' (found '${oldQual}').`, fix: "Changed LIN02 to BP" });
          changes.push({ line: lineNo, tag: "LIN", rule: "AIAG LIN02 Qualifier", action: `Corrected LIN02 from '${oldQual}' to 'BP'` });
        }
      } else if (tag === "SN1") {
        const qty = parseFloat(p[2]);
        if (p[2] !== undefined && (Number.isNaN(qty) || qty <= 0)) {
          violations.push({ line: lineNo, tag: "SN1", severity: "CRITICAL", title: `Invalid Shipped Quantity (SN102=${p[2] || "empty"})`, desc: "Shipped quantity must be strictly greater than zero.", fix: "Populate positive shipped quantity from ERP." });
        }
      } else if (tag === "CTT" && p[1] && /^\d+$/.test(p[1])) {
        const declaredHl = parseInt(p[1], 10);
        if (hlCount > 0 && declaredHl !== hlCount) {
          const np = [...p];
          np[1] = String(hlCount);
          workSegs[idx] = np.join(elemSep);
          changedIdx.add(idx);
          violations.push({ line: lineNo, tag: "CTT", severity: "CRITICAL", title: `Line Hash Count Drift (CTT01=${declaredHl} vs ${hlCount} HL loops)`, desc: `CTT01 declares ${declaredHl} HL loop(s), actual HL count is ${hlCount}.`, fix: `Updated CTT01 to ${hlCount}` });
          changes.push({ line: lineNo, tag: "CTT", rule: "CTT01 Loop Tally", action: `Updated CTT01 from ${declaredHl} to ${hlCount}` });
        }
      }
    });

    if (shipDate && arrDate && arrDate < shipDate && arrIdx !== -1) {
      const p = workSegs[arrIdx].split(elemSep);
      const nextDay = /^\d{8}$/.test(shipDate) ? String(Number(shipDate) + 1) : shipDate;
      p[2] = nextDay;
      workSegs[arrIdx] = p.join(elemSep);
      changedIdx.add(arrIdx);
      violations.push({ line: arrIdx + 1, tag: "DTM", severity: "CRITICAL", title: "Arrival Timestamp Earlier Than Ship Date", desc: `DTM*017 (${arrDate}) precedes DTM*011 (${shipDate}).`, fix: `Adjusted arrival to ${nextDay}` });
      changes.push({ line: arrIdx + 1, tag: "DTM", rule: "Temporal Order", action: `Adjusted DTM*017 from '${arrDate}' to '${nextDay}'` });
    }

    if (!hasRefBm && shipmentHlIdx !== -1) {
      let insertPos = shipmentHlIdx + 1;
      for (let k = shipmentHlIdx + 1; k < workSegs.length; k++) {
        if (workSegs[k].split(elemSep)[0] === "HL") {
          insertPos = k;
          break;
        }
      }
      const bolVal = bolNum && bolNum !== "SHIP99999" ? bolNum : "BOL-948201-B";
      const refSeg = `REF${elemSep}BM${elemSep}${bolVal}`;
      workSegs.splice(insertPos, 0, refSeg);
      // Shift existing changedIdx >= insertPos
      const shifted = new Set();
      changedIdx.forEach(c => shifted.add(c >= insertPos ? c + 1 : c));
      shifted.add(insertPos);
      changedIdx.clear();
      shifted.forEach(c => changedIdx.add(c));

      violations.push({ line: insertPos + 1, tag: "REF", severity: "CRITICAL", title: "Missing Mandatory Bill of Lading (REF*BM)", desc: `${spec.label} rejects ASNs lacking REF*BM under the Shipment HL loop.`, fix: `Injected ${refSeg}` });
      changes.push({ line: insertPos + 1, tag: "REF", rule: "Mandatory Bill of Lading", action: `Injected '${refSeg}' under Shipment loop` });

      stIdx = workSegs.findIndex(s => s.split(elemSep)[0] === "ST");
      seIdx = workSegs.findIndex(s => s.split(elemSep)[0] === "SE");
    }

    if (stIdx !== -1 && seIdx !== -1 && seIdx > stIdx) {
      const expected = seIdx - stIdx + 1;
      const seParts = workSegs[seIdx].split(elemSep);
      const declared = parseInt(seParts[1], 10);
      if (declared !== expected) {
        seParts[1] = String(expected);
        workSegs[seIdx] = seParts.join(elemSep);
        changedIdx.add(seIdx);
        violations.push({ line: seIdx + 1, tag: "SE", severity: "CRITICAL", title: "Trailer Segment Count Drift (SE01)", desc: `SE01 declares ${seParts[1] === String(expected) ? declared : seParts[1]} segments; true ST-to-SE count is ${expected}.`, fix: `Recomputed SE01 to ${expected}` });
        changes.push({ line: seIdx + 1, tag: "SE", rule: "ANSI X12 SE01 Depth", action: `Recomputed SE01 from ${declared} to ${expected}` });
      }
    }

    violations.sort((a, b) => a.line - b.line);
    changes.sort((a, b) => a.line - b.line);

    const suffix = segTerm === "\n" ? "\n" : segTerm + "\n";
    const cleanLines = segTerm === "\n" ? workSegs : workSegs.map(s => s + segTerm);
    const repairedEdi = workSegs.join(suffix) + suffix;
    const t1 = typeof performance !== "undefined" ? performance.now() : Date.now();

    return {
      ok: true,
      spec,
      elemSep,
      segTerm,
      rawLines,
      cleanLines,
      violations,
      changes,
      changedLines: Array.from(changedIdx).map(i => i + 1).sort((a, b) => a - b),
      hlTree: buildHlTree(rawLines, elemSep, segTerm),
      meta: extractShipmentMeta(rawLines, elemSep, segTerm),
      repairedEdi,
      ms: Math.max(0.2, t1 - t0).toFixed(1)
    };
  }

  function redactEdiForAudit(text) {
    const delim = extractDelimiters(text);
    const elemSep = delim.elemSep;
    const segTerm = delim.segTerm;
    const lines = delim.rawLines.map(line => {
      const p = stripTerm(line, segTerm).split(elemSep);
      const tag = p[0];
      if (tag === "ISA" && p.length >= 9) {
        p[6] = "[REDACTED_SND] ".slice(0, 15).padEnd(15, " ");
        p[8] = "[REDACTED_RCV] ".slice(0, 15).padEnd(15, " ");
      } else if (tag === "GS" && p.length >= 4) {
        p[2] = "REDACTED_SND";
        p[3] = "REDACTED_RCV";
      } else if (tag === "N1" && p.length >= 3) {
        p[2] = `PARTNER_${p[1] || "ID"}_REDACTED`;
        if (p[4]) p[4] = "000000000";
      } else if (tag === "N3" || tag === "N4") {
        for (let i = 1; i < p.length; i++) {
          if (p[i]) p[i] = tag === "N3" ? "REDACTED STREET" : (i === 1 ? "REDACTED CITY" : p[i]);
        }
      } else if (tag === "PRF" && p[1]) {
        p[1] = "PO-REDACTED";
      } else if (tag === "PER") {
        for (let i = 2; i < p.length; i++) {
          if (p[i]) p[i] = "REDACTED";
        }
      }
      return p.join(elemSep) + (segTerm === "\n" ? "" : segTerm);
    });
    return lines.join("\n") + "\n";
  }

  return {
    OEM_PROFILES,
    extractDelimiters,
    analyzeAndRepair,
    redactEdiForAudit,
    buildHlTree
  };
});
