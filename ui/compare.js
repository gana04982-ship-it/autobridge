/* Local field comparison. No persistence, tracker, uploads or network calls. */
(function (root) {
  "use strict";
  const fields = ["Part · LIN03", "Ship date · DTM 011", "Ship time · DTM 011", "Quantity · SN102",
                  "Bill of lading · BM", "Packing slip · PK", "Supplier · SU",
                  "Ship from · SF", "Ship to · ST", "Destination · MA"];
  const sample = ["DEMO-47","20261215","0920","100 EA","BL-0084","PK-0142","SUP-A","SITE-B","PLANT-C","PLANT-C"];
  function read(text, purpose, engine) {
    if (!text || text.length > 2 * 1024 * 1024) throw Error("Provide two masked files under 2 MB each.");
    const d = engine.extractDelimiters(text);
    if (!d.ok) throw Error("Use complete X12 interchanges with a valid ISA header.");
    const rows = d.rawLines.map(line=>(line.endsWith(d.segTerm) ? line.slice(0,-d.segTerm.length) : line).split(d.elemSep));
    const matching = (tag,q) => rows.filter(r=>r[0]===tag && (!q || r[1]===q));
    function one(tag, q) {
      const possible = matching(tag, q);
      return possible.length === 1 ? possible[0] : [];
    }
    const envelope = rows.filter(r=>["ISA","GS","ST","SE","GE","IEA"].includes(r[0]));
    if (envelope.map(r=>r[0]).join() !== "ISA,GS,ST,SE,GE,IEA" ||
        rows[2]?.[0] !== "ST" || rows.at(-3)?.[0] !== "SE" ||
        one("ST")[1] !== "856" || one("BSN")[1] !== purpose ||
        matching("LIN").length !== 1 || matching("SN1").length !== 1)
      throw Error("Use one original (00) and one cancellation (01), each with one 856, one LIN and one SN1.");
    const get = (r,i) => r[i]?.trim() || "";
    const date = one("DTM","011"), qty = one("SN1"), lin = one("LIN");
    const part = lin[2]==="BP" ? get(lin,3) : "";
    const amount = get(qty,2) && get(qty,3) ? qty[2]+" "+qty[3] : "";
    return [part, get(date,2), get(date,3), amount,
      ...["BM","PK"].map(q=>get(one("REF",q),2)),
      ...["SU","SF","ST","MA"].map(q=>get(one("N1",q),4))];
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = {read};
    return;
  }
  const $ = id=>document.getElementById(id);
  const form = $("comparePanel");
  function setHeading(demo) {
    $("recordHeading").textContent = demo ? "Which quantity belongs on the cancellation?" : "Original and cancellation";
    $("exampleCopy").hidden = !demo;
  }
  function show(a,b,demo) {
    setHeading(demo);
    $("exampleKind").textContent = demo ? "Fictional example / FCA US CHASE / Error 224" : "Your comparison / Selected literal fields only";
    let diff = 0, missing = 0;
    $("recordRows").replaceChildren(...fields.map((name,i)=>{
      const r = document.createElement("tr");
      let verdict = "Match";
      if (!a[i] || !b[i]) { verdict="Unverified"; r.className="unchecked"; missing++; }
      else if (a[i] !== b[i]) { verdict="Different"; r.className="different"; diff++; }
      for (const val of [name,a[i] || "—", b[i] || "—",verdict]) {
        const td = r.insertCell();
        td.textContent = val;
      }
      return r;
    }));
    $("caseResult").textContent = demo ? "The cancellation uses 80 EA. Check the accepted original before changing the mapping." :
      diff + " different · " + missing + " unverified. Verify shipment identity, partner rules and receiving status separately.";
    $("printReview").disabled = false;
  }
  function invalidate(message) {
    setHeading(false);
    $("recordRows").replaceChildren();
    $("printReview").disabled = true;
    $("exampleKind").textContent = "Comparison pending";
    $("caseResult").textContent = message;
  }
  function reset() {
    form.reset();
    form.hidden = true;
    $("showCompare").setAttribute("aria-expanded","false");
    const cancel = sample.slice();
    cancel[3] = "80 EA";
    show(sample,cancel,true);
  }
  $("restoreDemo").onclick = reset;
  $("printReview").onclick = ()=>window.print();
  $("showCompare").onclick = ()=>{
    form.hidden = !form.hidden;
    $("showCompare").setAttribute("aria-expanded",String(!form.hidden));
    if (!form.hidden) $("original").focus();
  };
  $("clearRecords").onclick = ()=>{
    form.reset();
    invalidate("Cleared. Paste a new pair or reset to the fictional example.");
    $("original").focus();
  };
  form.oninput = ()=>invalidate("Select Compare fields to review this pair.");
  form.onsubmit = event=>{
    event.preventDefault();
    try {
      const original = read($("original").value,"00",root.AutoBridgeXRay);
      const cancel = read($("cancel").value,"01",root.AutoBridgeXRay);
      show(original,cancel,false);
    } catch(e) { invalidate("Unable to compare. " + e.message); }
    $("example").scrollIntoView();
  };
  window.addEventListener("pagehide",reset);
  reset();
})(globalThis);
