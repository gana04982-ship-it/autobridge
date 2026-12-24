/* Presentation only. Existing handlers own validation, repairs, files, metering,
   checkout, licenses and certificates. This layer never calls their APIs. */
(() => {
  'use strict';
  const $ = (selector, node = document) => node.querySelector(selector);
  const all = (selector, node = document) => [...node.querySelectorAll(selector)];
  const observe = (node, options, update) => {
    new MutationObserver(update).observe(node, options);
    update();
  };
  const onClass = (el, fn) => observe(el, {attributes:true, attributeFilter:['class']}, fn);
  const isHidden = node => node.classList.contains('hidden');
  const pressed = (el, value) => el.setAttribute('aria-pressed', String(value));
  const expanded = (el, value) => el.setAttribute('aria-expanded', String(value));
  const compact = matchMedia('(max-width: 1023px)');
  const menu = $('.menu-toggle');
  if (menu) {
    const nav = $('#siteNav');
    const display = open => {
      menu.hidden = !compact.matches;
      nav.hidden = compact.matches && !open;
      menu.textContent = open ? 'Close menu' : 'Menu';
      expanded(menu,open);
    };
    display(false);
    compact.addEventListener('change', () => display(false));
    menu.addEventListener('click', () => display(nav.hidden));
    $('.topbar').addEventListener('keydown', e => {
      if(e.key === 'Escape' && !nav.hidden && compact.matches) {
        display(false);
        menu.focus();
      }
    });
  }
  all('.seg-btn').forEach(el => onClass(el, () => pressed(el,el.classList.contains('active'))));
  if (window.AUTOBRIDGE_IS_OFFLINE) {
    document.body.classList.add('workstation');
    all('.web-only-ui').forEach(el => el.hidden = true);
  }
  // Let the existing close controls handle dismissal. Keep focus inside the visible sheet.
  function attachModal(box) {
    let origin;
    box.setAttribute('role','dialog');
    box.setAttribute('aria-modal','true');
    const close = $('#closeModalBtn, #closeTrialModalBtn',box);
    if (!box.hasAttribute('aria-labelledby')) box.setAttribute('aria-labelledby','trialLimitTitle');
    onClass(box, () => {
      if (isHidden(box)) {
        if (origin) origin.focus();
        origin = null;
      } else {
        origin = document.activeElement;
        close.focus();
      }
    });
    box.addEventListener('keydown', e => {
      if (e.key === 'Escape') close.click();
      if (e.key !== 'Tab') return;
      const list = all('a[href],button:not(:disabled),input',box).filter(el=>el.getClientRects().length);
      const first = list[0], last = list[list.length-1];
      if (e.shiftKey && e.target === first) {e.preventDefault();last.focus();}
      if (!e.shiftKey && e.target === last) {e.preventDefault();first.focus();}
    });
  }
  if ($('#checkoutModal')) attachModal($('#checkoutModal'));
  if ($('.page-inspector,.page-certificate')) {
    const watch = new MutationObserver(() => {
      if ($('#trialLimitModal')) {watch.disconnect(); attachModal($('#trialLimitModal'));}
    });
    watch.observe(document.body,{childList:true});
  }
  // Read the existing screen's output, including any shifted segment numbering.
  // A line reference is never treated as a new rule or as an approval.
  if ($('.workspace')) {
    const drop = $('.dropzone'), paste = $('#pasteContainer'), text = $('textarea',paste);
    const disclosure = $('.disclose'), result = $('.results');
    drop.addEventListener('keydown', event => {
      if (event.target === drop && ['Enter',' '].includes(event.key)) {
        event.preventDefault();
        drop.click();
      }
    });
    if ($('#showPaste')) disclosure.addEventListener('click',()=>paste.classList.toggle('hidden'));
    onClass(paste,()=>{
      expanded(disclosure, !isHidden(paste));
      $('#pasteChevron').textContent = isHidden(paste) ? '▶︎' : '▼︎';
      if (!isHidden(paste)) text.focus();
    });
    $('#clearPaste').addEventListener('click',()=>{
      if (!text.value || confirm('Clear the pasted text?')) text.value='';
      text.focus();
    });
    const run = $('#runXrayBtn, #submitPasteBtn');
    run.addEventListener('click',()=>{
      if (!text.value.trim()) {
        text.setCustomValidity('Paste a complete 856 before running this check.');
        text.reportValidity();
      }
    });
    text.addEventListener('input',()=>text.setCustomValidity(''));
    const columns = all('.source');
    let viewingPreview = false;
    // A preview may still contain unresolved issues. Its tree refers to the
    // proposed column, while the list of applied changes cites the original.
    result.addEventListener('click',e=>{
      if (e.target.closest('#applyFixBtn')) viewingPreview = true;
    },true);
    $('.profiles').addEventListener('click',e=>{
      if (e.target.closest('.oem-btn')) viewingPreview = false;
    },true);
    const find = $('#findToggle'), form = $('#searchBar'), field = $('#seek');
    let matches = [], cursor = -1;
    let activeLine = null;
    const clearLine = () => {
      activeLine?.classList.remove('selected');
      activeLine = null;
    };
    function reveal(line, move = true) {
      clearLine();
      if (!line) return;
      activeLine = line;
      line.classList.add('selected');
      const pane = line.parentElement;
      pane.scrollTop += line.getBoundingClientRect().top - pane.getBoundingClientRect().top - 54;
      if (move && matchMedia('(max-width:767px)').matches) pane.scrollIntoView({block:'nearest'});
    }
    $('#wrapSource').addEventListener('change',e=>{
      $('.compare').classList.toggle('wrapped', e.target.checked);
      if (activeLine) reveal(activeLine,false);
    });
    function resetFind() {
      field.value='';
      matches=[];
      cursor=-1;
      clearLine();
      $('#matchCount').textContent='';
      $('#previous').disabled=$('#next').disabled=true;
    }
    find.addEventListener('click',()=>{
      form.hidden=!form.hidden;
      expanded(find,!form.hidden);
      if (!form.hidden) field.focus();
      else {resetFind();find.focus();}
    });
    function step(delta) {
      if (!matches.length) return;
      cursor = Math.max(0,Math.min(cursor+delta,matches.length-1));
      reveal(matches[cursor],false);
      $('#matchCount').textContent=(cursor+1)+' / '+matches.length;
      $('#previous').disabled=cursor===0;
      $('#next').disabled=cursor===matches.length-1;
    }
    field.addEventListener('input',()=>{
      if (!field.value) return resetFind();
      matches=all('.source .code-line').filter(row=>row.lastElementChild.textContent.includes(field.value));
      cursor=-1;
      clearLine();
      $('#previous').disabled=$('#next').disabled=true;
      if (matches.length) step(1);
      else $('#matchCount').textContent='No matches';
    });
    form.addEventListener('keydown',e=>{
      if (e.key==='Escape') {e.preventDefault(); find.click();}
      if (e.key==='Enter' && e.target===field) {e.preventDefault();step(e.shiftKey ? -1 : 1);}
    });
    $('#previous').addEventListener('click',()=>step(-1));
    $('#next').addEventListener('click',()=>step(1));
    const selectRow = (el, line, move) => {
      all('.evidence [aria-pressed=true]').forEach(row=>pressed(row,false));
      pressed(el,true);
      reveal(line,move);
    };
    function updateEvidence() {
      if (isHidden(result)) return;
      resetFind();
      columns.forEach(col=>{
        col.previousElementSibling.querySelector('span').textContent=col.childElementCount+' segments';
        col.scrollTop=col.scrollLeft=0;
      });
      const header=$('.verdict h2');
      const passed=!!$('#downloadCleanBtn');
      // Use the tag in the actual finding to disambiguate an inserted segment.
      const rows=all('.findings>div,#hlTreeView>.card-inset');
      rows.forEach(el=>{
        const label=$('.badge',el);
        const ref=(el.closest('#hlTreeView') ? $('.row-between > .subtle',el) : label)?.textContent.match(/line\s+(\d+)(?: \[(\w+)\])?/i);
        if (!ref) return;
        const number=Number(ref[1])-1;
        const tag=el.closest('#hlTreeView') ? 'HL' : ref[2];
        const corrected=viewingPreview && (!passed || el.closest('#hlTreeView'));
        const target=(col)=>{
          const row=col.children[number];
          if (!row || !tag || tag==='AST') return row;
          const shown=row.lastElementChild.textContent;
          return shown.startsWith(tag) && !/[A-Z0-9]/i.test(shown.charAt(tag.length)) ? row : null;
        };
        const line=corrected ? target(columns[1]) || target(columns[0]) : target(columns[0]) || target(columns[1]);
        if (!line) return;
        el.setAttribute('role','button');
        el.tabIndex=0;
        pressed(el,false);
        el.title='Show '+(line.parentElement===columns[0]?'original':'proposed')+' segment '+ref[1];
        el.addEventListener('click',()=>selectRow(el,line,true));
        el.addEventListener('keydown',e=>{
          if (['Enter',' '].includes(e.key)) {e.preventDefault();el.click();}
        });
        if (!activeLine) selectRow(el,line,false);
      });
      const status=$('.verdict .badge');
      status.textContent=passed ? 'File checks passed' : 'Review needed';
      if (passed) {
        header.textContent='No issues found by this check';
        $('.verdict p').textContent='Verify the physical load separately. The receiving plant decides acceptance.';
        $('#downloadCleanBtn').textContent='Download checked copy';
        if ($('#openCertBtn')) $('#openCertBtn').textContent=window.AUTOBRIDGE_IS_OFFLINE ? 'Driver record' : 'Open record · uses 1 certificate';
        const detail=$('#issuesList .muted');
        if(detail?.textContent.includes('Zero OEM chargeback')) detail.textContent='Verify the shipping records before dispatch.';
      } else {
        header.textContent=header.textContent.split('•')[0].trim();
        if ($('#applyFixBtn')) $('#applyFixBtn').textContent=$('#applyFixBtn').textContent.replace('Deterministic Repair','changes');
        if ($('#fixAllBtn')) $('#fixAllBtn').textContent='Apply proposed repairs';
        $('.verdict p').textContent='Compare both columns and verify any changes to the shipment details.';
      }
      const detail=$('.result-actions > .mono');
      if(detail && (detail.textContent.includes('zero data') || detail.textContent.includes('locally'))) detail.textContent='Check the packing list before dispatch.';
      if (!document.activeElement?.matches('.oem-btn')) header.focus({preventScroll:true});
    }
    observe(columns[1],{childList:true},()=>{if(columns[1].childElementCount)updateEvidence();});
    onClass(result,()=>{
      if(isHidden(result)){
        viewingPreview=false;
        resetFind();
        expanded(find,false);
        form.hidden=true;
        if (document.activeElement?.closest('.results,.tool-bar')) $('.intake h1').focus();
      }
    });
    if(location.hash==='#ford-count' && $('#sampleFordBtn') && isHidden(result)){
      $('#sampleFordBtn').click();
    }
  }
  const scopes=$('.scopes');
  if (scopes) {
    const tabs=all('a',scopes);
    scopes.setAttribute('role','tablist');
    function show(i) {
      tabs.forEach((tab,j)=>{
        tab.id='mode-'+j;
        tab.setAttribute('role','tab');
        tab.setAttribute('aria-selected',String(i===j));
        tab.tabIndex=i===j ? 0 : -1;
        const panel=$(tab.hash);
        panel.setAttribute('role','tabpanel');
        panel.setAttribute('aria-labelledby',tab.id);
        panel.tabIndex=0;
        panel.hidden=i!==j;
        tab.setAttribute('aria-controls',panel.id);
      });
    }
    tabs.forEach((tab,i)=>{
      tab.addEventListener('click',e=>{e.preventDefault();show(i);});
      tab.addEventListener('keydown',e=>{
        const index={ArrowRight:(i+1)%tabs.length,ArrowLeft:(i+tabs.length-1)%tabs.length,Home:0,End:tabs.length-1,' ':i}[e.key];
        if(index!==undefined){e.preventDefault();tabs[index].focus();show(index);}
      });
    });
    show(Math.max(0,tabs.findIndex(t=>t.hash===location.hash)));
  }
  if ($('#filterGuide')) {
    const guides=all('.directory a');
    $('#filterGuide').addEventListener('input',e=>{
      const term=e.target.value.trim().toLowerCase();
      guides.forEach(el=>el.hidden=!el.textContent.toLowerCase().includes(term));
      $('#guideCount').textContent=guides.filter(el=>!el.hidden).length+' of '+guides.length+' guides';
    });
  }
  if ($('#printDoc')) {
    const index=$('.legal-layout details');
    index.open=!compact.matches;
    compact.addEventListener('change',()=>index.open=!compact.matches);
    $('#printDoc').addEventListener('click',()=>window.print());
    all('nav a',index).forEach(a=>a.addEventListener('click',()=>{
      if(compact.matches) index.open=false;
      all('a',index).forEach(el=>el.removeAttribute('aria-current'));
      a.setAttribute('aria-current','location');
      $(a.hash).focus();
    }));
  }
  if ($('#compareDigest')) {
    const value=$('#digestInput'), result=$('#digestResult');
    if(location.hash==='#verify') $('#verify').open=true;
    value.addEventListener('input',()=>result.textContent='');
    $('#verify').addEventListener('toggle',e=>{
      if (!e.currentTarget.open) {value.value='';result.textContent='';}
    });
    $('#compareDigest').addEventListener('click',()=>{
      const digest=value.value.trim().toLowerCase();
      const valid=/^[a-f0-9]{64}$/.test(digest);
      const match=valid && digest===$('#digest').textContent;
      result.className=match ? 'text-sage' : 'text-crimson';
      result.textContent=match ? 'Checksums match.' : valid ? 'Different checksum. Do not run this file.' : 'Enter all 64 hexadecimal characters.';
    });
    all('[data-copy]').forEach(button=>{
      const label=button.textContent;
      button.addEventListener('click',async()=>{
        const target=document.getElementById(button.dataset.copy);
        try {
          await navigator.clipboard.writeText(target.textContent);
          button.textContent='Copied';
        }catch{
          window.getSelection().selectAllChildren(target);
          button.textContent='Selected · copy manually';
        }
        setTimeout(()=>button.textContent=label,2500);
      });
    });
  }
  // Keep the sample label on the printed copy as well.
  $('#viewDemoCertBtn')?.addEventListener('click',()=>{
    $('#sampleNotice').hidden=false;
  });
  // Presentation of the existing authorized key. No keys are cached by this view.
  if ($('#reveal')) {
    const reveal=$('#reveal'), secret=$('#oneTimeKeyText');
    let timer;
    function mask(){
      clearTimeout(timer);
      secret.hidden=true;
      reveal.textContent='Reveal key';
      expanded(reveal,false);
    }
    reveal.addEventListener('click',()=>{
      if (!secret.hidden) return mask();
      secret.hidden=false;
      expanded(reveal,true);
      reveal.textContent='Hide key';
      timer=setTimeout(mask,30000);
    });
    document.addEventListener('visibilitychange',mask);
    window.addEventListener('blur',mask);
    observe(secret,{childList:true},()=>{
      mask();
      const pending=secret.textContent==='Verifying Dodo payment receipt...';
      const error=!isHidden($('#errorBox'));
      $('#keyBox').hidden=pending || error;
      $('#statusBadge').hidden=error;
      $('#receiptProgress').hidden=!pending;
      if (error) $('#manualLookupBox').classList.remove('hidden');
    });
    $('#paymentIdInput').addEventListener('keydown',e=>{if(e.key==='Enter')$('#fetchKeyBtn').click();});
  }
  if ($('#showLicense')) {
    const box=$('#showLicense'), key=$('#licenseKeyInput');
    const mask=()=>{key.type='password';box.checked=false;};
    box.addEventListener('change',()=>key.type=box.checked?'text':'password');
    window.addEventListener('blur',mask);
    document.addEventListener('visibilitychange',mask);
  }
})();
