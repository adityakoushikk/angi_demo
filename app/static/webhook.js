"use strict";

// Keep a sample stable while the dashboard polls for receipts and ngrok changes.
let activeEndpoint = "", example, exampleMode, sampleView = "json";
const localEndpoint = "http://127.0.0.1:8000/api/leads/angi";
function freshPhone() {
  const used = new Set(state.leads.map(r=>r.payload.PhoneNumber.replace(/\D/g,"").slice(-10)));
  const areas = ["317","303","505","720","212","415","206","312","617","702"];
  const start = Math.floor(Math.random()*1000);
  for(let i=0; i<1000; i++){
    const n = (start+i)%1000;
    const phone = areas[Math.floor(n/100)]+"55501"+String(n%100).padStart(2,"0");
    if(!used.has(phone)) return phone;
  }
  return "";
}
function freshExample(account) {
  const id = crypto.randomUUID();
  const live = state.mode!=="preview";
  return {...state.fixture, FirstName:"Jamie", LastName:"Rivera", PhoneNumber:freshPhone(),
    Email:live?"":"jamie+"+id.slice(0,8)+"@example.com", Source:"Angi Quote Request",
    CorrelationId:id, ALAccountId:account || state.tenants[0].angi_account_id};
}
function setSampleService(){
  const service = serviceFor(example.ALAccountId);
  if(service) [example.Category,example.Description]=service;
  example.PostalAddress = example.ALAccountId==="345678"
    ? {...state.fixture.PostalAddress,City:"Albuquerque",State:"NM",PostalCode:"87122"}
    : {...state.fixture.PostalAddress};
}

// Quote arbitrary JSON as a single shell argument. Keep credentials out of the
// clipboard, shell history and curl's process arguments, even in live mode.
const shellQuote = text => "'"+text.replaceAll("'","'\\''")+"'";
function sampleJSON(){
  const {ALAccountId,CorrelationId,FirstName,LastName,PhoneNumber,Email,...rest}=example;
  return JSON.stringify({ALAccountId,CorrelationId,FirstName,LastName,PhoneNumber,
    Email:Email || "your-inbox@example.com",...rest},null,2);
}
function sampleCurl(){
  const askEmail = !example.Email;
  let data = shellQuote(sampleJSON());
  if(askEmail) data = data.replace("your-inbox@example.com", "'\"$LEAD_EMAIL\"'");
  const lines = ["(", "  printf 'Webhook API key (hidden): '", "  IFS= read -rs ANGI_API_KEY || exit 1", "  printf '\\n'"];
  if(askEmail) lines.push("  printf 'Approved recipient email: '", "  IFS= read -r LEAD_EMAIL || exit 1");
  lines.push(
    "  printf 'X-API-KEY: %s\\n' \"$ANGI_API_KEY\" | \\",
    "  curl -sS -i -X POST "+shellQuote(activeEndpoint)+" \\",
    "    -H @- -H 'Content-Type: application/json' \\",
    "    --data-binary "+data,")"
  );
  return lines.join("\n");
}
function refreshExample(){
  if(page!=="webhook" || !$("#sample-code")) return;
  const valid = $("#sample-email").checkValidity();
  $("#copy-curl").disabled=!activeEndpoint || !valid;
  $("#copy-json").disabled=!valid;
  $("#copy-url").disabled=!activeEndpoint;
  const code=sampleView==="json" ? sampleJSON() : sampleCurl();
  if($("#sample-code").textContent!==code) $("#sample-code").textContent=code;
  $$("[data-sample]").forEach(b=>b.setAttribute("aria-pressed", String(b.dataset.sample===sampleView)));
  const received = state.leads.find(r=>r.angi_account_id===example.ALAccountId && r.correlation_id===example.CorrelationId);
  $("#response-code").textContent=`<success>job number ${received?.id ?? 42}</success>`;
  $("#response-title").textContent=received?"200 OK · Received":"200 OK · Example";
  const feedback = $("#sample-feedback");
  if(!valid){
    feedback.textContent="Enter a valid address or leave it blank to let curl ask for one.";
  }else if(received && example.Email && received.payload.Email!==example.Email){
    feedback.textContent="This ID was already used with another email. Choose New example for a fresh introduction.";
  }else if(received){
    feedback.innerHTML=`<button class="receipt-link" data-lead="${received.id}">${icon("check")}Received job #${received.id} · ${mailLabels[received.email.status]} · Retries ${received.duplicate_count} ${icon("chevron")}</button>`;
  }else if(!example.Email){
    feedback.textContent="Curl asks for an approved email. For raw JSON, replace your-inbox@example.com.";
  }else{
    feedback.textContent=state.mode==="preview"?"Previews stay on this computer.":"Live email goes to the address in the JSON. Use a consenting inbox.";
  }
}
async function findTunnel(){
  if(page!=="webhook" || !$("#endpoint")) return;
  let url;
  try{
    const res=await api("tunnel");
    if(res.ok) url=(await res.json()).url;
  }catch{url=null}
  if(page!=="webhook" || !$("#endpoint")) return;
  activeEndpoint=url || localEndpoint;
  if($("#endpoint").textContent!==activeEndpoint) $("#endpoint").textContent=activeEndpoint;
  $("#tunnel-note").textContent=url?"Public ngrok endpoint":"Local only";
  $("#tunnel-note").className="status "+(url?"accepted":"pending");
  $("#tunnel-instructions").hidden=!!url;
  refreshExample();
}
function renderSetup(){
  const live=state.mode!=="preview";
  const config=JSON.stringify([state.mode,state.tenants,state.repeat_window_days]);
  if(exampleMode===config && $("#webhook-panel")) return refreshExample();
  if(exampleMode!==config){
    exampleMode=config;
    example=freshExample();
    setSampleService();
  }
  activeEndpoint="";
  $("#special").innerHTML=`<div id="webhook-panel">
    <section class="card hook-connect">
      <div class="hook-title"><h3>Request details</h3><span id="tunnel-note" class="status">Checking endpoint…</span></div>
      <div class="hook-row"><span class="method">POST</span><code id="endpoint"></code>
        <button id="copy-url" class="secondary" disabled>${icon("copy")}Copy URL</button></div>
      <p id="tunnel-instructions" hidden>Other laptops can’t use localhost. In another terminal, run <code>ngrok http 8000 --inspect=false</code>. Keep the dashboard on port 8001 private.</p>
      <div class="hook-row hook-headers">
        <div><code>Content-Type: application/json</code><code>X-API-KEY: ••••••••••••</code></div>
        <button id="copy-key" class="secondary">${icon("copy")}Copy API key</button>
      </div>
    </section>
    <div class="hook-columns">
      <section class="card hook-example">
        <div class="hook-title"><h3>Sample request</h3><div class="sample-actions">
          <button class="text-action" id="new-id" title="Keep all the contact details for a repeat submission">New ID only</button>
          <button class="text-action" id="new-example" title="Generate a new contact and correlation ID">${icon("refresh")}New example</button>
        </div></div>
        <div class="fields">
          <label>Business · ALAccountId<select id="sample-account">${state.tenants.map(t=>
            `<option value="${esc(t.angi_account_id)}">${esc(t.name)} · ${esc(t.angi_account_id)}</option>`).join("")}</select></label>
          <label>Recipient · Email<input id="sample-email" type="email" autocomplete="off" placeholder="Ask in terminal" value="${esc(example.Email)}"></label>
        </div>
        <div id="sample-feedback" aria-live="polite"></div>
        <div class="hook-title code-actions">
          <div class="switch-code"><button data-sample="json">Sample JSON</button><button data-sample="curl">curl</button></div>
          <button class="secondary" id="copy-json">${icon("copy")}Copy JSON</button>
          <button class="primary" id="copy-curl" disabled>${icon("copy")}Copy curl</button>
        </div>
        <pre id="sample-code" tabindex="0" aria-label="Example request"></pre>
      </section>
      <div class="hook-aside">
        <section class="card">
          <div class="hook-title"><h3>Test from another laptop</h3></div>
          <div class="mode-note ${live?"live":""}">${icon(live?"alert":"eye")}${live?"Live email enabled":"Preview only"}</div>
          <ol>
            <li>Check for <strong>Public ngrok endpoint</strong>. The curl command includes that URL.</li>
            <li>Use <strong>Copy curl</strong> to share the command. Send the webhook key privately.</li>
            <li>Paste into Bash or Zsh and press Enter. Paste the key at the hidden prompt. ${live?"Use an approved inbox for the recipient.":"No email leaves the host."}</li>
          </ol>
          <div class="success-example"><strong id="response-title"></strong><code id="response-code"></code></div>
          <p>Search for the returned number in <a href="#leads">Lead inbox</a> to check the email.</p>
        </section>
        <section class="card hook-cases">
          <h3>Try another request</h3>
          <p><b>Same JSON</b> · Get the same number and no extra email.</p>
          <p><b>New ID only</b> · A matching phone or email at this business within ${state.repeat_window_days || 45} days opens a review and skips the intro.</p>
          <p><b>New contact</b> · Use a fresh ID, phone and email for a new intro.</p>
          <details><summary>Accounts and error codes</summary>
            ${state.tenants.map(t=>`<p><code>${esc(t.angi_account_id)}</code> · ${esc(t.name)}${t.service_zips?.length?" · ZIPs "+esc(t.service_zips.join(", ")):""}</p>`).join("")}
            <p>Keep IDs as strings. <code>ALAccountId</code> routes to a business. <code>CorrelationId</code> identifies a submission.</p>
            <p><b>401</b> Missing or invalid key<br><b>409</b> Same IDs with changed data<br><b>415</b> Wrong content type<br><b>422</b> Unknown account or invalid fields</p>
          </details>
        </section>
      </div>
    </div>
  </div>`;
  $("#sample-account").value=example.ALAccountId;
  $("#sample-account").onchange=e=>{
    example.ALAccountId=e.target.value;
    setSampleService();
    refreshExample();
  };
  $("#sample-email").oninput=e=>{example.Email=e.target.value.trim();refreshExample()};
  $("#new-id").onclick=()=>{
    example.CorrelationId=crypto.randomUUID();
    refreshExample();
    toast("New correlation ID. Same contact.");
  };
  $("#new-example").onclick=()=>{
    example=freshExample(example.ALAccountId);
    setSampleService();
    $("#sample-email").value=example.Email;
    refreshExample();
    toast("Fresh phone and request ID generated");
  };
  $$("[data-sample]").forEach(b=>b.onclick=()=>{sampleView=b.dataset.sample;refreshExample()});
  for(const [id, value, name] of [
    ["copy-url",()=>activeEndpoint,"Endpoint URL"], ["copy-json",sampleJSON,"JSON"], ["copy-curl",sampleCurl,"curl command"]
  ]){
    $("#"+id).onclick=async()=>{
      try{await navigator.clipboard.writeText(value());toast(name+" copied")}
      catch{toast("Clipboard unavailable. Select the example and copy it manually.")}
    };
  }
  $("#copy-key").onclick=async()=>{
    try{
      const res=await api("key");
      if(!res.ok) throw Error();
      await navigator.clipboard.writeText(await res.text());
      toast("Webhook key copied. Share it privately.");
    }catch{toast("Clipboard unavailable. Use ANGI_API_KEY from your local .env.")}
  };
  refreshExample();
  findTunnel();
}
