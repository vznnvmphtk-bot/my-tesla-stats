(function(){
"use strict";
const $=id=>document.getElementById(id);
const embedded=$("embedded-data");
const offline=!!embedded;
let data=null, csrf="", period=30;
const colors=["#216b54","#3978b8","#d18432","#8c5aa8"];
const tireNames={fl:"Front left",fr:"Front right",rl:"Rear left",rr:"Rear right"};
const MI_TO_KM=1.609344;

function el(tag,text,cls){const e=document.createElement(tag);if(text!==undefined&&text!==null)e.textContent=String(text);if(cls)e.className=cls;return e;}
function svg(tag,attrs,text){const e=document.createElementNS("http://www.w3.org/2000/svg",tag);for(const k in attrs)e.setAttribute(k,attrs[k]);if(text!==undefined)e.textContent=String(text);return e;}
const has=v=>v!==null&&v!==undefined&&Number.isFinite(Number(v));
function num(v,d=1){return has(v)?Number(v).toLocaleString("en-US",{minimumFractionDigits:d,maximumFractionDigits:d}):"—";}
function cfg(){return (data&&data.config)||{};}
function tz(){return cfg().timezone||"UTC";}
function distUnit(){return cfg().distance_unit==="km"?"km":"mi";}
function dist(miles,d=0){if(!has(miles))return "—";const v=distUnit()==="km"?Number(miles)*MI_TO_KM:Number(miles);return num(v,d)+" "+distUnit();}
function temp(f,c,d=0){
  if(cfg().temperature_unit==="C"){return has(c)?num(c,d)+"°C":"—";}
  return has(f)?num(f,d)+"°F":"—";
}
function time(t){
  if(!has(t))return "—";
  return new Intl.DateTimeFormat("en-US",{timeZone:tz(),month:"short",day:"numeric",year:"numeric",hour:"numeric",minute:"2-digit",timeZoneName:"short"}).format(new Date(t*1000));
}
function shortTime(t){return new Intl.DateTimeFormat("en-US",{timeZone:tz(),month:"short",day:"numeric"}).format(new Date(t*1000));}
function dateLabel(s){const p=String(s).split("-").map(Number);return new Intl.DateTimeFormat("en-US",{timeZone:"UTC",month:"short",day:"numeric",year:"numeric"}).format(new Date(Date.UTC(p[0],p[1]-1,p[2])));}
function set(id,text){$(id).textContent=text;}
function clear(id){const e=$(id);e.replaceChildren();return e;}
function empty(target,text){const e=typeof target==="string"?clear(target):target;e.replaceChildren(el("div",text,"empty"));return e;}
function title(s){return String(s||"").replace(/_/g," ").replace(/\b\w/g,c=>c.toUpperCase());}
function notice(items){const n=clear("notices");items.forEach(x=>{if(typeof x==="string")x={text:x};n.append(el("div",x.text,"notice "+(x.type||"")));});}
function value(id,text){set(id,text);}

function car(){
  const s=svg("svg",{viewBox:"0 0 120 230","aria-hidden":"true"});
  s.append(svg("text",{x:60,y:12,"text-anchor":"middle",style:"font-size:9px;letter-spacing:1px"},"FRONT"));
  [[17,48],[91,48],[17,158],[91,158]].forEach(p=>s.append(svg("rect",{x:p[0],y:p[1],width:13,height:36,rx:5,fill:"#34443b"})));
  s.append(svg("path",{d:"M60 22 C88 22 96 40 97 65 L98 164 C98 193 88 211 60 213 C32 211 22 193 22 164 L23 65 C24 40 32 22 60 22Z",fill:"#e6ece6",stroke:"#8fa297","stroke-width":1.5}));
  s.append(svg("path",{d:"M33 78 Q60 66 87 78 L82 101 Q60 96 38 101Z",fill:"#9fb3a7"}));
  s.append(svg("path",{d:"M38 108 Q60 103 82 108 L82 153 Q60 158 38 153Z",fill:"#f7f8f5"}));
  s.append(svg("path",{d:"M37 160 Q60 165 83 160 L80 179 Q60 185 40 179Z",fill:"#9fb3a7"}));
  return s;
}
function dedupe(points){const m=new Map();points.forEach(p=>{if(has(p.y)&&has(p.x))m.set(p.x,p);});return Array.from(m.values()).sort((a,b)=>a.x-b.x);}
function chart(id,series,opt){
  opt=opt||{};
  const root=clear(id);
  series=series.map(s=>({...s,points:dedupe(s.points)}));
  const all=series.flatMap(s=>s.points);
  if(!all.length){empty(root,opt.empty||"No data yet. This chart fills in over time.");return;}
  const W=540,H=220,L=46,R=16,T=16,B=32;
  let xs=all.map(p=>p.x),ys=all.map(p=>p.y);
  let minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...ys),maxY=Math.max(...ys);
  if(opt.bar){minY=0;maxY=Math.max(1,maxY*1.12);}
  else if(opt.fixed){[minY,maxY]=opt.fixed;}
  else{const pad=Math.max((maxY-minY)*.18,opt.minPad||1);minY=Math.max(0,minY-pad);maxY=maxY+pad;}
  const dates=Array.from(new Set(xs)).sort((a,b)=>a-b);
  const X=x=>opt.bar?L+(dates.indexOf(x)+.5)*(W-L-R)/dates.length:(maxX===minX?(L+W-R)/2:L+(x-minX)/(maxX-minX)*(W-L-R));
  const Y=y=>T+(1-(y-minY)/(maxY-minY||1))*(H-T-B);
  const s=svg("svg",{viewBox:"0 0 "+W+" "+H,class:"chart",role:"img","aria-label":opt.label||"Chart"});
  for(let i=0;i<=4;i++){const v=minY+(maxY-minY)*i/4,y=Y(v);s.append(svg("line",{x1:L,x2:W-R,y1:y,y2:y,stroke:"#e9ece6"}));s.append(svg("text",{x:L-8,y:y+4,"text-anchor":"end"},num(v,(maxY-minY)<8?1:0)));}
  const ticks=opt.bar?dates:(maxX===minX?[minX]:[minX,(minX+maxX)/2,maxX]);
  ticks.forEach((t,i)=>{
    if(opt.bar && dates.length>6 && i!==0 && i!==dates.length-1 && i%Math.ceil(dates.length/4)!==0) return;
    const label=opt.dateLabel?opt.dateLabel(t):shortTime(t);
    s.append(svg("text",{x:X(t),y:H-8,"text-anchor":"middle"},label));
  });
  series.forEach(se=>{
    if(opt.bar){
      se.points.forEach(p=>{
        const w=Math.min(38,Math.max(3,(W-L-R)/dates.length*.62));
        const y=Y(p.y);
        const r=svg("rect",{x:X(p.x)-w/2,y:y,width:w,height:Math.max(0,Y(0)-y),rx:3,fill:se.color});
        r.append(svg("title",{},(p.label||"")+": "+num(p.y,2)));
        s.append(r);
      });
    }else{
      if(se.points.length>1)s.append(svg("polyline",{points:se.points.map(p=>X(p.x)+","+Y(p.y)).join(" "),fill:"none",stroke:se.color,"stroke-width":2.2}));
      se.points.forEach(p=>{const c=svg("circle",{cx:X(p.x),cy:Y(p.y),r:3.4,fill:se.color,stroke:"#fff","stroke-width":1.2});c.append(svg("title",{},se.name+" · "+num(p.y,1)));s.append(c);});
    }
  });
  root.append(s);
  if(series.length>1){const leg=el("div",null,"legend");series.forEach(se=>{const a=el("span"),i=el("i");i.style.background=se.color;a.append(i,document.createTextNode(se.name));leg.append(a);});root.append(leg);}
  if(!opt.bar && series.every(se=>se.points.length<2)) root.append(el("div","Current reading shown. This chart fills in over time.","chart-note"));
}
function dayStart(s){const p=s.split("-").map(Number);return Date.UTC(p[0],p[1]-1,p[2],12)/1000;}

function render(){
  const l=data.latest;
  $("demo-banner").hidden=!data.demo;
  set("car-name",data.car||"My car");
  document.title=(data.car||"My Tesla Stats")+" · My Tesla Stats";
  if(l){
    set("last-reading","Last reading "+time(l.time)+(data.demo?" · example":""));
    const src=$("source");
    src.textContent=l.source==="vehicle_data"?"Live reading":"Cached reading";
    src.className="pill "+(l.source==="vehicle_data"?"good":"");
  }else{set("last-reading","No readings saved yet");set("source","No data");}
  const g=k=>l?l[k]:null;
  set("battery",has(g("battery"))?num(g("battery"),0):"—");
  $("battery-bar").style.width=(has(g("battery"))?Math.max(0,Math.min(100,g("battery"))):0)+"%";
  $("limit-marker").hidden=!has(g("limit"));
  if(has(g("limit")))$("limit-marker").style.left=Math.max(0,Math.min(100,g("limit")))+"%";
  set("limit",has(g("limit"))?num(g("limit"),0)+"%":"—");
  set("charging",g("charging")||"No reading");
  value("range",dist(g("range"),0));
  value("full-range",dist(g("full_range"),0));
  value("odometer",dist(g("odometer"),0));
  value("inside",temp(g("inside"),g("inside_c")));
  value("outside",temp(g("outside"),g("outside_c")));
  set("software",g("software")||"—");

  const weekly=clear("weekly");
  (data.weekly&&data.weekly.notes||[]).forEach(n=>weekly.append(el("li",n)));
  if(!weekly.childNodes.length) weekly.append(el("li","Insights appear after readings are saved."));

  const h=data.health||{};
  set("health",has(h.health_pct)?num(h.health_pct,1)+"%":(has(h.estimated_full_range)?dist(h.estimated_full_range,0):"—"));
  set("health-note",has(h.health_pct)?"Estimated full range "+dist(h.estimated_full_range,0)+" versus original "+dist(h.original_range_miles,0)+".":"Enter the original full range in maintenance settings to estimate health.");
  const d=data.drain||{};
  set("drain",has(d.avg_pct_per_day)?num(d.avg_pct_per_day,2)+"%/day":"—");
  set("drain-note",d.count?d.count+" parked interval"+(d.count===1?"":"s")+" with an unchanged odometer.":"Needs two parked readings at least 2 hours apart.");
  const dr=data.driving||{};
  set("efficiency",has(dr.rated_per_mile)?num(dr.rated_per_mile,2):"—");
  set("efficiency-note",has(dr.rated_per_mile)?"Based on "+dist(dr.efficiency_miles,1)+" of driving.":"Needs driving between readings.");

  const td=clear("tire-diagram"),c=el("div",null,"car");c.append(car());td.append(c);
  let watch=false;
  Object.keys(tireNames).forEach(k=>{
    const t=l?l.tires[k]:null;
    const leak=(data.leaks||{})[k]||{};
    if(leak.status==="watch")watch=true;
    const box=el("div",null,"tire "+k+(leak.status==="watch"?" warning":""));
    box.append(el("div",tireNames[k],"name"));
    const p=el("div",null,"pressure");p.append(document.createTextNode(t?num(t.psi,1):"—"),el("small","psi"));box.append(p);
    let rec=t&&has(t.recommended)?"Recommended "+num(t.recommended,0)+" psi":"";
    if(leak.status==="watch") rec="Check for a slow leak";
    box.append(el("div",rec,"rec"));
    td.append(box);
  });
  $("tire-status").textContent=!l?"No data":watch?"Check tires":"No leak signal";
  $("tire-status").className="pill "+(!l?"":watch?"warn":"good");
  const tc=clear("tire-context");
  if(l){
    tc.append(document.createTextNode("Outside "+temp(l.outside,l.outside_c)+" · Cabin "+temp(l.inside,l.inside_c)+". "));
    tc.append(document.createTextNode("Leak checks compare pressure after adjusting it to 20°C, because pressure falls as air cools."));
  }

  const temps=(data.efficiency_temp||[]).filter(x=>has(x.rated_per_mile));
  chart("chart-temp",[{name:"Rated per mile",color:colors[2],points:temps.map((x,i)=>({x:i+1,y:x.rated_per_mile,label:x.label}))}],
    {bar:true,label:"Efficiency by temperature",dateLabel:i=>((data.efficiency_temp||[]).filter(x=>has(x.rated_per_mile))[i-1]||{}).label||"",empty:"Needs driving readings with outside temperature."});

  renderCharts();
  renderCharging();
  renderFsd();
  renderMaintenance();
  renderUsage();
  if(!offline){
    $("refresh").hidden=!data.can_refresh;
  }
  set("footer",data.demo?"Example data for preview. It is not from a real vehicle.":(offline?"Offline copy generated "+time(data.generated_at)+".":"Times use "+tz()+". Read-only: the car is never woken and no commands are sent."));
}

function renderCharts(){
  const cutoff=period?(data.generated_at-period*86400):0;
  const h=data.history.filter(x=>x.time>=cutoff);
  set("history-note",data.history.length+" saved reading"+(data.history.length===1?"":"s")+(data.history.length<2?" · Charts fill in over time":""));
  chart("chart-tires",Object.keys(tireNames).map((k,i)=>({name:tireNames[k],color:colors[i],points:h.map(x=>({x:x.vehicle_time,y:x.tires[k].psi}))})),{unit:"psi",minPad:2,label:"Tire pressure"});
  chart("chart-range",[{name:"Full range",color:colors[0],points:h.map(x=>({x:x.charge_time,y:x.full_range}))}],{minPad:8,label:"Estimated full range"});
  chart("chart-battery",[{name:"Battery",color:colors[1],points:h.map(x=>({x:x.charge_time,y:x.battery}))}],{fixed:[0,100],label:"Battery level"});
  const days=(data.driving.daily||[]).filter(d=>!cutoff||dayStart(d.date)>=cutoff);
  chart("chart-miles",[{name:"Distance",color:colors[0],points:days.map(d=>({x:dayStart(d.date),y:distUnit()==="km"?d.miles*MI_TO_KM:d.miles,label:dateLabel(d.date)}))}],
    {bar:true,dateLabel:shortTime,empty:"Distance appears after two readings with an odometer."});
}
function kv(root,k,v){const d=el("div",null,"kv");d.append(el("span",k),el("strong",v));root.append(d);}
function renderCharging(){
  const c=data.charging||{};
  const root=clear("charging-detail");
  kv(root,"Status",c.state||"—");
  kv(root,"Energy added",has(c.energy_added)?num(c.energy_added,1)+" kWh":"—");
  kv(root,"Charge rate",has(c.charge_rate)?dist(c.charge_rate,0)+"/h":"—");
  kv(root,"Charger power",has(c.charger_power)?num(c.charger_power,0)+" kW":"—");
  kv(root,"Charge sessions seen",(c.sessions||[]).length);
  const sw=clear("software-history");
  if(!(data.software||[]).length) empty(sw,"No software versions saved yet.");
  (data.software||[]).forEach(x=>{const d=el("div",null,"list-item");d.append(el("strong",x.version),el("time",time(x.first_seen)));sw.append(d);});
}
function renderFsd(){
  const entries=(data.fsd||[]).slice().sort((a,b)=>a.date.localeCompare(b.date));
  chart("chart-fsd",[{name:"FSD share",color:colors[3],points:entries.filter(e=>e.total_miles>0).map(e=>({x:dayStart(e.date),y:e.fsd_miles/e.total_miles*100,label:dateLabel(e.date)}))}],
    {label:"FSD share",fixed:[0,100],empty:"No FSD entries yet."});
  const root=clear("fsd-table");
  if(!entries.length){empty(root,"Add the numbers from the car's stats screen.");return;}
  const t=el("table"),body=el("tbody");
  entries.slice().reverse().forEach(e=>{
    const row=el("tr");
    [dateLabel(e.date),num(e.fsd_miles,0),num(e.total_miles,0),e.total_miles>0?num(e.fsd_miles/e.total_miles*100,1)+"%":"—"].forEach(v=>row.append(el("td",v)));
    body.append(row);
  });
  t.append(body);root.append(t);
}
function renderMaintenance(){
  const root=clear("reminders");
  (data.reminders||[]).forEach(r=>{
    const d=el("div",null,"kv");
    let text="Set the odometer at the last service";
    if(r.status==="due") text="Due now";
    else if(r.status==="soon") text="Due in "+dist(r.remaining_miles,0);
    else if(r.status==="ok") text=dist(r.remaining_miles,0)+" remaining";
    d.append(el("span",r.label),el("strong",text));
    root.append(d);
  });
  const c=cfg();
  if(!offline && !data.demo){
    $("original-range").value=c.original_range_miles??"";
    $("rotation-interval").value=c.tire_rotation_interval_miles??"";
    $("rotation-last").value=c.tire_rotation_last_odometer??"";
    $("filter-interval").value=c.cabin_filter_interval_miles??"";
    $("filter-last").value=c.cabin_filter_last_odometer??"";
  }
  const a=data.alerts||{items:[]};
  set("alerts-note",a.collected_at?"Updated "+time(a.collected_at):"Times in "+tz());
  const al=clear("alerts");
  if(!a.items.length) empty(al,"No recent alerts.");
  a.items.forEach(x=>{const d=el("div",null,"list-item");const left=el("div");left.append(el("strong",x.text||title(x.name)));d.append(left,el("time",time(x.time)));al.append(d);});
  const s=data.service||{items:[]};
  set("service-note",s.collected_at?"Updated "+time(s.collected_at):"Completed visits");
  const sl=clear("service");
  if(!s.items.length) empty(sl,"No service history yet.");
  s.items.forEach(x=>{const d=el("div",null,"list-item");const left=el("div");left.append(el("strong",x.location||title(x.type)||"Service"));left.append(el("div",title(x.type)+(x.status?" · "+title(x.status):""),"sub"));d.append(left,el("time",x.time?shortTime(x.time):"—"));sl.append(d);});
}
function renderUsage(){
  const u=data.usage||{cost:0,requests:0,limit:8,endpoints:[],month:""};
  set("usage-month",(u.month||"")+" · UTC month");
  set("usage-total","$"+num(u.cost,3));
  $("usage-bar").style.width=Math.min(100,(u.cost/(u.limit||8))*100)+"%";
  const d=clear("usage-detail");
  d.append(el("div",num(u.requests,0)+" requests","sub"));
}
async function api(path,body){
  const opt=body===undefined?{cache:"no-store"}:{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},body:JSON.stringify(body)};
  const r=await fetch(path,opt);
  let j={};try{j=await r.json();}catch(e){}
  if(!r.ok)throw new Error(j.error||"Request failed.");
  return j;
}
async function load(){data=await api("/api/data");csrf=data.csrf;render();}
async function action(path,body){
  try{const r=await api(path,body);await load();notice([{text:r.message}]);}
  catch(e){notice([{text:e.message,type:"error"}]);}
}
$("period").addEventListener("change",e=>{period=Number(e.target.value);renderCharts();});
if(offline){
  document.body.classList.add("offline");
  data=JSON.parse(embedded.textContent);
  render();
}else{
  $("refresh").addEventListener("click",()=>action("/api/refresh",{}));
  $("import-file").addEventListener("change",async e=>{
    const f=e.target.files[0]; if(!f) return;
    const content=await f.text();
    await action("/api/import",{content});
    e.target.value="";
  });
  $("fsd-form").addEventListener("submit",async e=>{
    e.preventDefault();
    await action("/api/fsd",{date:$("fsd-date").value,fsd_miles:$("fsd-miles").value,total_miles:$("fsd-total").value});
  });
  $("settings-form").addEventListener("submit",async e=>{
    e.preventDefault();
    await action("/api/settings",{
      original_range_miles:$("original-range").value,
      tire_rotation_interval_miles:$("rotation-interval").value,
      tire_rotation_last_odometer:$("rotation-last").value,
      cabin_filter_interval_miles:$("filter-interval").value,
      cabin_filter_last_odometer:$("filter-last").value
    });
  });
  load().catch(e=>notice([{text:e.message,type:"error"}]));
}
})();
