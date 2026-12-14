/* Shared compact, accessible market governance / P&L UI helpers. */
const $=id=>document.getElementById(id);
const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt=(n,d=2)=>typeof n==="number"&&Number.isFinite(n)?n.toLocaleString("en-US",{minimumFractionDigits:d,maximumFractionDigits:d}):"—";
const cell=v=>typeof v==="number"?v.toLocaleString("en-US",{maximumFractionDigits:8}):esc(Array.isArray(v)?v.join("; "):v??"—");
async function api(url,method="GET",body){const r=await fetch(url,{method,headers:{"Content-Type":"application/json"},...(body===undefined?{}:{body:JSON.stringify(body)})}),d=await r.json();if(!r.ok)throw Error(d.error||"Request failed");return d;}
function options(id,pairs,first=""){const prior=$(id).value;$(id).innerHTML=first+pairs.map(([v,t])=>'<option value="'+esc(v)+'">'+esc(t)+'</option>').join("");if([...$(id).options].some(o=>o.value===prior))$(id).value=prior;}
function csv(rows){if(!rows.length)return "";const keys=[...new Set(rows.flatMap(Object.keys))],q=v=>'"'+String(v??"").replace(/"/g,'""')+'"';return [keys.map(q).join(","),...rows.map(r=>keys.map(k=>q(Array.isArray(r[k])?r[k].join("; "):r[k])).join(","))].join("\n")}
function download(name,body,type="text/csv"){const url=URL.createObjectURL(new Blob([body],{type}));const a=document.createElement("a");a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
function drawTable(id,rows,limit=400,extra=null){if(!rows?.length){$(id).innerHTML='<div class="risk-empty">No rows to display.</div>';return;}
 const keys=[...new Set(rows.flatMap(Object.keys))];$(id).innerHTML='<table class="data-table"><thead><tr>'+keys.map(k=>'<th>'+esc(k)+'</th>').join("")+(extra?'<th>ACTION</th>':'')+'</tr></thead><tbody>'+rows.slice(0,limit).map(r=>'<tr>'+keys.map(k=>'<td class="'+(typeof r[k]==="number"?"numeric":"")+'">'+cell(r[k])+'</td>').join("")+(extra?'<td>'+extra(r)+'</td>':"")+'</tr>').join("")+'</tbody></table>'+(rows.length>limit?'<p class="risk-note">Showing '+limit+' of '+rows.length+' rows. Export includes all rows.</p>':'');}
function kpi(label,value,note){return '<div class="kpi"><div class="kpi-label">'+esc(label)+'</div><div class="kpi-value">'+esc(value)+'</div><div class="kpi-foot">'+esc(note)+'</div></div>'}
function status(msg){$("status").textContent=msg;}
function bindTabs(){document.querySelectorAll("[data-tab]").forEach(t=>t.onclick=()=>{document.querySelectorAll("[data-tab]").forEach(b=>b.classList.toggle("active",b===t));document.querySelectorAll(".gov-view").forEach(v=>v.classList.toggle("hidden",v.id!==t.dataset.tab));});}
async function busy(button,action,msg="Working…"){if(button.disabled)return;button.disabled=true;status(msg);try{await action()}catch(e){status(e.message)}finally{button.disabled=false;}}
function overrides(){try{return JSON.parse(sessionStorage.getItem("mm-market-edits-v12")||"{}")}catch{return {};}}
