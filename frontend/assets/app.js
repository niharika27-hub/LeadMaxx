const byId = id => document.getElementById(id);
const view = byId("view");
const notice = byId("notice");
const channels = {meta:"Meta Ads",google:"Google Ads",linkedin:"LinkedIn Ads",website:"Website forms",offline:"Offline events"};
const roleNames = {cro:"Chief Revenue Officer",ops:"Marketing Ops",rep:"Sales Rep"};
const tabs = {
  overview:["▦","Revenue overview"], leads:["◎","Unified leads"], imports:["⇧","Data imports"],
  planner:["↗","Investment planner"], sales:["♙","Sales team"], actions:["⇆","CRM & learning"],
};
const roleTabs = {cro:["overview","leads","planner","sales","actions"],ops:["overview","leads","imports","sales"],rep:["leads"]};
let role;
let activeView;
let navigationVersion = 0;
let leadCursor = 0;
let leadSource = "";
const reportFilters = {model:"linear",group_by:"channel",period:"all",metric:"won_revenue"};
const money = new Intl.NumberFormat("en-IN",{style:"currency",currency:"INR",maximumFractionDigits:0});
const rupees = minor => minor == null ? "N/A" : money.format(minor/100);
const integer = n => new Intl.NumberFormat("en-IN").format(n);
const enc = text => String(text ?? "").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);

async function api(path, opts = {}) {
  const options = {...opts};
  if (options.body && !(options.body instanceof FormData)) {
    options.headers = {"Content-Type":"application/json",...options.headers};
    options.body = JSON.stringify(options.body);
  }
  const response = await fetch("/v1" + path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check the supplied values and try again.");
  return data;
}
function alertText(message, error=false) {
  notice.textContent=message;
  notice.className=error ? "notice error" : "notice";
  notice.hidden=false;
}
async function action(button, callback) {
  button.disabled=true;
  notice.hidden=true;
  try { await callback(); }
  catch (error) { alertText(error.message,true); }
  finally { button.disabled=false; }
}
function intro(title, description) {
  return `<div class="intro"><h1>${enc(title)}</h1><p>${enc(description)}</p></div>`;
}
function select(name, entries, selected) {
  return `<select name="${enc(name)}">${Object.entries(entries).map(([key,label])=>
    `<option value="${enc(key)}"${key===selected?" selected":""}>${enc(label)}</option>`).join("")}</select>`;
}
function table(headings, rows) {
  if (!rows.length) return '<p class="muted">No records match this view.</p>';
  return `<div class="table-wrap"><table><thead><tr>${headings.map(h=>`<th>${enc(h)}</th>`).join("")}</tr></thead><tbody>${rows.map(row=>
    `<tr>${row.map(item=>`<td>${item}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
function panel(title, content) {
  return `<section class="panel"><h2>${enc(title)}</h2>${content}</section>`;
}
function showApp(nextRole) {
  role=nextRole;
  byId("login").classList.add("hidden");
  byId("app").classList.remove("hidden");
  byId("role-label").textContent=roleNames[role];
  byId("navigation").innerHTML=roleTabs[role].map(key=>`<button class="nav-link" data-view="${key}"><span aria-hidden="true">${tabs[key][0]}</span>${tabs[key][1]}</button>`).join("");
  byId("navigation").onclick=event=>{
    const button=event.target.closest("[data-view]");
    if(button) navigate(button.dataset.view);
  };
  navigate(roleTabs[role][0]);
}
async function navigate(key) {
  const revision=++navigationVersion;
  activeView=key;
  notice.hidden=true;
  byId("breadcrumb").textContent="Workspace / "+tabs[key][1];
  document.querySelectorAll("[data-view]").forEach(button=>{
    const active=button.dataset.view===key;
    button.classList.toggle("active",active);
    button.setAttribute("aria-current",active?"page":"false");
  });
  view.innerHTML='<p class="loading">Loading…</p>';
  try {
    const result=await renderers[key]();
    if(revision!==navigationVersion) return;
    view.innerHTML=result.html;
    result.bind?.();
  } catch(error) {
    if(revision===navigationVersion) view.innerHTML=`<p class="error">${enc(error.message)}</p>`;
  }
}
const labels = {
  model:{linear:"Linear multi-touch",first:"First touch",last:"Last touch"},
  group_by:{channel:"Channel",campaign:"Campaign",industry:"Industry",channel_type:"ATL / BTL / TTL"},
  period:{all:"All time",last_quarter:"Last completed quarter",last_90_days:"Last 90 days"},
  metric:{won_revenue:"Won revenue",cost_per_qualified_lead:"Cost per qualified lead",cost_per_lead:"Cost per lead",leads:"Lead count",pipeline:"Open pipeline"},
};
function bars(report) {
  const format=report.unit==="count"?integer:rupees;
  const top=Math.max(1,...report.rows.map(row=>row.value||0));
  return `<div class="chart" aria-label="${enc(labels.metric[report.metric])}">${report.rows.slice(0,10).map(row=>
    `<div class="bar-row"><span>${enc(row.label)}</span><div class="track"><div class="bar" style="width:${Math.max(0,(row.value||0)/top*100)}%"></div></div><strong>${row.value==null?"N/A":format(row.value)}</strong></div>`).join("")}</div>`;
}
function reportBody(data) {
  const sums=data.rows.reduce((totals,row)=>({
    spend:totals.spend+row.spend_minor,won:totals.won+row.won_minor,
    pipeline:totals.pipeline+row.pipeline_minor,leads:totals.leads+row.leads,
  }),{spend:0,won:0,pipeline:0,leads:0});
  return `<div class="grid">${[["Attributed won revenue",rupees(sums.won)],["Marketing spend",rupees(sums.spend)],
    ["Open pipeline",rupees(sums.pipeline)],["Acquired leads",integer(sums.leads)]].map(([label,value])=>
      `<article class="stat"><span>${label}</span><strong>${value}</strong></article>`).join("")}</div>
    <section class="panel"><div class="section-meta"><h2>${enc(labels.metric[data.metric])}</h2><span class="pill">${enc(labels.model[data.model])} · ${enc(labels.period[data.period])}</span></div>
    ${data.rows.length?bars(data):'<p class="muted">No results in this period.</p>'}</section>
    ${panel("Attribution breakdown",table(["Group","Spend","Acquired leads","Qualified","Won revenue","Cost / good lead","ROAS"],
    data.rows.map(r=>[enc(r.label),rupees(r.spend_minor),integer(r.leads),integer(r.qualified),rupees(r.won_minor),rupees(r.cost_per_qualified_lead_minor),r.roas==null?"N/A":r.roas+"×"]))+
    '<p class="muted">Revenue is credited by deal close date. Lead counts use first-touch date. Open pipeline is shown separately.</p>')}`;
}
async function overview() {
  const [data,insights]=await Promise.all([api("/reports/attribution?"+new URLSearchParams(reportFilters)),api("/insights")]);
  const controls=Object.entries(labels).map(([key,values])=>`<label>${({model:"Attribution",group_by:"Group by",period:"Period",metric:"Metric"})[key]}
    ${select(key,values,reportFilters[key])}</label>`).join("");
  const prompt=role==="cro"?`<form id="prompt-form" class="panel prompt"><h2>Ask a revenue question</h2>
    <div class="fields"><input aria-label="Revenue question" name="prompt" required maxlength="240" placeholder="Show cost per good lead by industry for last quarter">
    <button type="submit" class="primary">Generate dashboard</button></div></form>`:"";
  return {html:intro("Revenue overview","Campaign spend, pipeline and won revenue across Aster Industrial.")+prompt+
    `<form id="report-filters" class="panel fields">${controls}<button class="secondary">Apply filters</button></form>
    <div id="report-result">${reportBody(data)}</div>`+
    panel("Ranked insights",insights.rows.length?insights.rows.map(i=>`<div class="insight"><strong>${enc(i.title)}</strong>
    <span class="muted">${rupees(i.exposure_minor)} exposure · ${i.sample_size} leads · ${enc(i.basis)}</span></div>`).join(""):
    '<p class="muted">No flagged channels in the last completed quarter.</p>'),
    bind(){
      byId("report-filters").onsubmit=event=>{
        event.preventDefault();
        Object.assign(reportFilters,Object.fromEntries(new FormData(event.currentTarget)));
        navigate("overview");
      };
      const form=byId("prompt-form");
      if(form) form.onsubmit=event=>{
        event.preventDefault();
        const text=new FormData(form).get("prompt");
        action(form.querySelector("button"),async()=>{
          const result=await api("/reports/prompt",{method:"POST",body:{prompt:text}});
          if(activeView!=="overview") return;
          Object.keys(reportFilters).forEach(key=>{reportFilters[key]=result[key];byId("report-filters").elements[key].value=result[key];});
          byId("report-result").innerHTML=reportBody(result);
          alertText("Dashboard generated from your question.");
        });
      };
    }};
}
async function leads() {
  const query=new URLSearchParams({cursor:leadCursor,limit:15});
  if(leadSource) query.set("source",leadSource);
  const data=await api("/leads?"+query);
  const url="/v1/leads.csv"+(leadSource?"?source="+encodeURIComponent(leadSource):"");
  const listing=table(["Lead","Company","Stage","Source","Score","Journey"],data.rows.map(l=>[
    `<strong>${enc(l.name)}</strong><br><small class="muted">${enc(l.email)}</small>`,enc(l.company),
    `<span class="pill">${enc(l.stage||"Unknown")}</span>`,enc(channels[l.acquisition_source]),
    `<span class="pill ${l.score.qualified?"":"review"}">${l.score.value} · ${enc(l.score.label)}</span>`,
    `<button class="chip-button" data-lead="${l.id}">${l.touches.length} touches</button>`]));
  return {html:intro("Unified leads","One contact record with all recorded campaign interactions.")+
    `<div class="split"><section class="panel"><div class="section-meta"><h2>Lead directory</h2>
      <a class="secondary" href="${url}">Download CSV</a></div><form id="lead-filter" class="fields">
      <label>Source${select("source",{"":"All sources",...channels},leadSource)}</label><button class="secondary">Filter</button></form>
      ${listing}<div class="row-actions">${leadCursor?'<button id="lead-start" class="secondary">First page</button>':""}
      ${data.next_cursor?'<button id="lead-next" class="secondary">Next page</button>':""}</div></section>
      <section class="panel" id="journey"><h2>Lead journey</h2><p class="muted">Select a lead to view touches and score reasons.</p></section></div>`,
    bind(){
      byId("lead-filter").onsubmit=event=>{event.preventDefault();leadSource=new FormData(event.currentTarget).get("source");leadCursor=0;navigate("leads");};
      if(byId("lead-next")) byId("lead-next").onclick=()=>{leadCursor=data.next_cursor;navigate("leads");};
      if(byId("lead-start")) byId("lead-start").onclick=()=>{leadCursor=0;navigate("leads");};
      view.querySelectorAll("[data-lead]").forEach(button=>button.onclick=()=>{
        const lead=data.rows.find(item=>item.id===Number(button.dataset.lead));
        byId("journey").innerHTML=`<h2>${enc(lead.name)}</h2><p class="muted">${enc(lead.company)} · ${enc(lead.industry)} · ${enc(lead.job_role||"Role unknown")}</p>
          <h3>${lead.score.value}/100 · ${enc(lead.score.label)}</h3><p class="muted">Feature coverage ${Math.round(lead.score.coverage*100)}%</p>
          ${table(["Reason","Points"],Object.entries(lead.score.reasons).map(([name,points])=>[enc(name),points]))}
          <ol class="timeline">${lead.touches.map(t=>`<li><strong>${enc(channels[t.source])}</strong> · ${enc(t.stage)} · ${enc(t.channel_type)}<br><span class="muted">${enc(new Date(t.occurred_at).toLocaleDateString("en-IN",{timeZone:"Asia/Kolkata"}))} · ${enc(t.campaign)}</span></li>`).join("")}</ol>
          ${lead.score.qualified&&["cro","rep"].includes(role)?'<button id="queue-push" class="primary">Request CRM push</button>':""}`;
        const push=byId("queue-push");
        if(push) push.onclick=()=>action(push, async()=>{
          const req=await api("/crm/push-requests",{method:"POST",body:{lead_id:lead.id,idempotency_key:"leadmaxx-"+lead.id}});
          alertText(`CRM request #${req.id} · ${req.status}.`);
        });
      });
    }};
}
async function imports() {
  const sources=await api("/sources");
  return {html:intro("Data imports","Preview and import lead events or campaign spend from a spreadsheet.")+
    `<section class="panel"><h2>Upload a workbook</h2><form id="upload" class="fields">
    <label>Source${select("source",{mixed:"Use source column",...channels},"mixed")}</label>
    <label>Dataset${select("kind",{leads:"Leads & events",spend:"Campaign spend"},"leads")}</label>
    <label>File<input name="file" type="file" accept=".xlsx,.csv" required></label>
    <button class="secondary" name="mode" value="preview">Preview</button><button class="primary" name="mode" value="commit">Import</button>
    </form><div id="import-results"></div><div class="row-actions"><a href="/samples/demo-leads.csv">Sample leads</a><a href="/samples/offline-spend.xlsx">Sample offline spend workbook</a></div></section>`+
    panel("Connected sources",table(["Source","Mode","Touches","Last file import"],sources.rows.map(r=>
    [enc(r.label),'<span class="pill">Sample file</span>',r.touches,enc(r.last_import_at?new Date(r.last_import_at).toLocaleString("en-IN",{timeZone:"Asia/Kolkata"}):"Seed only")]))),
    bind(){
      const form=byId("upload");
      form.onsubmit=event=>{
        event.preventDefault();
        const button=event.submitter;
        action(button,async()=>{
          const values=new FormData(form);
          const body=new FormData();
          body.append("file",values.get("file"));
          const query=new URLSearchParams({source:values.get("source"),kind:values.get("kind"),preview:button.value==="preview"});
          const data=await api("/imports?"+query,{method:"POST",body});
          if(activeView!=="imports") return;
          byId("import-results").innerHTML=`<p><strong>${data.preview?"Preview":"Imported"}:</strong> ${data.accepted} accepted · ${data.duplicates} duplicates · ${data.rejected} rejected</p>
          ${data.errors.length?table(["Row","Issue"],data.errors.slice(0,30).map(r=>[r.row,enc(r.error)])):""}`;
        });
      };
    }};
}
async function planner() {
  const recovery=await api("/reports/recovery");
  return {html:intro("Investment planner","Compare additional spend and see when campaign cohorts recover booked revenue.")+
    `<div class="split"><section class="panel"><h2>What-if scenario</h2><form id="scenario" class="fields">
    <label>Channel${select("channel",channels,"linkedin")}</label><label>Additional spend (INR)<input name="amount" type="number" min="0" max="20000000" value="1000000" required></label>
    <button class="primary">Run scenario</button></form><div id="scenario-out"></div></section>
    <section class="panel"><h2>Budget recommendation</h2><form id="budget" class="fields">
    <label>Quarter budget (INR)<input name="amount" type="number" min="1" max="20000000" value="1000000" required></label>
    <button class="primary">Allocate</button></form><div id="budget-out"></div></section></div>`+
    panel("Booked-revenue recovery",table(["Spend month","Spend","Matched won revenue","Recovery age"],recovery.rows.map(row=>
    [row.month,rupees(row.spend_minor),rupees(row.won_minor),row.recovered_month==null?"Not yet recovered":`Month ${row.recovered_month}`]))+
    `<p class="muted">${rupees(recovery.unmatched_minor)} was unattributed or had no matching spend cohort. Month 0 is the spend month.</p>`),
    bind(){
      for(const id of ["scenario","budget"]){
        const form=byId(id);
        form.onsubmit=event=>{
          event.preventDefault();
          const values=new FormData(form);
          action(form.querySelector("button"),async()=>{
            const amount=Number(values.get("amount"));
            const isScenario=id==="scenario";
            const data=await api(isScenario?"/planner/what-if":"/planner/budget",{method:"POST",body:isScenario?
              {channel:values.get("channel"),additional_inr:amount}:{budget_inr:amount}});
            if(activeView!=="planner") return;
            byId(id+"-out").innerHTML=isScenario?table(["Scenario","Leads","Deals","Revenue","Recovery"],data.scenarios.map(r=>
              [enc(r.name),r.leads,r.deals,rupees(r.revenue_minor),r.recovery_month==null?"N/A":`${r.recovery_month} mo`]))+
              `<p class="muted">${enc(data.assumption)}</p>`:table(["Channel","Current","Proposed","Revenue change"],data.rows.map(r=>
              [enc(channels[r.source]),rupees(r.current_inr*100),rupees(r.proposed_inr*100),rupees(r.revenue_change_minor)]));
          });
        };
      }
    }};
}
async function sales() {
  const data=await api("/sales/scoreboard");
  return {html:intro("Sales team","Compare owned deal results and reported activity for human and AI sellers.")+
    panel("Scoreboard",table(["Actor","Meetings","Open pipeline","Won revenue","Cost per meeting"],
    data.rows.map(r=>[enc(r.actor),r.reported_meetings,rupees(r.pipeline_minor),rupees(r.won_minor),rupees(r.cost_per_meeting_minor)]))+
    `<p class="muted">${enc(data.basis)}</p>`)};
}
async function actions() {
  const data=await api("/crm/push-requests");
  return {html:intro("CRM & learning","Approve qualified lead pushes, sync CRM outcomes, and review learned evidence.")+
  `<section class="panel"><div class="section-meta"><h2>HubSpot push queue</h2><span class="pill">${enc(data.mode)}</span></div>
  ${table(["Request","Lead","Status","Remote ID","Action"],data.rows.map(r=>[r.id,r.lead_id,enc(r.status),enc(r.remote_id||"—"),
    r.status==="pushed"?"Sent":`<button data-approval="${r.id}" class="secondary">Approve HubSpot push</button>`]))}
  <button class="secondary" id="sync-crm">Sync mapped outcome</button></section>
  <section class="panel"><h2>Outcome learning</h2><p class="muted">Generate a versioned skill candidate from closed-deal evidence.</p>
  <button id="learn" class="primary">Generate skill candidate</button> <button id="show-skill" class="secondary">Show latest</button><div id="skill"></div></section>`,
    bind(){
      view.querySelectorAll("[data-approval]").forEach(button=>button.onclick=()=>action(button,async()=>{
        const result=await api(`/crm/push-requests/${button.dataset.approval}/approve`,{method:"POST"});
        await navigate("actions");
        alertText(`HubSpot contact ${result.remote_id} confirmed.`);
      }));
      byId("sync-crm").onclick=event=>action(event.currentTarget,async()=>{
        const result=await api("/crm/sync",{method:"POST"});
        alertText(result.reason||`CRM outcome ${result.status}: ${result.stage}.`);
      });
      for(const id of ["learn","show-skill"]){
        byId(id).onclick=event=>action(event.currentTarget,async()=>{
          const result=await api(id==="learn"?"/learning/runs":"/learning/skills",id==="learn"?{method:"POST"}:{});
          if(activeView==="actions") byId("skill").innerHTML=`<p><strong>Version ${result.id}</strong> · ${enc(result.status)}</p><pre>${enc(result.skill)}</pre>`;
        });
      }
    }};
}
const renderers={overview,leads,imports,planner,sales,actions};
byId("login-form").onsubmit=async event=>{
  event.preventDefault();
  const form=event.currentTarget;
  const button=form.querySelector("button");
  button.disabled=true;
  byId("login-error").textContent="";
  try{
    const result=await api("/session",{method:"POST",body:Object.fromEntries(new FormData(form))});
    form.reset();
    showApp(result.role);
  }catch(error){byId("login-error").textContent=error.message;}
  finally{button.disabled=false;}
};
byId("logout").onclick=async()=>{
  await api("/session",{method:"DELETE"});
  location.reload();
};
api("/session").then(data=>{if(roleTabs[data.role]) showApp(data.role);}).catch(()=>{});
