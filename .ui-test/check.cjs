const {JSDOM}=require("jsdom");
const fs=require("node:fs"),assert=require("node:assert");
const win=new JSDOM(fs.readFileSync("shell/index.html","utf8"),{runScripts:"outside-only",url:"http://tauri.localhost"}).window;
const calls=[], $=id=>win.document.getElementById(id);
win.__TAURI__={core:{invoke:async (cmd,args)=>{
 calls.push(cmd);
 if(cmd==="model_action")return JSON.stringify({provider:"muse",model:"muse",baseUrl:""});
 if(cmd==="pairing_decide")return JSON.stringify({ok:true,approved:args.approve});
}}};
win.fetch=async url=>({ok:true,json:async()=>url.endsWith("pairing-pending")?{pending:{id:"mock-req",source:"relay",requested_scopes:["observe","planner","guide","dry-run"]}}:{ok:true}});
win.matchMedia=()=>({matches:false});
win.structuredClone=structuredClone;win.eval(fs.readFileSync("shell/src/main.js","utf8"));
(async()=>{
 await new Promise(r=>setTimeout(r,120));
 assert.equal($("model-current").textContent,"Using Muse");
 assert.equal($("confirm-pill").classList.contains("hidden"),false);
 $("confirm-now").click();
 await new Promise(r=>setTimeout(r,1100));
 assert.equal(calls.filter(v=>v==="attention").length,1);
 assert.equal(calls.filter(v=>v==="pairing_decide").length,1);
 assert.equal($("confirm-pill").classList.contains("hidden"),true);
 win.document.querySelector('[data-source="chatgpt"]').click();
 assert($("picker-other").classList.contains("hidden"));
 assert.equal($("connect-service").textContent,"Sign in with ChatGPT");
 win.document.querySelector('[data-source="more"]').click();
 assert.equal($("key-field").hidden,false);
 assert.equal($("server-field").hidden,true);
 $("set-api-key").value="fixture";
 $("set-provider").value="local";$("set-provider").dispatchEvent(new win.Event("change"));
 assert.equal($("set-api-key").value,"");
 assert($("key-field").hidden);
 console.log("Picker and duplicate notification tests passed");win.close()
})().catch(e=>{win.close();console.error(e);process.exitCode=1});


