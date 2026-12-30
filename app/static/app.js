"use strict";

const $ = sel => document.querySelector(sel);
const $$ = sel => [...document.querySelectorAll(sel)];
const symbols = {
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
  webhook:["Angi webhook","Connect the public intake endpoint and test a request."],
};
const mailLabels = {pending:"Pending",sending:"Sending",accepted:"Accepted",preview:"Preview",failed:"Failed"};
const mailIcons = {pending:"clock",sending:"refresh",accepted:"check",preview:"eye",failed:"alert"};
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
  $("#add").hidden = !table;
  $("#special").hidden = table;
  $("#search").placeholder = page==="emails" ? "Search messages…" : "Search leads…";
  $("#search").value = $("#tenant").value = $("#status").value = "";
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
  if (page==="webhook") return renderSetup();
  if (page==="tenants") {
    $("#special").innerHTML = `<section class="card">${state.tenants.map((t,i)=>{
      const count = rows.filter(r=>r.tenant_id===t.id).length;
      return `<button class="tenant-row" data-account="${esc(t.angi_account_id)}">
        <span class="tenant-icon ${["mint","blue","purple"][i%3]}">${icon("building")}</span>
        <div><strong>${esc(t.name)}</strong><small>Angi account · ${esc(t.angi_account_id)}</small></div>
        <span>${count} lead${count===1?"":"s"}</span>${icon("chevron")}</button>`;
    }).join("")}</section>`;
    return;
  }
  const preview = state.mode==="preview";
  const tally = s => rows.filter(r=>r.email.status===s).length;
  const stats = [
    ["mint","users","Total leads",rows.length],
    ["blue","mail",preview?"Email previews":"Emails accepted",tally(preview?"preview":"accepted")],
    ["purple","shield","Duplicates blocked",rows.reduce((n,r)=>n+r.duplicate_count,0)],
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
    $("#empty-action").onclick = filtering ? clearFilters : compose;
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
        <span class="tenant-cell">${esc(r.tenant_name)}</span>${badge(job.status)}
        <span class="when">${when(r.received_at)}</span>${icon("chevron")}</button>`;
    }).join("");
  $("#sort").onclick=()=>{older=!older; cursor=0;renderRows();};
}
function clearFilters(){
  $("#search").value=$("#tenant").value=$("#status").value="";
  cursor=0; older=false; renderRows();
}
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

let activeEndpoint = "";
async function findTunnel(){
  if (page !== "webhook" || !$("#endpoint")) return;
  let url;
  try {
    const response = await api("tunnel");
    url = (await response.json()).url;
  } catch {url = null}
  if (page !== "webhook" || !$("#endpoint")) return;
  activeEndpoint = url || "http://127.0.0.1:8000/api/leads/angi";
  $("#endpoint").textContent=activeEndpoint;
  $("#tunnel-note").textContent=url?"Public ngrok endpoint":"Local endpoint";
  $("#tunnel-instructions").hidden=!!url;
  $("#command").textContent="./post.sh"+(url?" --ngrok":"")+(state.mode==="preview"?"":" --file your-approved-test-lead.json");
}
function renderSetup(){
  $("#special").innerHTML=`<section class="card setup">
    <h3 id="tunnel-note">Checking endpoint…</h3>
    <div class="setup-title"><span class="status accepted">POST</span><code id="endpoint"></code></div>
    <button id="copy-url" class="secondary">${icon("copy")}Copy URL</button>
    <button id="copy-key" class="secondary">${icon("copy")}Copy API key</button>
    <p>Send JSON with the <code>X-API-KEY</code> header. Share the key privately with your tester.</p>
    <div id="tunnel-instructions" hidden><pre>ngrok http 8000 --inspect=false</pre>
    <p>Run this in a second terminal to get a public link. Only tunnel port 8000.</p></div>
    </section>
    <section class="card setup"><h3>Send a sample request</h3>
    <p>Run this from the project folder. Repeat the command to check duplicate handling.</p>
    <pre id="command"></pre>
    <button id="copy-command" class="secondary">${icon("copy")}Copy command</button></section>
    <section class="card setup"><h3>Outgoing email</h3><p>${state.mode==="preview"
      ?'Preview mode saves messages locally. To switch to Gmail, create a <a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener noreferrer">Google App Password</a> and run the following command from the project folder.<br><code>./run.sh --gmail --tunnel</code>'
      :"Live sending via "+(state.gmail?"Gmail":esc(state.mode))+" from "+esc(state.sender)+". Use Test lead to send to an approved inbox."}</p></section>`;
  findTunnel();
}
$("#special").onclick=async e=>{
  const t=e.target.closest("[data-account]");
  if(t){
    const account=t.dataset.account;
    history.pushState(null,"","#leads");
    navigate(); $("#tenant").value=account; renderRows();
    return;
  }
  const b=e.target.closest("button");
  if(!b) return;
  try{
    if(b.id==="copy-key"){
      const res=await api("key");
      if(!res.ok) throw Error();
      await navigator.clipboard.writeText(await res.text()); toast("API key copied");
    } else if (b.id==="copy-url") {
      await navigator.clipboard.writeText(activeEndpoint); toast("Endpoint URL copied");
    } else {
      await navigator.clipboard.writeText($("#command").textContent); toast("Command copied");
    }
  }catch{toast("Clipboard unavailable. Use your local .env file for the key.")}
};

function showLead(id, view){
  if (!$detail.open || id!==opened) $("#receipt").hidden=true;
  opened=id; tab=view;
  drawDetail();
  if(!$detail.open) $detail.showModal();
  $(".detail-body").scrollTop=0;
}
function showReceipt({message,duplicate}){
  $("#receipt").textContent="HTTP 200 · "+(duplicate?"Duplicate blocked":"Lead saved")+"\n"+message;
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
  $("#replays").textContent=`${row.duplicate_count} duplicate${row.duplicate_count===1?"":"s"} blocked`;
  $$("[data-tab]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.tab===tab)));
  let content;
  if(tab==="lead"){
    content = "<h3>Service request</h3>"+fields([
      ["Service",p.Category],["Urgency",p.Urgency],["Phone",p.PhoneNumber],
      ["Address",[addr.AddressFirstLine,addr.AddressSecondLine,addr.City,addr.State,addr.PostalCode].filter(Boolean).join(", ")]
    ])+`<h3>Customer notes</h3><p>${esc(p.Description)}</p><h3>Routing</h3>`+
    fields([["Tenant",row.tenant_name],["Angi account",row.angi_account_id],["Correlation ID",row.correlation_id],["Source",p.Source],["Received",stamp(row.received_at)]])+
    `<h3>Booking email</h3><button class="secondary" id="see-email">${icon("mail")}View email ${badge(job.status)}</button>`;
  } else if(tab==="email"){
    const tracking = [["Mode",job.mode],["Attempts",job.attempts]];
    if(job.accepted_at) tracking.push(["Accepted",stamp(job.accepted_at)]);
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
  $("#detail-body").innerHTML=content;
  if($("#see-email")) $("#see-email").onclick=()=>showLead(opened,"email");
}
$$("[data-tab]").forEach(b=>b.onclick=()=>showLead(opened,b.dataset.tab));
$$("[data-close]").forEach(b=>b.onclick=()=>b.closest("dialog").close());
[$detail,$composer].forEach(el=>el.addEventListener("click",e=>{
  const r=el.getBoundingClientRect();
  if(e.target===el && (e.clientX<r.left || e.clientX>r.right || e.clientY<r.top || e.clientY>r.bottom)) el.close();
}));
function compose(){
  const form=$("#compose"), p=state.fixture, preview=state.mode==="preview";
  $("#test-tenant").innerHTML=state.tenants.map(t=>`<option value="${esc(t.angi_account_id)}">${esc(t.name)} · ${esc(t.angi_account_id)}</option>`).join("");
  for(const [key,value] of Object.entries({...p,...p.PostalAddress})){
    if(form.elements.namedItem(key)) form.elements.namedItem(key).value=value;
  }
  $("#test-tenant").value=$("#tenant").value || p.ALAccountId;
  if(!$("#test-tenant").value) $("#test-tenant").selectedIndex=0;
  updateService();
  form.elements.CorrelationId.value=crypto.randomUUID();
  if(!preview) form.elements.Email.value=state.gmail && !state.sender.includes("<") ? state.sender : "";
  $("#mode-help").textContent=preview?"This runs the Angi webhook and saves a local email preview.":"Live mode sends a real email. Use an approved test recipient.";
  $("#submit").textContent=preview?"Submit test lead":"Submit and send email";
  $("#advanced").open=false;
  $("#form-error").hidden=true;
  $composer.showModal();
  $(".form-body").scrollTop=0;
}
function updateService(){
  const form=$("#compose");
  const category={"123456":["House Cleaning","I'd like to schedule a recurring house cleaning."],
    "789012":["Plumbing Repair","The faucet in my kitchen is leaking."],
    "345678":["HVAC Maintenance","I would like an annual service appointment."]}[$("#test-tenant").value];
  if(category) [form.elements.Category.value,form.elements.Description.value]=category;
}
$("#add").onclick=compose;
$("#test-tenant").onchange=updateService;
$("#compose").addEventListener("invalid",e=>{if(e.target.closest("details")) $("#advanced").open=true},true);
async function simulate(payload){
  const response=await api("simulate",{method:"POST",headers:{"Content-Type":"application/json","X-Confirm-Send":state.mode==="preview"?"no":"yes"},body:JSON.stringify(payload)});
  if(!response.ok){
    const problem=await response.json().catch(()=>({}));
    throw Error(problem.detail || "Could not reach the local webhook.");
  }
  const id=Number(response.headers.get("X-Lead-Id"));
  const duplicate=response.headers.get("X-Lead-Duplicate")==="true";
  const message=await response.text();
  await refresh();
  return {id,duplicate,message};
}
$("#compose").onsubmit=async e=>{
  e.preventDefault();
  const data=Object.fromEntries(new FormData(e.target));
  if(state.mode!=="preview" && !confirm("Send a real booking email to "+data.Email+"?")) return;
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
    $("#connection").classList.add("online");
    $("#link-text").textContent="Connected";
    $("#add").disabled=false;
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
  }
}
$("#reload").onclick=()=>refresh(true);
navigate();
refresh();
setInterval(()=>{if(!document.hidden) refresh()},2200);
setInterval(()=>{if(!document.hidden) findTunnel()},5000);
document.addEventListener("visibilitychange",()=>{if(!document.hidden) refresh()});
