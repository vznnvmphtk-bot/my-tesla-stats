(function(){
"use strict";
const $=id=>document.getElementById(id);
const embedded=$("embedded-data");
const offline=!!embedded;
let data=null, csrf="", period=30;
const colors=["var(--series-1)","var(--series-2)","var(--series-3)","var(--series-4)"];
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

function touClock(h){
 const m=Math.round(Number(h)*60),hh=Math.floor(m/60),mm=m%60;
 return String(hh).padStart(2,"0")+":"+String(mm).padStart(2,"0");
}
function touDays(days){
 const d=(days||[0,1,2,3,4,5,6]).join(",");
 if(d==="0,1,2,3,4,5,6")return "every day";
 if(d==="0,1,2,3,4")return "weekdays";
 const names=["Mon","Tue","Wed","Thu","Fri","Sat","Sun"];
 return (days||[]).map(x=>names[x]).join(", ");
}
function touMonths(months){
 const m=(months||[]).join(",");
 if(!m||m==="1,2,3,4,5,6,7,8,9,10,11,12")return "all year";
 if(m==="1,2,3,4,5,10,11,12"||m==="10,11,12,1,2,3,4,5")return "Oct-May";
 if(m==="6,7,8,9")return "Jun-Sep";
 const names=["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
 return months.map(x=>names[x-1]).join(", ");
}
function touPeriodText(p){
 return touClock(p.start_hour)+"-"+touClock(p.end_hour)+" · "+touDays(p.days)+(p.exclude_holidays?" except holidays":"")+" · "+touMonths(p.months);
}
const touPatterns={
 "every day":[0,1,2,3,4,5,6],
 "weekdays":[0,1,2,3,4],
 "weekends":[5,6]
};
function parseTouRange(text,lo,hi){
 const out=new Set();
 String(text||"").split(",").forEach(part=>{
   part=part.trim();
   if(!part)return;
   const m=part.match(/^(\d+)(?:\s*-\s*(\d+))?$/);
   if(!m)throw new Error("Use numbers separated by commas, or ranges such as 1-5.");
   const a=Number(m[1]),b=m[2]===undefined?a:Number(m[2]);
   if(a<lo||a>hi||b<lo||b>hi)throw new Error("Enter values from "+lo+" to "+hi+".");
   let n=a;
   for(let i=0;i<=hi-lo+1;i++){out.add(n);if(n===b)break;n=n===hi?lo:n+1;}
 });
 if(!out.size)throw new Error("Select at least one day and month.");
 return Array.from(out).sort((a,b)=>a-b);
}
function renderTouEditor(root,periods){
 if(!root)return;
 root.replaceChildren();
 const wrap=el("div",null,"table-wrap"),t=el("table"),head=el("thead"),hr=el("tr"),body=el("tbody");
 ["Period","Start hour","End hour","Days (0=Mon)","Months (1-12)","$/kWh",""].forEach(h=>hr.append(el("th",h)));
 head.append(hr);t.append(head,body);wrap.append(t);root.append(wrap);
 function add(p){
   const row=el("tr");
   const fields=[
    ["name",p.name||"Period","text"],
    ["start_hour",p.start_hour??0,"number"],
    ["end_hour",p.end_hour??24,"number"],
    ["days",(p.days||[0,1,2,3,4,5,6]).join(","),"text"],
    ["months",(p.months||[1,2,3,4,5,6,7,8,9,10,11,12]).join(","),"text"],
    ["rate_kwh",p.rate_kwh??"","number"]
   ];
   fields.forEach(([key,val,type])=>{
     const td=el("td"),inp=el("input");
     inp.type=type;inp.value=String(val);inp.dataset.tou=key;
     inp.setAttribute("aria-label",key.replace(/_/g," "));
     inp.required=true;
     if(type==="number"){inp.min="0";inp.step="any";inp.max=key==="rate_kwh"?"5":key==="end_hour"?"24":"23.99";}
     if(key==="name")inp.maxLength=40;
     td.append(inp);row.append(td);
   });
   row._holiday=!!p.exclude_holidays;
   const td=el("td"),rm=el("button","Remove","delete");rm.type="button";rm.addEventListener("click",()=>row.remove());td.append(rm);row.append(td);
   body.append(row);
 }
 (periods||[]).forEach(add);
 const addBtn=el("button","Add period");addBtn.type="button";
 addBtn.addEventListener("click",()=>add({name:"Period",start_hour:0,end_hour:24,days:[0,1,2,3,4,5,6],months:[1,2,3,4,5,6,7,8,9,10,11,12],rate_kwh:""}));
 root.append(addBtn);
 root._readTou=()=>Array.from(body.querySelectorAll("tr")).map(row=>{
   const v=k=>row.querySelector('[data-tou="'+k+'"]').value;
   const p={name:v("name").trim(),start_hour:Number(v("start_hour")),end_hour:Number(v("end_hour")),
     days:parseTouRange(v("days"),0,6),months:parseTouRange(v("months"),1,12),rate_kwh:Number(v("rate_kwh"))};
   if(row._holiday)p.exclude_holidays=true;
   return p;
 });
}

function unitFactor(){return distUnit()==="km"?MI_TO_KM:1;}
function signed(v,d=1,unit=""){if(!has(v))return "—";const n=Number(v);return (n>0?"+":"")+num(n,d)+unit;}
function signedDist(v){return has(v)?signed(Number(v)*unitFactor(),1," "+distUnit()):"—";}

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
  else{
    if(has(opt.refLine)){minY=Math.min(minY,opt.refLine);maxY=Math.max(maxY,opt.refLine);}
    const pad=Math.max((maxY-minY)*.18,opt.minPad||1);minY=Math.max(0,minY-pad);maxY=maxY+pad;
  }
  const dates=Array.from(new Set(xs)).sort((a,b)=>a-b);
  const X=x=>opt.bar?L+(dates.indexOf(x)+.5)*(W-L-R)/dates.length:(maxX===minX?(L+W-R)/2:L+(x-minX)/(maxX-minX)*(W-L-R));
  const Y=y=>T+(1-(y-minY)/(maxY-minY||1))*(H-T-B);
  const s=svg("svg",{viewBox:"0 0 "+W+" "+H,class:"chart",role:"img","aria-label":opt.label||"Chart",tabindex:"0"});
  const readout=el("div","Tap or hover a point for exact values","chart-readout");
  readout.setAttribute("aria-live","polite");
  for(let i=0;i<=4;i++){const v=minY+(maxY-minY)*i/4,y=Y(v);s.append(svg("line",{x1:L,x2:W-R,y1:y,y2:y,stroke:"var(--grid)"}));s.append(svg("text",{x:L-8,y:y+4,"text-anchor":"end"},num(v,(maxY-minY)<8?1:0)));}
  if(has(opt.refLine)&&opt.refLine>=minY&&opt.refLine<=maxY){
    const ry=Y(opt.refLine);
    s.append(svg("line",{x1:L,x2:W-R,y1:ry,y2:ry,stroke:"var(--reference)","stroke-width":1.3,"stroke-dasharray":"5 4",class:"reference-line"}));
  }
  const ticks=opt.bar?dates:(maxX===minX?[minX]:[minX,(minX+maxX)/2,maxX]);
  ticks.forEach((t,i)=>{
    if(opt.bar && dates.length>6 && i!==0 && i!==dates.length-1 && i%Math.ceil(dates.length/4)!==0) return;
    const label=opt.dateLabel?opt.dateLabel(t):shortTime(t);
    s.append(svg("text",{x:X(t),y:H-8,"text-anchor":"middle"},label));
  });
  const targets=[];
  series.forEach(se=>{
    if(opt.bar){
      se.points.forEach(p=>{
        const w=Math.min(38,Math.max(3,(W-L-R)/dates.length*.62));
        const y=Y(p.y);
        const tip=p.tip||((p.label||shortTime(p.x))+": "+num(p.y,2)+(opt.unit?" "+opt.unit:""));
        const r=svg("rect",{x:X(p.x)-w/2,y:y,width:w,height:Math.max(0,Y(0)-y),rx:3,fill:se.color});
        r.append(svg("title",{},tip));
        targets.push({x:X(p.x),y:(y+Y(0))/2,tip:tip});
        s.append(r);
      });
    }else{
      if(se.points.length>1){
        const attrs={points:se.points.map(p=>X(p.x)+","+Y(p.y)).join(" "),fill:"none",stroke:se.color,"stroke-width":2.2};
        if(se.dashed)attrs["stroke-dasharray"]="5 4";
        s.append(svg("polyline",attrs));
      }
      se.points.forEach(p=>{
        const tip=p.tip||(se.name+" · "+(p.label||time(p.x))+" · "+num(p.y,1)+(opt.unit?" "+opt.unit:""));
        const c=svg("circle",{cx:X(p.x),cy:Y(p.y),r:3.4,fill:se.color,stroke:"var(--card)","stroke-width":1.2});
        c.append(svg("title",{},tip));
        targets.push({x:X(p.x),y:Y(p.y),tip:tip});
        s.append(c);
      });
    }
  });
  const marker=svg("circle",{r:6,fill:"none",stroke:"var(--ink)","stroke-width":1.5,visibility:"hidden","pointer-events":"none"});
  s.append(marker);
  let selected=-1;
  function select(i){
    if(i<0||i>=targets.length)return;
    selected=i;
    const t=targets[i];
    readout.textContent=t.tip;
    marker.setAttribute("cx",t.x);marker.setAttribute("cy",t.y);marker.setAttribute("visibility","visible");
  }
  function choose(e){
    const box=s.getBoundingClientRect();
    if(!box.width||!box.height)return;
    const x=(e.clientX-box.left)*W/box.width,y=(e.clientY-box.top)*H/box.height;
    let best=-1,score=Infinity;
    targets.forEach((t,i)=>{
      const dx=t.x-x,dy=t.y-y;
      const d=opt.bar?Math.abs(dx):dx*dx+dy*dy;
      if(d<score){score=d;best=i;}
    });
    select(best);
  }
  s.addEventListener("pointermove",e=>{if(e.pointerType!=="touch")choose(e);});
  s.addEventListener("pointerdown",choose);
  s.addEventListener("click",choose);
  s.addEventListener("keydown",e=>{
    if(e.key==="ArrowRight"||e.key==="ArrowLeft"){
      e.preventDefault();
      select(selected<0?0:Math.max(0,Math.min(targets.length-1,selected+(e.key==="ArrowRight"?1:-1))));
    }
  });
  root.append(s,readout);
  if(series.length>1){
    const leg=el("div",null,"legend");
    series.forEach(se=>{
      const a=el("span"),i=el("i");
      if(se.dashed){i.className="dashed";i.style.borderColor=se.color;}else i.style.background=se.color;
      a.append(i,document.createTextNode(se.name));leg.append(a);
    });
    root.append(leg);
  }
  if(!opt.bar && series.every(se=>se.points.length<2)) root.append(el("div","Current reading shown. This chart fills in over time.","chart-note"));
}
function dayStart(s){const p=s.split("-").map(Number);return Date.UTC(p[0],p[1]-1,p[2],12)/1000;}

function render(){
  const l=data.latest;
  const warnings=clear("sync-warnings");
  (data.warnings||[]).forEach(w=>warnings.append(el("div",w,"notice warn")));
  document.querySelectorAll(".distance-unit").forEach(e=>e.textContent=distUnit());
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
  set("health-note",has(h.health_pct)?"Estimated full range "+dist(h.estimated_full_range,0)+" versus "+(h.baseline_source==="configured"?"original "+dist(h.original_range_miles,0):"observed peak "+dist(h.peak_full_range,0))+".":"Enter the original full range in the battery health section to estimate health.");
  const d=data.drain||{};
  set("drain",has(d.avg_pct_per_day)?num(d.avg_pct_per_day,2)+"%/day":"—");
  set("drain-note",d.count?d.count+" parked interval"+(d.count===1?"":"s")+" with an unchanged odometer.":"Needs two parked readings at least 2 hours apart.");
  const dr=data.driving||{};
  set("efficiency",has(dr.rated_per_mile)?num(dr.rated_per_mile,2):"—");
  set("efficiency-note",(has(dr.rated_per_mile)?"Based on "+dist(dr.efficiency_miles,1)+" of driving.":"Needs driving between readings.")+(has(dr.projected_annual_miles)?" Projected: ~"+dist(dr.projected_annual_miles,0)+"/yr.":""));
  const sp=clear("status-pills");
  if(l){
    const pill=(t,c)=>sp.append(el("span",t,"mini-pill"+(c?" "+c:"")));
    if(data.staleness&&data.staleness.stale)pill("Stale data ("+Math.round(data.staleness.age_hours)+"h old)","warn");
    const sec=l.security||{};
    if(sec.locked===true)pill("Locked","good");
    else if(sec.locked===false)pill("Unlocked","warn");
    if(sec.sentry_mode===true)pill("Sentry On","good");
    const cl=l.climate||{};
    if(cl.is_preconditioning===true)pill("Preconditioning","good");
    else if(cl.is_climate_on===true)pill("Climate On","good");
    const chL=data.charging&&data.charging.latest;
    if(chL&&chL.plugged_not_charging)pill("Plugged in, not charging","warn");
    if(chL&&chL.cold_locked_pct>0)pill(num(chL.cold_locked_pct,0)+"% cold-locked","warn");
  }

  const td=clear("tire-diagram"),c=el("div",null,"car");c.append(car());td.append(c);
  let watch=false;
  Object.keys(tireNames).forEach(k=>{
    const t=l?l.tires[k]:null;
    const leak=(data.leaks||{})[k]||{};
    if(leak.status==="watch")watch=true;
    const box=el("div",null,"tire "+k+(leak.status==="watch"?" warning":""));
    box.append(el("div",tireNames[k],"name"));
    const p=el("div",null,"pressure");p.append(document.createTextNode(t?num(t.psi,1):"—"),el("small","psi"));box.append(p);
    const rec=t&&has(t.recommended)?"Recommended "+num(t.recommended,0)+" psi":"";
    if(leak.status==="watch")box.append(el("div","Check for a slow leak","rec"));
    box.append(el("div",rec,"rec"));
    if(t&&has(t.last_seen))box.append(el("div","Tire reading "+shortTime(t.last_seen),"rec"));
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

  renderBatteryHealth();
  renderCharts();
  renderCharging();
  renderFsd();
  prefillFsd();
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
  chart("chart-range",[{name:"Full range",color:colors[0],points:h.map(x=>({x:x.charge_time,y:has(x.full_range)?x.full_range*unitFactor():null}))}],{unit:distUnit(),minPad:8,label:"Estimated full range"});
  chart("chart-battery",[{name:"Battery",color:colors[1],points:h.map(x=>({x:x.charge_time,y:x.battery}))}],{fixed:[0,100],unit:"%",label:"Battery level"});
  const days=(data.driving.daily||[]).filter(d=>!cutoff||dayStart(d.date)>=cutoff);
  chart("chart-miles",[{name:"Distance",color:colors[0],points:days.map(d=>({x:dayStart(d.date),y:distUnit()==="km"?d.miles*MI_TO_KM:d.miles,label:dateLabel(d.date)}))}],
    {bar:true,unit:distUnit(),dateLabel:shortTime,empty:"Distance appears after two readings with an odometer."});
}

function renderBatteryHealth(){
 const h=data.health||{},configured=h.baseline_source==="configured";
 set("health-pct",has(h.health_pct)?num(h.health_pct,1)+"%":"—");
 set("health-pct-sub",has(h.baseline_range)?"Of "+dist(h.baseline_range,0)+(configured?" original":" observed peak"):"Estimated health");
 const gain=has(h.degradation_pct)&&h.degradation_pct<0;
 set("health-deg",has(h.degradation_pct)?num(Math.abs(h.degradation_pct),1)+"%":"—");
 set("health-loss",has(h.range_loss_miles)?dist(Math.abs(h.range_loss_miles),1):"—");
 $("health-deg").nextElementSibling.textContent=gain?"Above baseline":"Estimated degradation";
 set("health-loss-sub",gain?"Range above baseline":"Range loss from baseline");
 set("health-pill",!has(h.health_pct)?"No data":configured?"Original range baseline":"Observed baseline");
 if(has(h.annual_degradation_pct)){
   const a=h.annual_degradation_pct;
   set("health-rate",num(Math.abs(a),1)+"%/yr");
   set("health-rate-sub",(a<0?"Estimated gain":"Estimated loss")+" · "+num(h.span_days,0)+" days of data");
 }else{
   set("health-rate","—");
   set("health-rate-sub","Needs 3 readings spanning at least 14 days");
 }
 const hs=clear("health-summary");
 kv(hs,"Latest projected 100% range",dist(h.estimated_full_range,1));
 kv(hs,"Peak observed 100% range",dist(h.peak_full_range,1));
 kv(hs,"Observed change (first → latest)",has(h.observed_change_miles)?signedDist(h.observed_change_miles)+" ("+signed(h.observed_change_pct,1,"%")+")":"—");
 if(data.latest&&has(data.latest.odometer))kv(hs,"Current odometer",dist(data.latest.odometer,0));
 set("health-context",(configured?"Using your original range as the baseline. ":"Using the highest observed full range as the baseline. Enter the car's original range to estimate total degradation. ")+"Range estimates vary with temperature and battery calibration; longer trends are more reliable.");
 set("health-chart-sub",(configured?"% of original 100% range":"% of peak observed 100% range")+"; dashed line = 100%");
 const inp=$("health-original-range"),f=unitFactor();
 inp.min=String(Math.ceil(50*f*100)/100);
 inp.max=String(Math.floor(1000*f*100)/100);
 if(distUnit()==="mi"){inp.min="50";inp.max="1000";}
 if(document.activeElement!==inp)inp.value=has(h.original_range_miles)?String(Number((h.original_range_miles*f).toFixed(2))):"";
 $("health-form").hidden=!!data.demo;
 const pts=(h.series||[]).map(p=>({x:p.time,y:p.health_pct,
   tip:time(p.time)+" · "+num(p.health_pct,1)+"% health · "+dist(p.full_range,1)+" at 100%"+(has(p.odometer)?" · "+dist(p.odometer,0)+" odometer":"")}));
 chart("chart-health",[{name:"Battery health",color:colors[0],points:pts}],{unit:"%",label:"Battery health over time",minPad:2,refLine:100});
}
function kv(root,k,v){const d=el("div",null,"kv");d.append(el("span",k),el("strong",v));root.append(d);}
function renderCharging(){
  const c=data.charging||{};
  const lt=c.latest||{};
  const sp=c.spend||{};
  const rt=c.rate||{};
  const cp=$("charging-pill");
  if(lt.plugged_not_charging){cp.textContent="Plugged in, not charging";cp.className="pill warn";}
  else if(c.state==="Charging"){cp.textContent="Charging";cp.className="pill good";}
  else{cp.textContent=c.state||"—";cp.className="pill";}
  const ca=clear("charging-alerts");
  if(lt.plugged_not_charging)ca.append(el("div","Car is plugged in but not currently charging.","notice error"));
  const root=clear("charging-detail");
  kv(root,"Status",c.state||"—");
  kv(root,"Latest energy added",has(c.energy_added)?num(c.energy_added,2)+" kWh":"—");
  if(lt.scheduled_label)kv(root,"Schedule",lt.scheduled_label+(lt.scheduled_pending?" (pending)":""));
  if(has(sp.week_cost)||sp.week_kwh>0)kv(root,"Last 7 days (est.)",(has(sp.week_cost)?"$"+num(sp.week_cost,2)+" · ":"")+num(sp.week_kwh,1)+" kWh");
  if(has(sp.month_cost)||sp.month_kwh>0)kv(root,"Last 30 days (est.)",(has(sp.month_cost)?"$"+num(sp.month_cost,2)+" · ":"")+num(sp.month_kwh,1)+" kWh");
  if(has(sp.cost_per_mile))kv(root,"Est. cost / mile","$"+num(sp.cost_per_mile,3));
  if(c.gas_savings)kv(root,"Est. gas savings","$"+num(c.gas_savings.estimated_savings,2)+" vs $"+num(c.gas_savings.gas_price_per_gal,2)+"/gal");
  const cn=clear("charging-note");
  const bits=[];
  if(lt.charge_limit_guidance)bits.push(lt.charge_limit_guidance);
  if(has(rt.electricity_rate_kwh)){
    bits.push("Rate: $"+num(rt.electricity_rate_kwh,3)+"/kWh"+(has(rt.off_peak_rate_kwh)?" (off-peak $"+num(rt.off_peak_rate_kwh,3)+"/kWh)":"")+(rt.charging_loss_pct>0?" · +"+num(rt.charging_loss_pct,0)+"% AC loss":"")+".");
  }else{
    bits.push("Set your electricity rate in settings below to estimate charging spend.");
  }
  if(c.estimate_note)bits.push(c.estimate_note);
  const touRoot=clear("charging-tou");
  if((rt.tou_periods||[]).length){
    for(let i=0;i<bits.length;i++){
      if(bits[i].startsWith("Set your electricity rate"))bits[i]="";
      else if(bits[i].startsWith("Rate:"))bits[i]=bits[i].replace(/^Rate:/,"Fallback rate:");
    }
    bits.unshift("Custom time-of-use periods are active; the first matching period applies.");
    rt.tou_periods.forEach(p=>kv(touRoot,p.name+" · "+touPeriodText(p),"$"+num(p.rate_kwh,4)+"/kWh"));
  }
  cn.textContent=bits.filter(Boolean).join(" ");
  const stbl=clear("charging-sessions");
  const sess=c.sessions||[];
  if(sess.length){
    const t=el("table"),th=el("thead"),tr=el("tr"),tb=el("tbody");
    ["When","kWh (batt)","Wall kWh","SOC","Est. cost"].forEach(h=>tr.append(el("th",h)));
    th.append(tr);t.append(th);
    sess.slice(0,8).forEach(s=>{
      const r=el("tr");
      const soc=(has(s.start_soc)&&has(s.end_soc))?(Math.round(s.start_soc)+"% -> "+Math.round(s.end_soc)+"%"):(has(s.end_soc)?"to "+Math.round(s.end_soc)+"%":"—");
      r.append(el("td",shortTime(s.end_time)),el("td",has(s.energy_kwh)?num(s.energy_kwh,1):"—"),el("td",has(s.wall_kwh)?num(s.wall_kwh,1):"—"),el("td",soc),el("td",has(s.cost)?"$"+num(s.cost,2)+(s.tier&&s.tier!=="standard"?" ("+s.tier+")":""):"—"));
      tb.append(r);
    });
    t.append(tb);stbl.append(t);
  }
  const swu=data.software_updates||{};
  const swp=$("software-pill");
  const pend=clear("software-pending");
  if(swu.pending){
    const p=swu.pending;
    swp.textContent=p.status||"Update pending";swp.className="pill warn";
    const box=el("div",null,"progress-box");
    box.append(el("strong","Update "+(p.version||"")+" — "+(p.status||"available")));
    const pct=p.status==="installing"?p.install_perc:p.download_perc;
    if(has(pct)){const bar=el("div",null,"progress-bar"),fill=el("div");fill.style.width=Math.max(0,Math.min(100,pct))+"%";bar.append(fill);box.append(bar);}
    const d=[];
    if(has(p.download_perc))d.push("Download "+Math.round(p.download_perc)+"%");
    if(has(p.install_perc))d.push("Install "+Math.round(p.install_perc)+"%");
    if(has(p.expected_duration_min))d.push("~"+p.expected_duration_min+" min");
    box.append(el("div",d.join(" · "),"sub"));
    pend.append(box);
  }else if(swu.current_version){
    swp.textContent="Up to date";swp.className="pill good";
  }else{swp.textContent="—";swp.className="pill";}
  const sw=clear("software-history");
  const hist=swu.history||data.software||[];
  if(!hist.length) empty(sw,"No software versions saved yet.");
  hist.forEach(x=>{const d=el("div",null,"list-item");d.append(el("strong",x.version),el("time",time(x.first_seen)+(has(x.days_on_version)&&x.days_on_version>=0.5?" ("+num(x.days_on_version,1)+"d)":"")));sw.append(d);});
  const swn=clear("software-note");
  const sb=[];
  if(has(swu.avg_days_between_updates))sb.push("Average cadence: ~"+num(swu.avg_days_between_updates,1)+" days between updates.");
  if(swu.queue_note)sb.push(swu.queue_note);
  swn.textContent=sb.join(" ");
}
function fsdEntries(){
 if(Array.isArray(data.fsd_details))return data.fsd_details;
 return (data.fsd||[]).slice().sort((a,b)=>a.date.localeCompare(b.date));
}
function csvCell(v){
 let s=String(v==null?"":v);
 if(/^[=+\-@\t\r]/.test(s)||/^[\s]+[=+\-@]/.test(s))s="'"+s;
 return '"'+s.replace(/"/g,'""')+'"';
}
function fsdCsv(entries){
 const lines=[["date","fsd_distance","total_distance","fsd_pct","interval_fsd_distance","interval_total_distance","interval_pct","software","note","distance_unit"].join(",")];
 entries.forEach(e=>lines.push([
   e.date,e.fsd_miles,e.total_miles,e.total_miles>0?(e.fsd_miles/e.total_miles*100).toFixed(2):"",
   has(e.interval_fsd_miles)?Number(e.interval_fsd_miles).toFixed(2):"",
   has(e.interval_total_miles)?Number(e.interval_total_miles).toFixed(2):"",
   has(e.interval_pct)?Number(e.interval_pct).toFixed(2):"",
   e.software||"",e.note||"","mi"
 ].map(csvCell).join(",")));
 return lines.join("\n")+"\n";
}
function exportFsdCsv(entries){
 const blob=new Blob([fsdCsv(entries)],{type:"text/csv;charset=utf-8"});
 const a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download="fsd-log.csv";a.click();
 setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}
let fsdTouched=false;
function prefillFsd(){
 if(offline)return;
 const date=$("fsd-date");
 if(!date.value){
   const parts=new Intl.DateTimeFormat("en-US",{timeZone:tz(),year:"numeric",month:"2-digit",day:"2-digit"}).formatToParts(new Date());
   const v={};parts.forEach(p=>v[p.type]=p.value);
   date.value=v.year+"-"+v.month+"-"+v.day;
 }
 const total=$("fsd-total"),l=data.latest;
 if(!fsdTouched&&document.activeElement!==total&&l&&has(l.odometer)){
   total.value=String(Number((Number(l.odometer)*unitFactor()).toFixed(1)));
 }
}
function renderFsd(){
 const entries=fsdEntries();
 const eb=$("fsd-export");if(eb){eb.hidden=!entries.length;eb.onclick=()=>exportFsdCsv(entries);}
 const st=clear("fsd-stat");
 if(entries.length){
   const last=entries[entries.length-1];
   const block=(pct,title,detail)=>{
     const d=el("div");d.append(el("b",has(pct)?num(pct,1)+"%":"—"),el("div",title,"stat-label"),el("div",detail,"sub"));st.append(d);
   };
   block(last.lifetime_pct,"Lifetime FSD",dist(last.fsd_miles,0)+" of "+dist(last.total_miles,0)+" · "+dateLabel(last.date));
   block(last.interval_pct,"Latest interval",has(last.interval_pct)?dist(last.interval_fsd_miles,0)+" of "+dist(last.interval_total_miles,0)+" since previous entry":"Needs two comparable entries");
 }
 const series=[{name:"Lifetime FSD %",color:colors[3],points:entries.filter(e=>has(e.lifetime_pct)).map(e=>({
   x:dayStart(e.date),y:e.lifetime_pct,label:dateLabel(e.date),
   tip:"Lifetime · "+dateLabel(e.date)+" · "+num(e.lifetime_pct,1)+"% ("+dist(e.fsd_miles,0)+" / "+dist(e.total_miles,0)+")"+(e.software?" · "+e.software:"")
 }))}];
 const intervals=entries.filter(e=>has(e.interval_pct)).map(e=>({
   x:dayStart(e.date),y:e.interval_pct,label:dateLabel(e.date),
   tip:"Interval · "+dateLabel(e.date)+" · "+num(e.interval_pct,1)+"% ("+dist(e.interval_fsd_miles,0)+" / "+dist(e.interval_total_miles,0)+")"+(e.software?" · "+e.software:"")
 }));
 if(intervals.length)series.push({name:"Interval FSD %",color:colors[0],dashed:true,points:intervals});
 chart("chart-fsd",series,{label:"FSD share",unit:"%",fixed:[0,100],empty:"No FSD entries yet."});
 const root=clear("fsd-table");
 if(!entries.length){empty(root,"Add the numbers from the car's stats screen.");return;}
 const t=el("table"),head=el("thead"),hr=el("tr"),body=el("tbody");
 const cols=["Date","FSD distance","Total distance","Lifetime","Interval","Software","Note"];
 if(!offline&&!data.demo)cols.push("");
 cols.forEach(c=>hr.append(el("th",c)));head.append(hr);
 entries.slice().reverse().forEach(e=>{
   const row=el("tr");
   [dateLabel(e.date),dist(e.fsd_miles,0),dist(e.total_miles,0),
    has(e.lifetime_pct)?num(e.lifetime_pct,1)+"%":"—",
    has(e.interval_pct)?num(e.interval_pct,1)+"%":"—",
    e.software||"—",e.note||"—"].forEach((v,i)=>row.append(el("td",v,i===6?"note-cell":"")));
   if(!offline&&!data.demo){
     const td=el("td"),button=el("button","Delete","delete");button.type="button";
     button.addEventListener("click",async()=>{if(confirm("Delete the FSD entry for "+dateLabel(e.date)+"?"))await action("/api/fsd/delete",{id:e.id});});
     td.append(button);row.append(td);
   }
   body.append(row);
 });
 t.append(head,body);root.append(t);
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
    $("elec-rate").value=c.electricity_rate_kwh??"";
    $("offpeak-rate").value=c.off_peak_rate_kwh??"";
    $("offpeak-start").value=c.off_peak_start_hour??0;
    $("offpeak-end").value=c.off_peak_end_hour??6;
    $("charge-loss").value=c.charging_loss_pct??0;
    $("gas-price").value=c.gas_price_per_gal??"";
    $("comp-mpg").value=c.comparison_mpg??28;
  }
  if(!offline){
    const editor=$("tou-editor"),signature=JSON.stringify(c.tou_periods||[]);
    if(editor.dataset.signature!==signature){
      renderTouEditor(editor,c.tou_periods||[]);
      editor.dataset.signature=signature;
    }
    $("tou-form").hidden=!!data.demo;
  }
  const a=data.alerts||{items:[]};
  set("alerts-note",a.collected_at?"Updated "+time(a.collected_at):"Times in "+tz());
  const al=clear("alerts");
  if(!a.items.length) empty(al,"No recent alerts.");
  const q=($("alerts-filter")?$("alerts-filter").value:"").trim().toLowerCase();
  const filtered=q?a.items.filter(x=>((x.text||"")+" "+(x.name||"")).toLowerCase().includes(q)):a.items;
  if(a.items.length&&!filtered.length)empty(al,"No alerts match that filter.");
  filtered.forEach(x=>{const d=el("div",null,"list-item");const left=el("div");left.append(el("strong",x.text||title(x.name)));d.append(left,el("time",time(x.time)));al.append(d);});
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
  try{const r=await api(path,body);await load();notice([{text:r.message}]);return r;}
  catch(e){notice([{text:e.message,type:"error"}]);return null;}
}
$("period").addEventListener("change",e=>{period=Number(e.target.value);renderCharts();});
if($("alerts-filter"))$("alerts-filter").addEventListener("input",()=>{if(data)renderMaintenance();});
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
  $("fsd-total").addEventListener("input",()=>{fsdTouched=true;});
  $("fsd-form").addEventListener("submit",async e=>{
    e.preventDefault();
    const r=await action("/api/fsd",{
      date:$("fsd-date").value,
      fsd_miles:Number($("fsd-miles").value)/unitFactor(),
      total_miles:Number($("fsd-total").value)/unitFactor(),
      note:$("fsd-note").value
    });
    if(r){
      $("fsd-miles").value="";$("fsd-note").value="";
      fsdTouched=false;prefillFsd();
    }
  });
  $("health-form").addEventListener("submit",async e=>{
    e.preventDefault();
    let value=Number($("health-original-range").value)/unitFactor();
    if(Math.abs(value-50)<0.01)value=50;
    if(Math.abs(value-1000)<0.01)value=1000;
    await action("/api/settings",{original_range_miles:value});
  });
  $("clear-baseline").addEventListener("click",()=>action("/api/settings",{original_range_miles:null}));
  $("tou-form").addEventListener("submit",async e=>{
    e.preventDefault();
    try{await action("/api/settings",{tou_periods:$("tou-editor")._readTou()});}
    catch(err){notice([{text:err.message,type:"error"}]);}
  });
  $("settings-form").addEventListener("submit",async e=>{
    e.preventDefault();
    await action("/api/settings",{
      original_range_miles:$("original-range").value,
      tire_rotation_interval_miles:$("rotation-interval").value,
      tire_rotation_last_odometer:$("rotation-last").value,
      cabin_filter_interval_miles:$("filter-interval").value,
      cabin_filter_last_odometer:$("filter-last").value,
      electricity_rate_kwh:$("elec-rate").value,
      off_peak_rate_kwh:$("offpeak-rate").value,
      off_peak_start_hour:$("offpeak-start").value,
      off_peak_end_hour:$("offpeak-end").value,
      charging_loss_pct:$("charge-loss").value,
      gas_price_per_gal:$("gas-price").value,
      comparison_mpg:$("comp-mpg").value
    });
  });
  load().catch(e=>notice([{text:e.message,type:"error"}]));
}
})();
