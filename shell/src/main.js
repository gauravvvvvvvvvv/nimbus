const $=id=>document.getElementById(id), invoke=(...a)=>window.__TAURI__.core.invoke(...a)
const main=document.querySelector("main"),store=localStorage
async function api(action,data={}){
 const r=JSON.parse(await invoke("model_action",{data:{action,...data}}))
 if(r.error)throw Error(r.error)
 return r
}
const icon=d=>'<svg viewBox="0 0 24 24"><path d="'+d+'"/></svg>'
const paths={Models:"M12 8a4 4 0 1 0 .01 0M12 2v2.5M12 19.5V22M2 12h2.5M19.5 12H22M5 5l1.8 1.8M17.2 17.2 19 19M19 5l-1.8 1.8M6.8 17.2 5 19",Voice:"M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0zM5 11a7 7 0 0 0 14 0M12 18v3M9 21h6",Safety:"M12 3l8 3v6c0 4.5-3.2 7.2-8 9-4.8-1.8-8-4.5-8-9V6z",Doctor:"M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 8v8M8 12h8",About:"M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 11v5M12 8h.01"}
$("settings").innerHTML='<svg viewBox="0 0 24 24"><path d="M4 8h9M17 8h3M4 16h3M11 16h9"/><circle cx="15" cy="8" r="2"/><circle cx="9" cy="16" r="2"/></svg>'
$("stop").innerHTML=icon("M6 6h12v12H6z")
let last="",state={},current={},tab="Models",retry=0,flash="",until=0,phase="idle",audio
const dock=$("dock")
function pinDock(){
 dock.style.left="8px";dock.style.top="8px"
 if(!main.hidden){
  main.style.left="8px"
  main.style.top=(dock.offsetHeight+16)+"px"
  main.style.maxHeight=Math.max(240,screen.availHeight-dock.offsetHeight-48)+"px"
 }
}
function layout(){
 pinDock()
 const regions=[...document.querySelectorAll("#orbit button,#status,#tasks div,#approval,main")].filter(e=>e.offsetWidth).map(e=>{
 const b=e.getBoundingClientRect()
 return [b.x,b.y,b.width,b.height,Math.min(b.height/2,parseFloat(getComputedStyle(e).borderRadius)||0)]})
 const width=Math.ceil(Math.max(120,...regions.map(r=>r[0]+r[2]))+8)
 const height=Math.ceil(Math.max(80,...regions.map(r=>r[1]+r[3]))+8)
 const data={width,height,regions},s=JSON.stringify(data)
 if(last!==s){last=s;invoke("layout",data).catch(()=>last="")}
}
const ro=new ResizeObserver(()=>layout())
for(const el of [document.body,main,dock,$("orbit"),$("tasks"),$("status")])ro.observe(el)
window.onresize=layout
let drag=null
$("cloud-button").addEventListener("pointerdown",e=>{
 drag={x:e.screenX,y:e.screenY,moved:false}
 $("cloud-button").setPointerCapture(e.pointerId)
})
$("cloud-button").addEventListener("pointermove",e=>{
 if(!drag)return
 const dx=e.screenX-drag.x,dy=e.screenY-drag.y
 if(Math.hypot(dx,dy)>4)drag.moved=true
 if(drag.moved){drag.x=e.screenX;drag.y=e.screenY;invoke("nudge",{dx,dy}).catch(()=>{})}
})
$("cloud-button").addEventListener("pointerup",()=>{
 if(drag?.moved)dock.dataset.dragged="1"
 drag=null
})
function sound(){
 if(!$("sounds").checked)return
 audio??=new AudioContext()
 const o=audio.createOscillator(),g=audio.createGain()
 o.frequency.value=600;g.gain.value=$("volume").value*.0006
 g.gain.exponentialRampToValueAtTime(.00001,audio.currentTime+.13)
 o.connect(g).connect(audio.destination);o.start();o.stop(audio.currentTime+.14)
}
function show(text){flash=text;until=Date.now()+2500;$("status").textContent=text}
function bind(el,fn){
 el.onclick=async()=>{el.disabled=true;try{sound();await fn()}catch(e){$("notice").textContent=e.message||String(e);show("Check settings")}finally{el.disabled=false;layout()}}
}
const click=(id,fn)=>bind($(id),fn)
function page(name){
 tab=name;main.hidden=false;$("notice").textContent=""
 document.querySelector("h1").textContent=name
 $("label").textContent=name==="History"?"This session":"Settings"
 for(const e of document.querySelectorAll("section"))e.hidden=e.id!==name
 for(const e of document.querySelectorAll("nav button"))e.classList.toggle("active",e.textContent===name)
 document.querySelector("article").scrollTop=0
 if(name==="Doctor"||name==="Voice")return doctor()
}
for(const [name,path] of Object.entries(paths)){
 const b=document.createElement("button");b.innerHTML=icon(path)+name;document.querySelector("nav").append(b);bind(b,()=>page(name))
}
click("cloud-button",()=>{if(dock.dataset.dragged){delete dock.dataset.dragged;return}$("orbit").classList.toggle("open")})
click("settings",()=>{if(main.hidden)page("Models");else main.hidden=true;layout()})
click("back",()=>{if(tab==="History")return page("Models");main.hidden=true})
click("history",()=>page("History"))
click("quit",()=>invoke("quit_nimbus"))
click("stop",async()=>{await api("stop");show("Stopped")})
click("forget",async()=>{await api("forget");$("notice").textContent="Approvals cleared"})
for(const id of ["yes","no"])click(id,async()=>{await api("answer",{id:state.pending.id,yes:id==="yes"});show(id==="yes"?"Approved":"Declined")})
function options(el,items,value){
 el.replaceChildren(...items.map(([k,v])=>new Option(v,k)))
 if(items.some(x=>x[0]===value))el.value=value
}
const provider=$("provider"),model=$("model")
options(provider,Object.entries({chatgpt:"ChatGPT",claude:"Claude",openai:"OpenAI",anthropic:"Anthropic",gemini:"Gemini",openrouter:"OpenRouter",local:"Local server",custom:"OpenAI compatible"}))
function change(){
 const p=provider.value,same=p===current.provider
 $("login").hidden=!["chatgpt","claude"].includes(p)
 $("key").hidden=!$("login").hidden||p==="local"
 $("base").hidden=!["local","custom"].includes(p)
 $("base").value=same?current.baseUrl:"";$("code").hidden=true;$("code").value=$("key").value=""
 options(model,same?[[current.model,current.model]]:[])
 document.querySelector("details").hidden=true
 $("current").textContent=current.model?"Active · "+current.model:"Choose a provider and refresh models"
}
provider.onchange=change
const choice=()=>({provider:provider.value,key:$("key").value,baseUrl:$("base").value,model:model.value})
async function fetchModels(){
 const data=choice();$("notice").textContent="Checking available models…"
 const r=await api("list",data)
 if(provider.value!==data.provider)return
 options(model,r.choices.map(x=>[x.id,x.id]),data.model)
 $("excluded").textContent=r.excluded.join("\n")
 document.querySelector("details").hidden=!r.excluded.length
 $("notice").textContent=r.choices.length+" screen models available"
}
click("fetch",fetchModels)
click("login",async()=>{
 const p=provider.value,login=op=>api("login",{route:"/login/"+p+"/"+op,code:$("code").value})
 if($("code").hidden){
 await login("start");$("notice").textContent="Finish signing in in your browser"
 if(p==="claude"){$("code").hidden=false;return}
 await login("wait")
 }else await login("complete")
 if(provider.value===p)await fetchModels()
})
click("save",async()=>{
 if(!model.value)return fetchModels()
 $("notice").textContent="Connecting…"
 current=await api("save",choice());$("key").value=""
 $("current").textContent="Active · "+current.model;$("notice").textContent="Connected"
})
async function doctor(){
 const d=await api("doctor")
 options($("device"),[["","Windows default"],...d.inputs.map(x=>[x.name,x.name])],store.device)
 $("checks").replaceChildren(...Object.entries(d.checks).map(([k,v])=>{const e=document.createElement("label");e.textContent=k;const s=document.createElement("span");s.textContent=v?"Ready":"Check setup";e.append(s);return e}))
}
click("check",doctor)
$("device").onchange=async()=>{try{await api("device",{device:$("device").value});store.device=$("device").value;$("notice").textContent="Input changed"}catch(e){$("notice").textContent=e.message;doctor()}}
$("sounds").checked=store.sounds!=="false";$("volume").value=store.volume||35
$("sounds").onchange=()=>store.sounds=$("sounds").checked
$("volume").onchange=()=>{store.volume=$("volume").value;sound()}
$("auto").checked=store.consent==="yes"
async function start(){retry=Date.now()+6000;await api("start",{device:store.device||""})}
$("auto").onchange=()=>{store.consent=$("auto").checked?"yes":"no";if($("auto").checked)start().catch(e=>show(e.message))}
click("mic",async()=>{
 if(state.ended){if(store.consent===undefined){await page("Voice");$("notice").textContent="Enable Listen on launch to allow microphone access and desktop control.";return}await start()}
 else await api("mute",{muted:!state.muted})
})
const phases={idle:"#e8899c",listening:"#e8899c",thinking:"#d9899a",working:"#d9899a",speaking:"#e8899c",waiting:"#e0b3bc",approval:"#7dbea8",denial:"#d97886",done:"#7dbea8",error:"#d97886",opening:"#d9899a",typing:"#d9899a"}
let previous="",historyId=""
async function poll(){
 try{
 const v=state=await api("poll")
 if(v.ended&&$("auto").checked&&Date.now()>retry)await start()
 const off=v.ended||v.muted
 $("mic").classList.toggle("off",!!off);$("mic").innerHTML=icon(paths.Voice+(off?"M3 3L21 21":""))
 $("mic").title=off?"Enable microphone":"Mute microphone"
 $("level").value=v.level||0
 const key=JSON.stringify([v.tasks,v.history[0]?.id])
 if(key!==previous){
 previous=key
 $("tasks").replaceChildren(...v.tasks.map(t=>{const e=document.createElement("div");e.append(document.createElement("i"),t.name.slice(0,38),document.createElement("br"),t.step);return e}))
 $("History").replaceChildren(...v.history.map(t=>{const p=document.createElement("p");p.textContent=t.name+" · "+t.step;return p}))
 if(!v.history.length)$("History").textContent="No commands yet"
 if(v.history.length&&v.history[0].id!==historyId){historyId=v.history[0].id;show(v.history[0].step)}
 }
 $("approval").hidden=!v.pending;$("question").textContent=v.pending?.summary||""
 const note=Date.now()<until&&(v.tasks.length? /^(Approved|Declined|Stopped)$/.test(flash):flash)?flash:""
 const status=v.pending?"Confirm action":note||v.note||v.tasks[0]?.step||v.reason||(off?"Microphone off":v.speech?"Hearing you":v.listening?"Listening":"Connecting microphone")
 $("status").textContent=status
 phase=/^Opening/.test(status)?"opening":/^Typing/.test(status)?"typing":v.pending||note==="Approved"?"approval":note==="Declined"?"denial":status==="Done"||status==="Opened"||status==="Typed"?"done":/failed|limit|unavailable|No action|Didn't catch/i.test(status)?"error":v.speech?"speaking":v.tasks.length?(/Reading|Checking/.test(status)?"thinking":"working"):off?"idle":"listening"
 $("cloud-button").className=phase;document.documentElement.style.setProperty("--accent",phases[phase]);document.documentElement.style.setProperty("--voice",String(Math.min(1,(v.level||0)/45)))
 }catch(e){$("status").textContent=e.message||"Reconnecting…"}
 setTimeout(poll,135)
}
api("current").then(p=>{current=p;if(p.provider)provider.value=p.provider;change()}).catch(e=>show(e.message))
$("orbit").classList.add("open")
layout()
poll()
