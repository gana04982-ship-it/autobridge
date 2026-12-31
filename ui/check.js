/* Shared X-Ray and Studio presentation. Never send an ASN to the quota service. */
(() => {
  "use strict";
  const trap = "ISA*00*          *00*          *ZZ*SUPPLIER       *01*FORDMOTOR      *261119*1400*U*00401*000000001*0*P*>~\nGS*SH*SUPPLIER*FORDMOTOR*20261119*1400*1*X*004010~\nST*856*0001~\nBSN*00*SHIP99999*20261119*1400~\nDTM*011*20261119*1400~\nHL*1**S~\nMEA*PD*G*1500*LB~\nTD1*PLT90*2~\nTD5*B*02*FXFW*M~\nN1*ST*FORD DEARBORN TRUCK*92*00123~\nN1*SF*SUPPLIER DETROIT PLANT*92*99887~\nHL*2*1*O~\nPRF*PO-887766~\nHL*3*2*T~\nMAN*GM*1J000123456789012345~\nHL*4*3*P~\nMAN*GM*3S000123456789012345~\nHL*5*4*I~\nLIN**ZZ*W300-84920-AA~\nSN1**100*EA~\nSE*19*0001~\nGE*1*1~\nIEA*1*000000001~";
  const miscount = "ISA*00*          *00*          *ZZ*SUPPLIER       *01*FORDMOTOR      *261119*1400*U*00401*000000001*0*P*>~\nGS*SH*SUPPLIER*FORDMOTOR*20261119*1400*1*X*004010~\nST*856*0001~\nBSN*00*SHIP12345*20261119*1400~\nDTM*011*20261119*1400~\nHL*1**S~\nMEA*PD*G*1500*LB~\nTD1*PLT90*1~\nTD5*B*02*FXFW*M~\nREF*BM*BOL-987654~\nN1*ST*FORD DEARBORN TRUCK*92*00123~\nN1*SF*SUPPLIER DETROIT PLANT*92*99887~\nHL*2*1*O~\nPRF*PO-554433~\nHL*3*2*T~\nMAN*GM*1J000123456789012345~\nHL*4*3*P~\nMAN*GM*3S000123456789012345~\nHL*5*4*I~\nLIN**BP*W300-84920-AA~\nSN1**100*EA~\nSE*19*0001~\nGE*1*1~\nIEA*1*000000001~";
  const studio = document.body.classList.contains("page-inspector");
  const el = id => document.getElementById(id);
  const set = (id, value) => { el(id).textContent = value; };
  function node(tag, cls, text) {
    const element = document.createElement(tag);
    element.className = cls;
    element.textContent = text;
    return element;
  }
  function error(msg) {
    el("inputProblem").hidden = !msg;
    set("inputProblem",msg);
  }
  function action(id, label, fn) {
    const btn = node("button","btn btn-secondary",label);
    btn.id = id;
    btn.onclick = fn;
    el("xrayActions").append(btn);
  }
  function download(text) {
    const url = URL.createObjectURL(new Blob([text], {type:"application/edi-x12"}));
    const a = document.createElement("a");
    a.href = url;
    a.download = "SE01-review-copy.edi";
    a.click();
    setTimeout(()=>URL.revokeObjectURL(url), 1500);
  }
  function source(id, lines, highlights, cls) {
    el(id).replaceChildren(...lines.map((line,i)=>{
      const row = node("div","code-line " + (highlights.has(i+1) ? cls : ""),"");
      row.append(node("span","line-no",i+1), node("span","",line));
      return row;
    }));
  }
  let summary = "", generation = 0;
  function render(res, name, text) {
    const unavailable = res.status === "unable_to_verify";
    const passed = res.status === "checks_passed";
    const count = res.violations.length;
    set("fileLabel",name);
    set("segStats",res.rawLines.length + " segments");
    set("delimStats",res.ok ? "Delimiter " + res.elemSep : "");
    set("profileLabel",res.spec.label);
    for (const key of ["Bol","Scac","Po","Weight","Trailer"]) set("meta"+key,res.meta[key.toLowerCase()]);
    set("xrayBadge",unavailable ? "Unable to verify" : passed ? "Selected checks passed" : "Needs review");
    el("xrayBadge").className = "badge " + (passed ? "badge-sage" : "badge-crimson");
    set("xrayHeadline",unavailable ? "Outside review coverage" : passed ? "No issues found in the selected checks" :
        count + (count===1 ? " finding" : " findings") + " in the original");
    set("xraySubtext",unavailable ? "No shipment decision is available." :
      passed ? "Confirm the partner guide and physical load separately." :
      res.changes.length ? "The proposed SE01 count passed a second check. Review the copy before use." :
      "No shipment data changed. Check the records before correcting the source.");
    el("xrayActions").replaceChildren();
    if (res.changes.length) action("downloadPreview","Download SE01 preview",()=>download(res.repairedEdi));
    if (passed && studio) {
      const current = generation;
      action("openCertBtn",window.AUTOBRIDGE_IS_OFFLINE ? "Internal record" : "Open record · uses 1 certificate",async()=>{
        try {
          const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
          if (current !== generation) return;
          const sha256 = Array.from(new Uint8Array(digest),n=>n.toString(16).padStart(2,"0")).join("").toUpperCase();
          sessionStorage.setItem("autobridge_manifest", JSON.stringify({...res.meta, reviewVersion:1,
            oem:res.spec.label, segmentCount:res.rawLines.length, sha256, timestamp:new Date().toISOString()}));
          location.href = "certificate.html";
        } catch { set("xraySubtext","Record unavailable. Check browser storage and the secure connection."); }
      });
    }
    const list = el("violationsView");
    list.replaceChildren();
    for (const v of res.violations) {
      const card = node("div","divider-b stack-xs","");
      card.append(node("span","badge badge-crimson","Segment "+v.line+" ["+v.tag+"]"),
        node("strong","",v.title),node("p","muted",v.desc),node("div","mono",v.rule_id));
      list.append(card);
    }
    if (passed) list.append(node("p","note","Customer acceptance and actual packing details remain unverified."));
    set("hlCountTag"," · "+res.hlTree.length);
    el("hlTreeView").replaceChildren(...res.hlTree.map(n=>{
      const card = node("div","card-inset","");
      const row = node("div","row-between","");
      row.append(node("strong","",n.levelName+" "+n.id),node("span","subtle","Segment "+n.line));
      card.append(row,node("p","note",n.parentId ? "Parent "+n.parentId : "Root"));
      n.details.forEach(d=>card.append(node("div","mono",d.preview)));
      return card;
    }));
    const preview = Boolean(res.changes.length);
    el("diffClean").parentElement.hidden = !preview;
    el("diffRaw").parentElement.parentElement.classList.toggle("single-source", !preview);
    source("diffRaw",res.rawLines,new Set(res.violations.map(v=>v.line)),"code-line-err");
    source("diffClean",preview ? res.cleanLines : [],new Set(res.changedLines),"code-line-ok");
    summary = ["AutoBridge 856 · " + res.status, ...res.violations.map(v=>v.rule_id)].join("\n");
    el("requestFixMail").href = "mailto:ganesh@sarkaargroups.com?subject=856%20review&body=" +
      encodeURIComponent("Hi Ganesh,\nCould we discuss a masked 856 example?\n\n" + summary.slice(0,700));
    el("inputSection").classList.add("hidden");
    el("resultsSection").classList.remove("hidden");
    el("xrayHeadline").focus();
  }
  const max = 2 * 1024 * 1024;
  async function check(input, name) {
    const current = ++generation;
    error("");
    try {
      if ((typeof input === "string" ? input.length : input.size) > max)
        throw Error("Use one file under 2 MB.");
      const text = typeof input === "string" ? input :
        new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(await input.arrayBuffer());
      if (current !== generation) return;
      if (!text.trim()) throw Error("Select a nonempty file or paste one 856.");
      const res = AutoBridgeXRay.analyzeAndRepair(text, "FORD");
      if (res.rawLines.length > 12000) throw Error("Use a file of up to 12,000 segments.");
      if (studio) {
        if (typeof window.consumeOnlineQuota !== "function") throw Error("Trial status unavailable.");
        if (!await window.consumeOnlineQuota("file") || current !== generation) return;
        if (window.AUTOBRIDGE_IS_OFFLINE) {
          const resp = await fetch("/api/audit",{method:"POST",headers:{"Content-Type":"application/json"},
            body:JSON.stringify({oem:"FORD-AIAG-B10",edi:text})});
          if (!resp.ok) throw Error("Local check unavailable. Check activation and the workstation service.");
          const data = await resp.json();
          const keys = issues => issues.map(v=>v.rule_id+"@"+(v.line_number || v.line)).sort().join();
          if (data.status !== res.status || keys(data.violations) !== keys(res.violations) ||
              data.repaired_edi !== res.repairedEdi)
            throw Error("The workstation and browser checks disagree. Review with the EDI owner.");
        }
      }
      if (current === generation) render(res,name,text);
    } catch(e) {
      if (current === generation) error("Unable to verify. " + e.message);
    }
  }
  const drop = el("xrayDropzone"), input = el("xrayFileInput");
  drop.onclick = e => { if (e.target !== input) input.click(); };
  drop.ondragover = e => {e.preventDefault();drop.classList.add("drag");};
  drop.ondragleave = () => drop.classList.remove("drag");
  drop.ondrop = e => {
    e.preventDefault(); drop.classList.remove("drag");
    const files = e.dataTransfer.files;
    if (files.length !== 1) return error("Choose one file at a time.");
    check(files[0],files[0].name);
  };
  input.onchange = () => {
    if (input.files[0]) check(input.files[0],input.files[0].name);
    input.value = "";
  };
  el("sampleFordBtn").onclick = ()=>check(trap,"Pallet count example");
  el("sampleCountBtn").onclick = ()=>check(miscount,"SE01 example");
  el("runXrayBtn").onclick = ()=>check(el("xrayTextarea").value,"Pasted file");
  el("scrubCopyBtn").onclick = async()=>{
    try {
      await navigator.clipboard.writeText(summary);
      set("scrubNotice","Copied result and rule IDs only.");
    } catch { set("scrubNotice",summary); }
    el("scrubNotice").classList.remove("hidden");
  };
  function reset() {
    generation++;
    summary="";
    error("");
    el("xrayTextarea").value = "";
    el("xrayActions").replaceChildren();
    for (const id of ["diffRaw","diffClean","hlTreeView","violationsView","scrubNotice","fileLabel",
                     "metaBol","metaScac","metaPo","metaTrailer","metaWeight"]) set(id,"");
    el("scrubNotice").classList.add("hidden");
    el("resultsSection").classList.add("hidden");
    el("inputSection").classList.remove("hidden");
    el("requestFixMail").href = "mailto:ganesh@sarkaargroups.com";
    if (studio) { try {sessionStorage.removeItem("autobridge_manifest");} catch {} }
    document.querySelector(".intake h1").focus();
  }
  el("backToInputBtn").onclick = el("topResetBtn").onclick = reset;
})();
