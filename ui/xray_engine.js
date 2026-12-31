/* Local review of a single X12 shipment. No network access. */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.AutoBridgeXRay = factory();
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const OEM_PROFILES = { FORD: { label: "Ford sample · 004010", profile: "FORD-AIAG-B10" } };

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
    if (segTerm === "\r" && trimmed[106] === "\n") segTerm = "\r\n";

    if (elemSep === segTerm || elemSep === compSep || compSep === segTerm || /\s/.test(elemSep+compSep)) {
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
    const rawSegs = text.split(segTerm).map(s => s.trim()).filter(Boolean);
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
          levelName: Object.hasOwn(HL_LEVEL_NAMES,level) ? HL_LEVEL_NAMES[level] : "Unknown",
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

  // One execution path for X-Ray and Studio. See tests/test_review_contract.py
  // for the shared rule IDs, segment locations and Python parity fixtures.
  function analyzeAndRepair(text, oemKey = "FORD") {
    const start = performance.now();
    const {elemSep, segTerm, rawLines, ok, error} = extractDelimiters(text);
    const profile = String(oemKey).trim().toUpperCase();
    const violations = [];
    const changes = [];
    const rows = rawLines.map((line, i) => {
      const p = stripTerm(line, segTerm).split(elemSep);
      return {line: i + 1, tag: p[0], p};
    });
    function issue(row, rule_id, title, desc = "Compare with the source shipment and current mapping guide.") {
      violations.push({line: row?.line || 1, tag: row?.tag || "ISA",
        rule_id, title, desc, severity: "ERROR"});
    }
    function result(status, repairedEdi = text) {
      const available = status !== "unable_to_verify";
      return {status, ok: available, spec: available ? OEM_PROFILES.FORD : {label:"Unavailable"},
        elemSep, segTerm, rawLines, violations, changes, repairedEdi,
        changedLines: changes.map(c => c.line),
        cleanLines: changes.length ? extractDelimiters(repairedEdi).rawLines : rawLines,
        hlTree: available ? buildHlTree(rawLines, elemSep, segTerm) : [],
        meta: extractShipmentMeta(available ? rawLines : [], elemSep, segTerm),
        ms: (performance.now() - start).toFixed(1)};
    }
    function stop(code, message) {
      issue(rows[0], code, message, "No shipment decision is available. Review the guide and input.");
      return result("unable_to_verify");
    }
    if (!["FORD", "FORD-AIAG-B10"].includes(profile))
      return stop("UNSUPPORTED_PROFILE", "No checks available for this partner.");
    if (!ok || rows.some(row => !/^[A-Za-z0-9]{2,3}$/.test(row.tag)))
      return stop("INVALID_X12", error || "Invalid segment tag.");
    const [isa, gs, st] = rows, [se, ge, iea] = rows.slice(-3);
    const envelope = rows.filter(r => ["ISA","GS","ST","SE","GE","IEA"].includes(r.tag));
    const parts = text.split(segTerm);
    const shipments = rows.filter(r => r.tag === "BSN");
    if (envelope.map(r => r.tag).join() !== "ISA,GS,ST,SE,GE,IEA" ||
        [isa,gs,st,se,ge,iea].some((r,i) => r !== envelope[i]) ||
        [isa.p[13],gs.p[6],st.p[2],se.p[2],ge.p[2],iea.p[2]].some(v => !v?.trim()) ||
        gs.p[1] !== "SH" || gs.p[8] !== "004010" || st.p[1] !== "856" ||
        parts.at(-1).trim() || parts.slice(0,-1).some(x => !x.trim()) ||
        shipments.length > 1 || shipments.some(r => r.p[1] !== "00") ||
        rows.some(r => r.tag === "TD1" && !r.p[1]?.startsWith("PLT")))
      return stop("UNSUPPORTED_INPUT","Use one complete original 004010 856 with pallet packaging. Check envelope controls and terminators.");

    function trailer(r, control, expected, name, code, countCode, invalidCode) {
      if (r.p[2] !== control) issue(r, code, name + " control numbers disagree");
      if (!/^\d+$/.test(r.p[1] || "")) issue(r, invalidCode, name + " count is invalid");
      else if (Number(r.p[1]) !== expected) issue(r, countCode, name + " count mismatch",
        "Declared " + r.p[1] + ", counted " + expected + ".");
    }
    trailer(iea, isa.p[13], 1, "ISA / IEA", "ENV_IEA02_CONTROL_MISMATCH","ENV_IEA01_GROUP_COUNT_MISMATCH","ENV_IEA01_INVALID_NUMBER");
    trailer(ge, gs.p[6], 1, "GS / GE", "ENV_GE_CONTROL_MISMATCH","ENV_GE01_COUNT_MISMATCH","ENV_GE01_INVALID_NUMBER");
    const count = se.line - st.line + 1;
    trailer(se, st.p[2], count, "ST / SE", "ENV_SE02_CONTROL_MISMATCH","ENV_SE01_COUNT_MISMATCH","ENV_SE01_INVALID_NUMBER");

    const nodes = new Map(), dates = new Map();
    let active, root, next = 1;
    for (const row of rows) {
      const {tag, p} = row;
      if (tag === "HL") {
        const id = Number(p[1]), parent = p[2], level = (p[3] || "").toUpperCase();
        if (!/^-?\d+$/.test(p[1])) { issue(row,"HL_INVALID_ID_NUMBER","Invalid HL identifier"); continue; }
        if (nodes.has(id)) { issue(row,"HL_DUPLICATE_ID","Duplicate HL identifier"); continue; }
        if (id !== next) issue(row,"HL_NON_SEQUENTIAL_ID","Non-sequential HL identifier");
        next = id + 1;
        if (!Object.hasOwn(HL_LEVEL_NAMES, level)) issue(row,"HL_INVALID_LEVEL_CODE","Unknown hierarchy level");
        if (parent && !/^-?\d+$/.test(parent)) issue(row,"HL_INVALID_PARENT_NUMBER","Invalid parent identifier");
        else if (parent && !nodes.has(Number(parent))) issue(row,"HL_ORPHAN_PARENT","Missing or late parent HL");
        active = {row,level,segments:[]};
        if (!parent) {
          if (root) issue(row,"HL_MULTIPLE_ROOTS","Multiple shipment roots");
          if (level !== "S") issue(row,"HL_ROOT_NOT_SHIPMENT","Expected a shipment root");
          root ||= active;
        }
        nodes.set(id,active);
      } else if (active) active.segments.push(row);
      if (tag === "DTM" && ["011","017"].includes(p[1])) {
        const d = p[2] || "";
        const dt = new Date(d.slice(0,4)+"-"+d.slice(4,6)+"-"+d.slice(6,8)+"T00:00:00Z");
        if (!/^\d{8}$/.test(d) || d.startsWith("0000") || !Number.isFinite(+dt) ||
            dt.toISOString().slice(0,10).replaceAll("-","") !== d)
          issue(row, "INVALID_DATE", "Invalid date. Check YYYYMMDD.");
        else {
          if (dates.has(p[1])) issue(row,"AMBIGUOUS_DATE","Multiple dates for one qualifier");
          dates.set(p[1],row);
        }
      }
    }
    if (dates.has("017") && dates.has("011") && dates.get("017").p[2] < dates.get("011").p[2])
      issue(dates.get("017"),"INVERTED_DATE","Arrival precedes departure");
    rows.filter(r=>r.tag==="CTT" && r.p[1] !== String(nodes.size))
      .forEach(r=>issue(r,"CTT_HL_COUNT","Compare CTT01 with the number of HL loops."));
    const at = level => [...nodes.values()].filter(n => n.level === level);
    const find = (node, tag, filter = () => true) => node.segments.find(r => r.tag === tag && filter(r.p));
    if (root?.level !== "S") issue(isa,"FORD-000-NO-SHIPMENT-ROOT","Shipment root missing");
    else {
      const bsn = shipments[0], bol = find(root,"REF", p=>p[1]==="BM");
      const td5 = find(root,"TD5"), td1 = find(root,"TD1"), pallets = at("T");
      if (!bsn) issue(root.row,"FORD-001-MISSING-BSN","Shipment header missing");
      else if (!bsn.p[2]?.trim()) issue(bsn,"FORD-002-EMPTY-SHIPMENT-ID","Shipment ID missing");
      if (!bol) issue(root.row,"FORD-003-MISSING-BOL","Missing bill of lading","Confirm REF*BM using the original bill of lading.");
      else if (!bol.p[2]?.trim()) issue(bol,"FORD-004-EMPTY-BOL","Blank bill of lading");
      if (!td5) issue(root.row,"FORD-005-MISSING-CARRIER","Carrier segment missing");
      else if (!/^[a-z]{2,4}$/i.test(td5.p[3] || "")) issue(td5,"FORD-006-INVALID-SCAC","Check the carrier code");
      if (!td1 && pallets.length) issue(root.row,"MISSING_PALLET_COUNT","No TD1 pallet declaration");
      if (td1) {
        if (!/^\d+$/.test(td1.p[2])) issue(td1,"FORD-007-INVALID-TD1-COUNT","Invalid packaging count");
        else if (Number(td1.p[2]) !== pallets.length) issue(td1,"FORD-008-PALLET-COUNT-MISMATCH","Pallet counts disagree",
          "TD102 declares " + td1.p[2] + ". Tare loops in this file total " + pallets.length + ". Confirm the physical count.");
      }
      if (!find(root,"MEA",p=>["G","WT"].includes(p[2]))?.p[3]?.trim())
        issue(root.row,"FORD-009-MISSING-GROSS-WEIGHT","Gross weight missing");
      if (!find(root,"N1",p=>p[1]==="ST")?.p[4]?.trim()) issue(root.row,"FORD-010-MISSING-SHIP-TO","Ship-to code missing");
      if (!at("O").length) issue(root.row,"FORD-011-NO-ORDER-NODES","Order level missing");
      for (const order of at("O"))
        if (!find(order,"PRF")?.p[1]?.trim()) issue(order.row,"FORD-012-MISSING-PURCHASE-ORDER","Purchase order missing");
      const seen = new Set();
      for (const pallet of pallets) {
        const man = find(pallet,"MAN"), val = man?.p[2]?.trim();
        if (!man) issue(pallet.row,"FORD-013-MISSING-PALLET-SERIAL","Missing pallet label");
        else if (!val) issue(man,"FORD-014-EMPTY-PALLET-SERIAL","Empty pallet serial");
        else if (seen.has(val)) issue(man,"FORD-015-DUPLICATE-PALLET-SERIAL","Duplicate pallet serial");
        else seen.add(val);
      }
      if (!at("I").length) issue(root.row,"FORD-016-NO-ITEM-NODES","Item level missing");
      for (const item of at("I")) {
        const lin = find(item,"LIN"), sn1 = find(item,"SN1");
        if (!lin) issue(item.row,"FORD-017-MISSING-LIN-PART","Part segment missing");
        else {
          if (lin.p[2] !== "BP") issue(lin,"FORD-018-INVALID-PART-QUALIFIER","Review buyer part qualifier",
            "This sample expects BP. Confirm both the qualifier and the part number before editing.");
          if (!lin.p[3]?.trim()) issue(lin,"FORD-019-EMPTY-PART-NUMBER","Part number missing");
        }
        if (!sn1) issue(item.row,"FORD-020-MISSING-SN1-QUANTITY","Quantity segment missing");
        else if (!/^-?\d+$/.test(sn1.p[2])) issue(sn1,"FORD-022-INVALID-QUANTITY-NUMBER","Check the integer quantity");
        else if (Number(sn1.p[2]) <= 0) issue(sn1,"FORD-021-ZERO-QUANTITY","Quantity must be positive");
      }
    }
    const cartons = new Set();
    for (const pack of at("P")) {
      const man = find(pack,"MAN"), val = man?.p[2]?.trim();
      if (!val) issue(man || pack.row,"MISSING_CARTON_SERIAL","Missing carton serial");
      else if (cartons.has(val)) issue(man,"DUPLICATE_CARTON_SERIAL","Duplicate carton serial");
      cartons.add(val);
    }
    violations.sort((a,b)=>a.line-b.line || a.rule_id.localeCompare(b.rule_id));
    let proposal = text;
    if (violations.length===1 && violations[0].rule_id==="ENV_SE01_COUNT_MISMATCH") {
      const fields = parts[se.line-1].split(elemSep);
      fields[1] = String(count);
      parts[se.line-1] = fields.join(elemSep);
      const candidate = parts.join(segTerm);
      if (candidate !== text && analyzeAndRepair(candidate, profile).status === "checks_passed") {
        changes.push({line:se.line,tag:"SE",rule:"SE01",action:"Preview SE01 count of " + count});
        proposal = candidate;
      }
    }
    return result(violations.length ? "needs_review" : "checks_passed", proposal);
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
