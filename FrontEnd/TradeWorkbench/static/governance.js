/* Shared compact, accessible market governance / P&L UI helpers. */
const $=id=>document.getElementById(id);
const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt=(n,d=2)=>typeof n==="number"&&Number.isFinite(n)?n.toLocaleString("en-US",{minimumFractionDigits:d,maximumFractionDigits:d}):"—";
const cell=v=>typeof v==="number"?v.toLocaleString("en-US",{maximumFractionDigits:8}):esc(Array.isArray(v)?v.join("; "):v??"—");
async function api(url,method="GET",body){const r=await fetch(url,{method,headers:{"Content-Type":"application/json"},...(body===undefined?{}:{body:JSON.stringify(body)})}),d=await r.json();if(!r.ok)throw Error(d.error||"Request failed");return d;}
function options(id,pairs,first=""){const prior=$(id).value;$(id).innerHTML=first+pairs.map(([v,t])=>'<option value="'+esc(v)+'">'+esc(t)+'</option>').join("");if([...$(id).options].some(o=>o.value===prior))$(id).value=prior;}
function csv(rows){if(!rows.length)return "";const keys=[...new Set(rows.flatMap(Object.keys))],q=v=>'"'+String(v??"").replace(/"/g,'""')+'"';return [keys.map(q).join(","),...rows.map(r=>keys.map(k=>q(Array.isArray(r[k])?r[k].join("; "):r[k])).join(","))].join("\n")}
function download(name,body,type="text/csv"){const url=URL.createObjectURL(new Blob([body],{type}));const a=document.createElement("a");a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
function drawTable(id,rows,limit=400,extra=null){
 const el=$(id);if(!rows?.length){el.innerHTML='<div class="risk-empty">No rows to display.</div>';return;}
 const keys=[...new Set(rows.flatMap(Object.keys))],data=[...rows];let sortKey=null,direction=1;
 const render=()=>{el.innerHTML='<table class="data-table"><thead><tr>'+keys.map((k,i)=>'<th aria-sort="'+(k===sortKey?(direction>0?"ascending":"descending"):"none")+'"><button type="button" class="table-sort" data-sort="'+i+'" aria-label="Sort by '+esc(k)+'">'+esc(k)+(k===sortKey?(direction>0?" ↑":" ↓"):" ↕")+'</button></th>').join("")+(extra?'<th>ACTION</th>':'')+'</tr></thead><tbody>'+data.slice(0,limit).map(r=>'<tr>'+keys.map(k=>'<td class="'+(typeof r[k]==="number"?"numeric":"")+'">'+cell(r[k])+'</td>').join("")+(extra?'<td>'+extra(r)+'</td>':"")+'</tr>').join("")+'</tbody></table>'+(data.length>limit?'<p class="risk-note">Showing '+limit+' of '+data.length+' rows. Export includes all rows.</p>':'');
 el.querySelectorAll("[data-sort]").forEach(b=>b.onclick=()=>{const key=keys[Number(b.dataset.sort)];direction=sortKey===key?-direction:1;sortKey=key;data.sort((a,b)=>{const x=a[key],y=b[key];if(x==null)return y==null?0:1;if(y==null)return -1;return direction*(typeof x==="number"&&typeof y==="number"?x-y:String(x).localeCompare(String(y),undefined,{numeric:true}))});render();el.querySelector('[data-sort="'+keys.indexOf(key)+'"]')?.focus();});};render();
}
function kpi(label,value,note){return '<div class="kpi"><div class="kpi-label">'+esc(label)+'</div><div class="kpi-value">'+esc(value)+'</div><div class="kpi-foot">'+esc(note)+'</div></div>'}
function status(msg){const el=$("status");if(el){el.classList.add("mm-feedback");el.textContent=msg;}}
function bindTabs(){document.querySelectorAll("[data-tab]").forEach(t=>t.onclick=()=>{document.querySelectorAll("[data-tab]").forEach(b=>b.classList.toggle("active",b===t));document.querySelectorAll(".gov-view").forEach(v=>v.classList.toggle("hidden",v.id!==t.dataset.tab));});}
async function busy(button,action,msg="Working…"){if(button.disabled)return;button.disabled=true;button.setAttribute("aria-busy","true");status(msg);try{await action()}catch(e){status(e.message)}finally{button.disabled=false;button.removeAttribute("aria-busy");}}
function overrides(){try{return JSON.parse(sessionStorage.getItem("mm-market-edits-v12")||"{}")}catch{return {};}}
