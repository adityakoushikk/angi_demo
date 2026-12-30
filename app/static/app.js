"use strict";

const $ = sel => document.querySelector(sel);
const $$ = sel => [...document.querySelectorAll(sel)];
const symbols = {
  trash:'M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7',
  inbox:'M4 4h16l2 11v5H2v-5L4 4ZM2 14h6l2 3h4l2-3h6',
  mail:'M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM3 6l9 7 9-7',
  building:'M4 21V4a1 1 0 0 1 1-1h9v18m0-13h6v13M2 21h20M8 7h2m-2 4h2m-2 4h2m7-3h.1m-.1 4h.1',
  webhook:'M7.5 13.5l3-5.2a4 4 0 1 1 5.3-4M5 13a4 4 0 1 0 5 4h6m-2-9 3 5a4 4 0 1 1-2 7',
  monitor:'M4 3h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Zm8 14v4m-5 0h10',
  panel:'M4 3h16a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1ZM9 3v18',
  chevron:'m9 6 6 6-6 6',left:'m15 6-6 6 6 6',down:'m6 9 6 6 6-6',plus:'M12 5v14M5 12h14',
  refresh:'M20 5v6h-6M4 19v-6h6M20 11a8 8 0 0 0-14-5M4 13a8 8 0 0 0 14 5',
  search:'M17 10a7 7 0 1 0-14 0 7 7 0 1 0 14 0Zm-2 5 6 6',
  filter:'M3 7h4m4 0h10m-18 10h10m4 0h4M7 5h4v4H7zM13 15h4v4h-4z',
  close:'M6 6l12 12M18 6 6 18',sort:'M12 4v16m-6-6 6 6 6-6',up:'M12 20V4m-6 6 6-6 6 6',
  shield:'M12 2 3.5 5v6q0 7 8.5 11 8.5-4 8.5-11V5L12 2Zm-4 10 3 3 5-6',
  check:'m5 12 4 4 10-10',alert:'M12 8v5m0 3v.2M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0Z',
  users:'M12 8a4 4 0 1 0-8 0 4 4 0 0 0 8 0ZM2 20v-1q0-4 6-4t6 4v1M16 4a4 4 0 0 1 0 8m1 3q5 0 5 4v1',
  clock:'M12 7v5l4 2M21 12a9 9 0 1 0-18 0 9 9 0 0 0 18 0Z',
  eye:'M2 12q10-15 20 0-10 15-20 0ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z',
  copy:'M8 8h13v13H8zM4 16H3V3h13v1',
};
const icon = name => `<svg viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${symbols[name]}"/></svg>`;
$$("i[data-icon]").forEach(el => el.outerHTML = icon(el.dataset.icon));
const esc = text => String(text ?? "").replace(/[&<>"']/g, s=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[s]);
const pages = {
  leads:["Lead inbox","Track incoming Angi leads and their booking emails."],
  emails:["Email outbox","Inspect the introductory email for each request and track delivery attempts."],
  tenants:["Tenants","Each Angi account routes incoming leads to one business."],
  reviews:["Credit review","Compare flagged submissions before requesting credit. No claim is filed automatically."],
  webhook:["Angi webhook","Share the HTTPS endpoint and sample request. Send the API key privately."],
};
const mailLabels = {pending:"Pending",sending:"Sending",accepted:"Accepted",preview:"Preview",failed:"Failed",suppressed:"Suppressed"};
const mailIcons = {pending:"clock",sending:"refresh",accepted:"check",preview:"eye",failed:"alert",suppressed:"shield"};
const badge = status => `<span class="status ${status}">${icon(mailIcons[status])}${mailLabels[status]}</span>`;
const nameOf = row => row.payload.FirstName+" "+row.payload.LastName;
const avatar = row => `<span class="avatar color${(row.id + 3) % 6}">${esc((row.payload.FirstName.trim().slice(0,1)+row.payload.LastName.trim().slice(0,1)).toUpperCase())}</span>`;
const dateFmt = new Intl.DateTimeFormat("en-US",{month:"short",day:"numeric"});
const timeFmt = new Intl.DateTimeFormat("en-US",{hour:"numeric",minute:"2-digit"});
const stamp = ts => new Date(ts*1000).toLocaleString();
const when = ts => `${dateFmt.format(ts*1000)}<small>${timeFmt.format(ts*1000)}</small>`;
const $detail = $("#details"), $composer = $("#composer");
const paging = 8;
let page = "leads", state, older = false, cursor = 0, opened, tab, notice, last = "", requestId = 0;
let samples = localStorage.getItem("show-samples") !== "no";

function toast(text) {
  clearTimeout(notice);
  $("#toast").textContent = text;
  $("#toast").hidden = false;
  notice = setTimeout(()=>$("#toast").hidden = true,4200);
}
function api(path, opts={}) {
  return fetch("/api/"+path, {...opts, headers:{"X-Local-Request":"1",...opts.headers}});
}
function openMenu(open) {
  document.body.classList.toggle("menu-open",open);
  $("#scrim").hidden = !open;
}
$("#menu").onclick = () => {
  if (matchMedia("(max-width:1000px)").matches) openMenu(!document.body.classList.contains("menu-open"));
  else document.body.classList.toggle("minimal");
};
$("#scrim").onclick = () => openMenu(false);
window.addEventListener("resize",()=>{ if(innerWidth>1000) openMenu(false); });
document.addEventListener("keydown",ev=>{if(ev.key==="Escape") openMenu(false);});
$$("nav a").forEach(a=>a.addEventListener("click",()=>openMenu(false)));
function navigate() {
  const target = location.hash.slice(1);
  page = Object.hasOwn(pages,target) ? target : "leads";
  $$("nav a").forEach(a=>{
    if(a.dataset.nav === page) a.setAttribute("aria-current","page");
    else a.removeAttribute("aria-current");
  });
  $("#where").textContent = $("#title").textContent = pages[page][0];
  $("#subtitle").textContent = pages[page][1];
  document.title = pages[page][0]+" · Netic";
  const table = page==="leads" || page==="emails";
  $("#list").hidden = $("#stats").hidden = !table;
  $("#inbox-actions").hidden = !table;
  $("#clear-leads").hidden = page!=="leads";
  $("#special").hidden = table;
  $("#search").placeholder = page==="emails" ? "Search messages…" : "Search leads…";
  $("#search").value = $("#tenant").value = $("#status").value = "";
  $("#status option[value=suppressed]").hidden=page==="emails";
  cursor=0;
  older=false;
  if ($detail.open) $detail.close();
  render();
}
window.addEventListener("hashchange",navigate);
const visible = () => state.leads.filter(row=>samples || !state.sample_ids.includes(row.id));
function render() {
  if (!state) return;
  const rows = visible();
  $("#rail-count").textContent = rows.length;
  $("#review-count").textContent = rows.filter(r=>r.rebate?.status==="open").length;
  if (page==="reviews") return renderReviews(rows);
  if (page==="webhook") return renderSetup();
  if (page==="tenants") {
    $("#special").innerHTML = `<section class="card">${state.tenants.map((t,i)=>{
      const count = rows.filter(r=>r.tenant_id===t.id).length;
      return `<button class="tenant-row" data-account="${esc(t.angi_account_id)}">
        <span class="tenant-icon ${["mint","blue","purple"][i%3]}">${icon("building")}</span>
        <div><strong>${esc(t.name)}</strong><small>Angi account · ${esc(t.angi_account_id)}</small>
        <small>${t.service_zips?.length?"Service ZIPs · "+esc(t.service_zips.join(", ")):"All ZIPs"}</small></div>
        <span>${count} lead${count===1?"":"s"}</span>${icon("chevron")}</button>`;
    }).join("")}</section>`;
    return;
  }
  const preview = state.mode==="preview";
  const tally = s => rows.filter(r=>r.email.status===s).length;
  const stats = [
    ["mint","users","Total leads",rows.length],
    ["blue","mail",preview?"Email previews":"Emails accepted",tally(preview?"preview":"accepted")],
    ["purple","shield","Webhook retries",rows.reduce((n,r)=>n+r.duplicate_count,0)],
    ["amber","alert","Needs attention",rows.filter(r=>r.email.status==="failed" || r.email.last_error_code && r.email.status==="pending").length],
  ];
  $("#stats").innerHTML=stats.map(([color,symbol,label,value])=>
    `<div class="stat"><div class="stat-icon ${color}">${icon(symbol)}</div><div><span>${label}</span><b>${value}</b></div></div>`).join("");
  renderRows();
}
function renderRows(){
  if(!state) return;
  const search = $("#search").value.trim().toLowerCase();
  const tenant = $("#tenant").value, status = $("#status").value;
  const filtered = visible().filter(r=>
    (page!=="emails" || r.email.status!=="suppressed") &&
    (!tenant || r.angi_account_id===tenant) && (!status || r.email.status===status) &&
    (!search || [nameOf(r),r.email.recipient, r.payload.PhoneNumber, r.payload.Category,r.email.subject,
        r.tenant_name, r.correlation_id,r.angi_account_id,"#"+r.id].join(" ").toLowerCase().includes(search)));
  if(older) filtered.reverse();
  const size = filtered.length, email = page==="emails";
  cursor = Math.max(0, Math.min(cursor,Math.ceil(size/paging)-1));
  const start = cursor*paging;
  $("#total").textContent = (size ? `${start+1}–${Math.min(start+paging,size)} of ${size}` : "0")
    + (email ? (size===1?" email":" emails") : (size===1?" lead":" leads"));
  $("#prev").disabled = cursor===0;
  $("#next").disabled = start+paging>=size;
  if (!size) {
    const filtering = tenant || status || search;
    $("#rows").innerHTML = `<div class="empty">${icon(email?"mail":"inbox")}
      <h3>${filtering?"No matching results":email?"Your outbox is empty":"Ready for your first lead"}</h3>
      <p>${filtering?"Try a different name, tenant or email status.":"Submit a test lead or send a request to the Angi webhook to see it here."}</p>
      <button class="secondary" id="empty-action">${filtering?"Clear filters":"Test a lead"}</button></div>`;
    $("#empty-action").onclick = filtering ? clearFilters : ()=>compose();
    return;
  }
  $("#rows").innerHTML = `<div class="table-row row-head"><span>${email?"Recipient":"Lead"}</span>
    <span class="service">${email?"Attempts":"Service"}</span><span class="tenant-cell">Tenant</span>
    <span>${email?"Status":"Email status"}</span><button class="when" id="sort" title="Reverse sort order">Received ${icon(older?"up":"sort")}</button><span></span></div>`+
    filtered.slice(start,start+paging).map(r=>{
      const p = r.payload, job = r.email;
      return `<button class="table-row record" data-id="${r.id}">
        <span class="customer">${avatar(r)}<span><strong>${esc(nameOf(r))}</strong><small>${esc(job.recipient)}</small></span></span>
        <span class="service">${email?job.attempts:esc(p.Category)}<small>${email?esc(job.mode):esc(p.Urgency)}</small></span>
        <span class="tenant-cell">${esc(r.tenant_name)}${r.rebate?.status==="open"?'<small class="flag">Credit review</small>':""}</span>${badge(job.status)}
        <span class="when">${when(r.received_at)}</span>${icon("chevron")}</button>`;
    }).join("");
  $("#sort").onclick=()=>{older=!older; cursor=0;renderRows();};
}
function clearFilters(){
  $("#search").value=$("#tenant").value=$("#status").value="";
  cursor=0; older=false; renderRows();
}
const clearDialog=$("#clear-dialog"), clearConfirm=$("#clear-confirm");
let confirmedSnapshot;
$("#clear-leads").onclick=()=>{
  if(!state?.clear_snapshot) return;
  confirmedSnapshot=state.clear_snapshot;
  const count=state.leads.length;
  const pending=state.leads.filter(r=>r.email.status==="pending").length;
  $("#clear-title").textContent=`Clear ${count} lead${count===1?"":"s"}?`;
  $("#clear-scope").textContent="This clears every tenant’s leads in the current database, including hidden and filtered records, email history and credit reviews.";
  $("#clear-effect").textContent=`${pending?pending+" pending email job"+(pending===1?"":"s")+" will be canceled. ":""}Job numbers restart at 1. ${state.mode==="preview"?"Duplicate history will be reset.":"Replaying an old request can send a real email again."}`;
  $("#clear-error").hidden=true;
  clearDialog.showModal();
};
clearDialog.oncancel=e=>{if($("#clear-cancel").disabled) e.preventDefault()};
clearConfirm.onclick=async()=>{
  clearConfirm.disabled=$("#clear-cancel").disabled=true;
  clearConfirm.textContent="Backing up…";
  $("#clear-error").hidden=true;
  try{
    const res=await api("leads/clear",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({confirm:"CLEAR",snapshot:confirmedSnapshot})});
    const result=await res.json();
    if(!res.ok) throw Error(result.detail || "Refresh and try again.");
    clearDialog.close();
    exampleMode=null;
    await refresh();
    clearFilters();
    toast(`Cleared ${result.cleared} lead${result.cleared===1?"":"s"}. Backup saved in data/${result.backup}`);
  }catch(error){
    $("#clear-error").textContent=error.message;
    $("#clear-error").hidden=false;
  }finally{
    clearConfirm.disabled=$("#clear-cancel").disabled=false;
    clearConfirm.textContent="Back up and clear";
  }
};
$("#rows").onclick=e=>{
  const row=e.target.closest("[data-id]");
  if(row) showLead(Number(row.dataset.id),page==="emails"?"email":"lead");
};
$("#prev").onclick = ()=>{cursor--;renderRows()};
$("#next").onclick = ()=>{cursor++;renderRows()};
["#tenant","#search","#status"].forEach(id=>$(id).addEventListener("input",()=>{cursor=0;renderRows()}));
$("#samples").onchange=e=>{
  samples=e.target.checked;
  localStorage.setItem("show-samples",samples?"yes":"no");
  cursor=0;render();
};

function reviewReason(row){
  const info=row.rebate, reasons=[];
  if(row.original_lead_id) reasons.push("Same "+info.matched_on.join(" and ")+" as #"+row.original_lead_id);
  if(info.outside_service_zips.length) reasons.push("Outside service area · "+row.payload.PostalAddress.PostalCode);
  return reasons.join(" · ");
}
function renderReviews(rows){
  const flagged=rows.filter(r=>r.rebate);
  const list=status=>flagged.filter(r=>r.rebate.status===status).map(r=>
    `<button class="tenant-row review-row" data-lead="${r.id}">
      ${avatar(r)}<div><strong>#${r.id} · ${esc(nameOf(r))}</strong>
      <small>${esc(r.tenant_name)} · ${stamp(r.received_at)}</small>
      <div class="reason">${esc(reviewReason(r))}</div></div>
      ${badge(r.email.status)}${icon("chevron")}</button>`).join("");
  const open=list("open"), reviewed=list("reviewed");
  $("#special").innerHTML=`<section class="card reviews">
      <div class="review-intro"><h3>Open reviews</h3>
      <p>Flag matching contacts at the same business within ${state.repeat_window_days || 45} days and ZIPs outside its service area.</p></div>
      ${open || `<div class="empty">${icon("shield")}<h3>No open reviews</h3>
        <p>Open a lead and choose Repeat lead to test a second submission with a new ID.</p>
        <a href="#leads">Go to Lead inbox</a></div>`}
    </section>${reviewed?`<section class="card reviews"><div class="review-intro"><h3>Reviewed</h3></div>${reviewed}</section>`:""}`;
}
$("#special").onclick=e=>{
  const t=e.target.closest("[data-account]");
  if(t){
    const account=t.dataset.account;
    history.pushState(null,"","#leads");
    navigate(); $("#tenant").value=account; renderRows();
  }
  const lead=e.target.closest("[data-lead]");
  if(lead) showLead(Number(lead.dataset.lead),page==="reviews"?"review":"lead");
};
function outreachDetails(row){
  const attempt=row.first_outreach_at;
  if(!attempt) return [["First attempt","No live attempt recorded"]];
  const accepted=row.email.accepted_at;
  const label=attempt===accepted?"First evidence":"First attempt";
  const timing=(attempt-row.received_at)<=86400?"within 24 hours":"after 24 hours";
  return [[label,stamp(attempt)+" · "+timing],["Accepted",accepted?stamp(accepted):"Unconfirmed"]];
}
function reviewDetails(row){
  const info=row.rebate;
  const prior=state.leads.find(r=>r.id===row.original_lead_id);
  const current=info.status==="open";
  const evidence=r=>fields([["Correlation ID",r.correlation_id],["Received",stamp(r.received_at)],
    ["Service",r.payload.Category],["Email status",mailLabels[r.email.status]],...outreachDetails(r)]);
  return `<div class="flag-panel"><strong>${esc(reviewReason(row))}</strong>
    <p>${prior?`Matched within ${info.window_days} days. No second introduction was queued. `:""}${info.outside_service_zips.length?`Service ZIPs at intake were ${esc(info.outside_service_zips.join(", "))}.`:""}</p></div>
    <h3>${esc(row.tenant_name)} · #${row.id}</h3>${evidence(row)}
    ${prior?`<h3>Earlier lead · #${prior.id}</h3>${evidence(prior)}
      <button class="text-action jump" data-original="${prior.id}">Open earlier lead ${icon("chevron")}</button>`:""}
    <h3>Credit review</h3>
    <p>${current?"Check both the job and the contact.":"Reviewed "+stamp(info.reviewed_at)+"."} This only updates your local records. No credit request goes to Angi.</p>
    <button id="review-action" class="secondary jump">${icon(current?"check":"refresh")}${current?"Mark reviewed":"Reopen review"}</button>`;
}

function showLead(id, view){
  if (!$detail.open || id!==opened) $("#receipt").hidden=true;
  opened=id; tab=view;
  drawDetail();
  if(!$detail.open) $detail.showModal();
  $(".detail-body").scrollTop=0;
}
function showReceipt({message,duplicate,repeat}){
  $("#receipt").textContent="HTTP 200 · "+(duplicate?"Retry · same job":repeat?"Repeat saved · no second email":"Lead saved")+"\n"+message;
  $("#receipt").hidden=false;
}
function fields(list){
  return "<dl>"+list.map(([label,value])=>`<dt>${label}</dt><dd>${esc(value)}</dd>`).join("")+"</dl>";
}
function drawDetail(){
  const row=state.leads.find(r=>r.id===opened);
  if(!row) return $detail.close();
  const p=row.payload, addr=p.PostalAddress, job=row.email;
  $("#job-number").textContent=`Job #${row.id} · ${state.sample_ids.includes(row.id)?"Sample lead":"Angi"}`;
  $("#person").innerHTML=avatar(row)+`<div><h2 id="detail-title">${esc(nameOf(row))}</h2><p>${esc(p.Email)}</p></div>`;
  $("#replays").textContent=`${row.duplicate_count} retr${row.duplicate_count===1?"y":"ies"}`;
  $("[data-tab=review]").hidden=!row.rebate;
  $("#repeat").disabled=!state.repeat_window_days;
  if(!row.rebate && tab==="review") tab="lead";
  $$("[data-tab]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.tab===tab)));
  let content;
  if(tab==="review"){
    content=reviewDetails(row);
  }else if(tab==="lead"){
    content = "<h3>Service request</h3>"+fields([
      ["Service",p.Category],["Urgency",p.Urgency],["Phone",p.PhoneNumber],
      ["Address",[addr.AddressFirstLine,addr.AddressSecondLine,addr.City,addr.State,addr.PostalCode].filter(Boolean).join(", ")]
    ])+`<h3>Customer notes</h3><p>${esc(p.Description)}</p><h3>Routing</h3>`+
    fields([["Tenant",row.tenant_name],["Angi account",row.angi_account_id],["Correlation ID",row.correlation_id],["Source",p.Source],["Received",stamp(row.received_at)]])+
    `<h3>Booking email</h3><button class="secondary" id="see-email">${icon("mail")}Email details ${badge(job.status)}</button>`;
  } else if(tab==="email" && job.status==="suppressed"){
    content=`<div class="setup-title">${badge(job.status)}<strong>No second introduction</strong></div>
      <p class="jump">The same business received a matching contact in the previous ${row.rebate.window_days} days. We saved this request separately and skipped the email.</p>
      <button class="text-action jump" data-original="${row.original_lead_id}">Open earlier lead #${row.original_lead_id} ${icon("chevron")}</button>`;
  } else if(tab==="email"){
    const tracking = [["Mode",job.mode],["Attempts",job.attempts]];
    if(row.first_outreach_at) tracking.push(...outreachDetails(row));
    else if(job.accepted_at) tracking.push(["Accepted",stamp(job.accepted_at)]);
    if(job.provider_id) tracking.push(["Message ID",job.provider_id]);
    if(job.next_attempt_at) tracking.push(["Next attempt",stamp(job.next_attempt_at)]);
    if(job.last_error_code) tracking.push(["Last error",job.last_error_code]);
    const label = ({preview:"Local preview only. No email was sent.",accepted:"The provider accepted this email. Inbox delivery is unconfirmed.",
      failed:"Sending stopped. Check the provider before retrying.",pending:"Queued for processing.",sending:"Submitting email…"})[job.status];
    content=`<div class="setup-title">${badge(job.status)}<p>${label}</p></div>
      <div class="message">${fields([["From",job.sender],["To",job.recipient],["Reply to",job.reply_to || job.sender]])}
      <h3>${esc(job.subject)}</h3><p>${esc(job.body)}</p></div>${fields(tracking)}`;
  }else{
    content=`<h3>Original Angi payload</h3><pre>${esc(JSON.stringify(p,null,2))}</pre>`;
  }
  if(row.rebate && ["lead","email"].includes(tab)){
    content=`<button id="see-review" class="flag-panel">${icon("shield")}<span>Credit review · ${esc(reviewReason(row))}</span>${icon("chevron")}</button>`+content;
  }
  $("#detail-body").innerHTML=content;
  if($("#see-email")) $("#see-email").onclick=()=>showLead(opened,"email");
  if($("#see-review")) $("#see-review").onclick=()=>showLead(opened,"review");
  if($("[data-original]")) $("[data-original]").onclick=()=>showLead(row.original_lead_id,"lead");
  if($("#review-action")) $("#review-action").onclick=async event=>{
    const action=row.rebate.status==="open"?"reviewed":"open";
    const button=event.currentTarget;
    button.disabled=true;
    try{
      const res=await api(`reviews/${row.id}/${action}`,{method:"POST"});
      if(!res.ok) throw Error();
      await refresh();
    }catch{button.textContent="Update failed. Try again."}
    finally{button.disabled=false}
  };
}
$$("[data-tab]").forEach(b=>b.onclick=()=>showLead(opened,b.dataset.tab));
$$("[data-close]").forEach(b=>b.onclick=()=>b.closest("dialog").close());
[$detail,$composer].forEach(el=>el.addEventListener("click",e=>{
  const r=el.getBoundingClientRect();
  if(e.target===el && (e.clientX<r.left || e.clientX>r.right || e.clientY<r.top || e.clientY>r.bottom)) el.close();
}));
function compose(source=null){
  const form=$("#compose"), p=source || state.fixture, preview=state.mode==="preview";
  $("#composer-title").textContent=source?"Repeat lead with a new ID":"Test an Angi lead";
  $("#test-tenant").innerHTML=state.tenants.map(t=>`<option value="${esc(t.angi_account_id)}">${esc(t.name)} · ${esc(t.angi_account_id)}</option>`).join("");
  form.reset();
  for(const input of form.querySelectorAll("[name]")){
    input.value=p.PostalAddress[input.name] ?? p[input.name] ?? "";
  }
  $("#test-tenant").value=source?p.ALAccountId:$("#tenant").value || p.ALAccountId;
  if(!$("#test-tenant").value) $("#test-tenant").selectedIndex=0;
  const id=crypto.randomUUID();
  form.elements.CorrelationId.value=id;
  const tag=id.slice(0,8);
  let help="Keep this phone and email to simulate a second submission. The request ID has changed.";
  if(!source){
    updateService();
    form.elements.FirstName.value="Jamie";
    form.elements.LastName.value="Rivera";
    form.elements.PhoneNumber.value=freshPhone();
    const gmail=state.gmail && /^[^@+<>\s]+@gmail\.com$/i.test(state.sender);
    form.elements.Email.value=preview?`jamie+${tag}@example.com`
      :gmail?state.sender.replace("@",`+angi-${tag}@`):"";
    help=gmail?"This +tag delivers to your own Gmail inbox. Each test gets a fresh tag and phone."
      :"A fresh phone and email keep this test separate from earlier leads.";
  }
  $("#contact-help").textContent=help;
  $("#mode-help").textContent=preview?"This uses the Angi webhook and saves a local preview.":"Live mode can send real email. Use an approved recipient.";
  $("#advanced").open=false;
  $("#form-error").hidden=true;
  updateHint();
  $composer.showModal();
  $(".form-body").scrollTop=0;
}
function serviceFor(account){
  return ({"123456":["House Cleaning","I need my apartment cleaned before moving out."],
    "789012":["Kitchen Sink Repair","The faucet in my kitchen is leaking."],
    "345678":["HVAC Maintenance","I would like an annual service appointment."]})[account];
}
function updateService(){
  const form=$("#compose"), category=serviceFor($("#test-tenant").value);
  if(category) [form.elements.Category.value,form.elements.Description.value]=category;
}
function possibleRepeat(){
  const data=$("#compose").elements;
  const phone=value=>value.replace(/\D/g,"").replace(/^1(?=\d{10}$)/,"");
  const email=value=>value.trim().toLowerCase();
  const normalized=phone(data.PhoneNumber.value);
  return state.leads.some(r=>r.angi_account_id===data.ALAccountId.value &&
    r.received_at >= Date.now()/1000-state.repeat_window_days*86400 &&
    (normalized && normalized===phone(r.payload.PhoneNumber) || email(data.Email.value)===email(r.payload.Email)));
}
function updateHint(){
  const repeat=possibleRepeat();
  $("#match-hint").hidden=!repeat;
  $("#match-hint").textContent="Recent match at this business. A new ID will save a separate lead for review and skip the intro.";
  $("#submit").textContent=repeat?"Submit for review":state.mode==="preview"?"Submit test lead":"Submit and send email";
}
$("#compose").oninput=updateHint;
$("#add").onclick=()=>compose();
$("#repeat").onclick=()=>{
  const p=state.leads.find(r=>r.id===opened)?.payload;
  if(p){$detail.close();compose(p)}
};
$("#test-tenant").onchange=()=>{updateService();updateHint()};
$("#compose").addEventListener("invalid",e=>{if(e.target.closest("details")) $("#advanced").open=true},true);
async function simulate(payload){
  const response=await api("simulate",{method:"POST",headers:{"Content-Type":"application/json","X-Confirm-Send":state.mode==="preview"?"no":"yes"},body:JSON.stringify(payload)});
  if(!response.ok){
    const problem=await response.json().catch(()=>({}));
    throw Error(problem.detail || "Could not reach the local webhook.");
  }
  const id=Number(response.headers.get("X-Lead-Id"));
  const duplicate=response.headers.get("X-Lead-Duplicate")==="true";
  const repeat=response.headers.get("X-Lead-Repeat")==="true";
  const message=await response.text();
  await refresh();
  return {id,duplicate,repeat,message};
}
$("#compose").onsubmit=async e=>{
  e.preventDefault();
  const data=Object.fromEntries(new FormData(e.target));
  if(state.mode!=="preview" && !confirm(possibleRepeat()
    ?"Likely repeat. If the server finds no match, it will email "+data.Email+". Continue?"
    :"Send a real booking email to "+data.Email+"?")) return;
  const address={};
  for(const key of Object.keys(state.fixture.PostalAddress)){
    address[key]=data[key]; delete data[key];
  }
  $("#submit").disabled=true;
  try{
    const result=await simulate({...data,PostalAddress:address});
    const {id}=result;
    $composer.close(); clearFilters();
    if(state.leads.some(r=>r.id===id)){
      showLead(id,"email");
      showReceipt(result);
    }else toast("Received job #"+id+". Refresh to see the record.");
  }catch(error){
    $("#form-error").textContent=error.message;
    $("#form-error").hidden=false;
    $("#form-error").scrollIntoView({block:"nearest"});
  }finally{$("#submit").disabled=false;}
};
$("#replay").onclick=async()=>{
  const row=state.leads.find(r=>r.id===opened);
  if(!row) return;
  if(state.mode!=="preview" && !confirm("Replay this stored request to verify duplicate handling?")) return;
  $("#replay").disabled=true;
  try{
    const result=await simulate(row.payload);
    if($detail.open && opened===result.id){
      showReceipt(result);
    }
  }catch(err){$("#job-number").textContent=err.message;}
  finally{$("#replay").disabled=false;}
};

async function refresh(manual=false){
  const serial=++requestId;
  try {
    const response=await api("dashboard",{signal:AbortSignal.timeout(7000)});
    if (!response.ok) throw Error();
    const data=await response.text();
    if(serial!==requestId) return;
    const previous=state;
    state=JSON.parse(data);
    if(previous && (previous.mode!==state.mode || previous.sender!==state.sender)){
      $composer.close();
      $detail.close();
      clearFilters();
    }
    $("#offline").hidden=true;
    $("#upgrade").hidden=!!state.repeat_window_days;
    $("#connection").classList.add("online");
    $("#link-text").textContent="Connected";
    $("#add").disabled=false;
    $("#clear-leads").disabled=!state.clear_snapshot;
    if(data!==last || manual){
      last=data;
      $("#sample-box").hidden=!state.sample_ids.length;
      $("#samples").checked=samples;
      $("#mode-name").textContent=state.mode==="preview"?"Preview mode":"Live · "+(state.gmail?"Gmail":state.mode);
      $("#mode-text").textContent=state.mode==="preview"?"Emails stay local":"Real email enabled";
      if(JSON.stringify(previous?.tenants)!==JSON.stringify(state.tenants)){
        $("#tenant").innerHTML='<option value="">All tenants</option>'+state.tenants.map(t=>`<option value="${esc(t.angi_account_id)}">${esc(t.name)}</option>`).join("");
      }
      const detailChanged = $detail.open && JSON.stringify(previous?.leads.find(r=>r.id===opened))!==JSON.stringify(state.leads.find(r=>r.id===opened));
      render();
      if(detailChanged) drawDetail();
    }
    if(manual) toast("Dashboard refreshed");
  }catch{
    if(serial!==requestId) return;
    $("#offline").hidden=false;
    $("#connection").classList.remove("online");
    $("#link-text").textContent="Disconnected";
    $("#add").disabled=true;
    $("#clear-leads").disabled=true;
  }
}
$("#reload").onclick=()=>refresh(true);
navigate();
refresh();
setInterval(()=>{if(!document.hidden) refresh()},2200);
setInterval(()=>{if(!document.hidden) findTunnel()},5000);
document.addEventListener("visibilitychange",()=>{if(!document.hidden) refresh()});
