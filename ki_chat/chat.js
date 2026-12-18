const failedTurn=t=>!!t&&(!!t.error||!t.answer?.trim()||/^(?:unable to get response[.!]?$|api error:)/i.test(t.answer.trim()))
const airQuestion='Wie viel Strom hat die Ochsner Air Hawk heute verbraucht?'
const airPrompt=airQuestion+' Lies ausschließlich den heutigen Zählerstand von sensor.ots_air_hawk_energy_kwh_day in kWh. Falls kein Wert verfügbar ist, sage das direkt.'
async function fetchJSON(route,body){
  const res=await fetch('./'+route,{method:body?'POST':'GET',headers:{'X-ChatHA':'1','Content-Type':'application/json'},
    body:body?JSON.stringify(body):undefined,signal:AbortSignal.timeout(35000),cache:'no-store'})
  if(!res.ok)throw Error('ChatHA HTTP '+res.status+' · Seite neu laden')
  return res.json()
}
const icons={
  plus:'M12 5v14M5 12h14',refresh:'M20 5v6h-6M20 11a8 8 0 1 0-1 6',
  magnify:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6',
  'dock-left':'M3 4h18v16H3zM9 4v16','pencil-outline':'M4 16L17 3l4 4L8 20l-5 1zM14 6l4 4',
  'trash-can-outline':'M3 6h18M6 6l1 15h10l1-15M9 6V3h6v3M10 10v7m4-7v7',
  'chevron-down':'M6 9l6 6 6-6','arrow-up':'M12 20V4m-7 7 7-7 7 7',
  creation:'M10 4l2.4 6.6L19 13l-6.6 2.4L10 22l-2.4-6.6L1 13l6.6-2.4zM19 1v6m-3-3h6',
  'lightning-bolt-outline':'M14 2 4 14h7l-1 8 10-13h-7z',
  'layers-outline':'M2 8l10-5 10 5-10 5zM2 12l10 5 10-5M2 16l10 5 10-5',
  'view-dashboard-outline':'M3 3h7v10H3zM14 3h7v6h-7zM14 13h7v8h-7zM3 17h7v4H3z'
}
customElements.define('ha-icon',class extends HTMLElement{
  set icon(v){this.setAttribute('icon',v)}
  connectedCallback(){
    const path=icons[this.getAttribute('icon')?.slice(4)]||''
    this.innerHTML='<svg style="width:var(--mdc-icon-size);height:var(--mdc-icon-size)" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+path+'"/></svg>'
  }
})
const plain=v=>v===undefined?'':typeof v==='string'?v:JSON.stringify(v,(k,x)=>x&&typeof x==='object'&&!Array.isArray(x)?Object.fromEntries(Object.entries(x).sort(([a],[b])=>a<b?-1:1)):x,2)
// Line diff: removed lines, added lines and unchanged context.
function diffView(before,after){
  const a=before===undefined?[]:plain(before).split('\n'),b=plain(after).split('\n'),box=document.createElement('div')
  box.className='diff'
  const len=Array.from({length:a.length+1},()=>new Uint16Array(b.length+1))
  for(let i=a.length-1;i>=0;i--)for(let j=b.length-1;j>=0;j--)len[i][j]=a[i]===b[j]?len[i+1][j+1]+1:Math.max(len[i+1][j],len[i][j+1])
  const add=(sign,text,cls='')=>{const d=document.createElement('div');d.className=cls;d.textContent=sign+' '+text;box.append(d)}
  let i=0,j=0
  while(i<a.length||j<b.length){
    if(i<a.length&&j<b.length&&a[i]===b[j]){add(' ',a[i++]);j++}
    else if(i<a.length&&(j===b.length||len[i+1][j]>=len[i][j+1]))add('−',a[i++],'old')
    else add('+',b[j++],'new')
  }
  return box
}
class KIChat extends HTMLElement {
  constructor(){
    super()
    this.attachShadow({mode:'open'})
    this.chats={}; this.key=''; this.drafts={}
    this.shadowRoot.innerHTML=`
<style>
:host{display:block;height:100vh;height:100dvh;font:14px/1.55 system-ui;color:var(--primary-text-color);--base:var(--card-background-color,#fff);--dim:var(--secondary-text-color);--line:color-mix(in srgb,currentColor 12%,transparent);--soft:color-mix(in srgb,currentColor 6%,transparent);--teal:#0a8277;--mint:color-mix(in srgb,#19b39c 14%,var(--base));background:var(--base)}
*{box-sizing:border-box}[hidden]{display:none!important}
main,section,header,footer,.row,#agent,summary,.composer{display:flex}
main{height:100%;overflow:hidden;position:relative}
section{min-width:0;flex:1;flex-direction:column;container-type:inline-size}
button,select,input,textarea{font:inherit;color:inherit;background:transparent;border:0;min-width:0}
button,select,summary{cursor:pointer}
button,select,input{font-size:13px;border-radius:8px;padding:6px 9px}
button,.row,header,summary,#agent{align-items:center;gap:7px}
button{display:inline-flex;justify-content:center;line-height:20px}
button:hover,summary:hover,select:hover{background:var(--soft)}
button:disabled{opacity:.42;cursor:default}
:focus-visible{outline:2px solid #269d91;outline-offset:1px}
ha-icon{--mdc-icon-size:17px;display:inline-flex;flex:none}
.icon{padding:6px;width:32px;height:32px;flex:none;color:var(--dim)}
#del:hover{color:#d25550}
aside{width:clamp(210px,21vw,264px);padding:14px 11px;background:color-mix(in srgb,currentColor 3%,var(--base));border-right:1px solid var(--line);overflow:auto}
#new{flex:1;background:var(--base);box-shadow:0 1px 3px #0001;border:1px solid var(--line);font-weight:550}
#new:hover,.selected{background:var(--mint)}
.search{margin:12px 0 22px;padding:0 8px;gap:0;color:var(--dim);border-radius:8px;background:var(--soft)}
input{width:100%;color:var(--primary-text-color)}
.caption{font-size:11px;letter-spacing:.08em;text-transform:uppercase;font-weight:600;color:var(--dim);margin:0 9px 7px}
.name{display:block;text-align:left;width:100%;margin-bottom:3px;padding:8px 10px}
.name,header b,#agentName,#modelSummary{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.choices{display:flex;gap:12px;align-items:center;color:var(--dim);font-size:12px;flex-wrap:wrap}.choices select{max-width:min(100%,360px)}.choices label{display:flex;align-items:center;gap:5px}.choices input{width:auto}.stream{white-space:pre-wrap;overflow-wrap:anywhere}.tokens{margin-top:8px}small,#info{display:block;color:var(--dim);font-size:12px}
.name small{font-size:11px;margin-top:3px}
header{border-bottom:1px solid var(--line);padding:9px 18px 9px 10px;gap:3px;position:relative;z-index:1}
header b{flex:1;margin:0 6px;font-weight:600}
.status{margin-left:10px;max-width:56%;min-width:0;font-size:12px;line-height:18px}
#agent,summary{justify-content:flex-end;gap:6px}
#agent{padding-right:5px}
#agent::before{content:"";width:7px;height:7px;border-radius:50%;background:var(--dot,#d89a35);flex:none}
#agent[data-state=ready]{--dot:#23b583}
#agent[data-state=waiting]{--dot:#469be9}
#agent[data-state=error]{--dot:#ed6464}
#agentName{font-weight:600}
#agentStatus,#elapsed,summary{color:var(--dim);white-space:nowrap}
#elapsed{font-variant-numeric:tabular-nums}
#elapsed:empty{display:none}
summary{border-radius:5px;padding:1px 4px;font-size:11px;gap:3px}
summary::-webkit-details-marker{display:none}
summary ha-icon{--mdc-icon-size:14px}
details[open] summary ha-icon{transform:rotate(180deg)}
#modelDetails{position:absolute;right:12px;top:calc(100% + 5px);width:min(340px,95%);white-space:pre-line;overflow-wrap:anywhere;line-height:1.9;padding:12px 16px;border:1px solid var(--line);border-radius:12px;background:var(--base);box-shadow:0 8px 32px #0002;max-height:45vh;overflow:auto}
#modelText::first-line{font-weight:600}#testResult{border-bottom:1px solid var(--line);padding-bottom:9px;margin-bottom:9px;line-height:1.7}#testResult .ok{color:#1fa583}#testResult .bad{color:#d25550}#test{font-size:12px;padding:3px 10px;border:1px solid var(--line)}
#body{flex:1;overflow:auto;padding:24px;min-height:0}
article,footer,#info{width:100%;max-width:808px;margin:0 auto}
article{overflow-wrap:anywhere;white-space:pre-wrap;padding-bottom:30px;font-size:15px;line-height:1.65}
.failure{padding:10px 13px;border-left:3px solid #d98454;background:var(--soft);border-radius:4px 10px 10px 4px;font-size:14px}
.failure button{margin-top:7px;display:flex;background:var(--soft)}
.meter{margin-top:12px;padding:12px 14px;border:1px solid var(--line);border-radius:12px;font-size:14px}
.meter strong{font-size:20px;display:block}
article small{font-weight:600;margin-bottom:5px}
.q{width:fit-content;max-width:88%;margin:0 0 20px auto;background:var(--soft);border-radius:15px 15px 4px 15px;padding:10px 15px}
pre{background:#172229;color:#e0f7f4;padding:14px;border-radius:10px;overflow:auto;white-space:pre;font:13px/1.6 monospace}
pre button{float:right;background:#25434c;color:white;font:12px system-ui}
code{background:#8882;border-radius:5px;padding:2px 4px}
#body:has(.empty){display:flex;flex-direction:column}
.empty{margin:auto;max-width:100%;width:440px;padding:16px 0;text-align:center}
.mark{display:inline-grid;place-items:center;width:44px;height:44px;background:var(--mint);border-radius:14px;color:color-mix(in srgb,#12ab97 80%,currentColor)}
.mark ha-icon{--mdc-icon-size:25px}
h2{font-size:clamp(21px,4cqw,26px);font-weight:600;letter-spacing:-.03em;margin:10px 0 8px}
select{max-width:100%;color:var(--dim);background:var(--base);padding:4px 8px}
.empty button{width:100%;justify-content:flex-start;text-align:left;gap:12px;padding:10px 12px;border-bottom:1px solid var(--line);border-radius:0}
.empty button:first-of-type{margin-top:24px}
.empty button:last-child{border:0}
.empty button ha-icon{color:var(--dim)}
.empty button::after{content:"↗";margin-left:auto;color:var(--dim)}
footer{flex-direction:column;padding:8px 20px max(12px,env(safe-area-inset-bottom));gap:7px}
.composer{align-items:flex-end;gap:8px;border:1px solid color-mix(in srgb,currentColor 18%,transparent);border-radius:16px;padding:10px 11px 10px 15px;box-shadow:0 3px 14px #0000000a}
.composer:focus-within{border-color:var(--teal)}
textarea{flex:1;font-size:15px;resize:none;min-height:34px;max-height:32vh;overflow-y:auto;outline:none!important;padding:5px 0}
.meta{display:flex;align-items:center;gap:8px;margin-top:8px;flex-wrap:wrap}.meta small{margin:0}.meta button{font-size:12px;padding:2px 8px;color:var(--dim);border:1px solid var(--line)}#working{display:flex;align-items:center;gap:10px;width:100%;padding:7px 8px 7px 14px;border-radius:12px;background:var(--mint);font-size:13px;min-height:40px}#working i{width:15px;height:15px;flex:none;border:2px solid var(--line);border-top-color:var(--teal);border-radius:50%;animation:spin .9s linear infinite}#workText{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-variant-numeric:tabular-nums}#stop{padding:3px 12px;background:var(--base);border:1px solid var(--line)}#stop:hover{color:#d25550}
.live{display:flex;align-items:center;gap:9px;color:var(--dim);font-size:13px}.live i{width:14px;height:14px;flex:none;border:2px solid var(--line);border-top-color:var(--teal);border-radius:50%;animation:spin .9s linear infinite}@keyframes spin{to{transform:rotate(1turn)}}@media(prefers-reduced-motion:reduce){.live i{animation-duration:4s}}.log summary::before,.calls summary::before{content:"▸"}.log[open] summary::before,.calls[open] summary::before{content:"▾"}.log{margin:6px 0 10px;font-size:12px;color:var(--dim)}.log summary{justify-content:flex-start;width:fit-content}.log div{white-space:pre-wrap;max-height:240px;overflow:auto;padding:8px 11px;margin-top:4px;border-left:2px solid var(--line);background:var(--soft);line-height:1.5}
.proposal{white-space:normal;margin-top:14px;padding:13px 15px;border:1px solid var(--line);border-radius:12px;font-size:14px}.proposal p{margin:4px 0 8px}.proposal h4{margin:12px 0 4px;font:600 12px ui-monospace,monospace}.diff{font:12px/1.55 ui-monospace,monospace;white-space:pre-wrap;max-height:320px;overflow:auto;border:1px solid var(--line);border-radius:8px}.diff div{padding:0 9px}.diff .old{background:#d2555026}.diff .new{background:#19b39c26}.warn{color:#c0702f}.proposal .act{margin-top:12px;border:1px solid var(--line)}.proposal .apply{background:var(--teal);color:#fff}.proposal .apply:hover{background:#096e65}
.calls{margin-top:8px;font-size:12px;color:var(--dim)}.calls summary{justify-content:flex-start;width:fit-content}.calls div{white-space:pre-line;padding:4px 8px;border-left:2px solid var(--line);margin-top:4px}article a{color:var(--teal);text-decoration:underline}
#send{background:var(--teal);color:white;border-radius:10px;width:34px;height:34px}
#send:hover{background:#096e65}
#send ha-icon{--mdc-icon-size:20px}
footer small{text-align:center;font-size:11px}
#info{padding:0 22px}
@container(max-width:540px){header{padding:8px 6px;flex-wrap:wrap}.status{max-width:100%;width:100%;margin:0}#body{padding:14px}footer{padding-inline:12px}textarea{font-size:16px}.empty button{padding-inline:4px}}
@media(max-width:760px){aside{position:absolute;inset:0 auto 0 0;z-index:2;width:min(280px,86%);box-shadow:0 0 0 100vw #0004}.icon{width:36px;height:36px}}
</style>
<main><aside hidden><div class="row"><button id="new"><ha-icon icon="mdi:plus"></ha-icon>Neuer Chat</button>
<button class="icon" id="refresh" title="Aktualisieren" aria-label="Aktualisieren"><ha-icon icon="mdi:refresh"></ha-icon></button></div>
<label class="row search"><ha-icon icon="mdi:magnify"></ha-icon><input type="search" placeholder="Chats durchsuchen" aria-label="Chats durchsuchen"></label>
<div class="caption">Verlauf <span id="usage" style="float:right;letter-spacing:0;text-transform:none"></span></div><div id="list"></div></aside>
<section><header>
<button class="icon" id="menu" title="Chats ein- oder ausblenden" aria-label="Chats"><ha-icon icon="mdi:dock-left"></ha-icon></button><b>ChatHA</b>
<button class="icon" hidden id="rename" title="Umbenennen" aria-label="Umbenennen"><ha-icon icon="mdi:pencil-outline"></ha-icon></button>
<button class="icon" hidden id="del" title="Löschen" aria-label="Löschen"><ha-icon icon="mdi:trash-can-outline"></ha-icon></button>
<div class="status"><div id="agent"><span id="agentName"></span><span id="agentStatus" role="status"></span><span id="elapsed" role="timer"></span></div>
<details id="models"><summary><span id="modelSummary">PGX · Lade Modellstatus …</span><ha-icon icon="mdi:chevron-down"></ha-icon></summary><div id="modelDetails"><div id="testResult" hidden></div><div id="modelText"></div></div></details></div></header>
<div id="body"></div><div id="info" role="status"></div>
<footer><div id="working" hidden><i></i><span id="workText"></span><button id="stop">Stopp</button></div><div class="composer"><textarea rows="2" maxlength="24000" placeholder="Nachricht schreiben …" aria-label="Nachricht"></textarea>
<button id="send" class="icon" title="Senden" aria-label="Senden"><ha-icon icon="mdi:arrow-up"></ha-icon></button></div>
<div class="choices"><select id="mode" aria-label="Chatmodus"><option value="tools" selected>Ollama + HA-Werkzeuge</option><option value="ollama">Ollama direkt</option><option value="ha">HA-MCP</option></select>
<select id="ollama" aria-label="Ollama-Modell" hidden></select><button id="test" hidden>Modell testen</button></div></footer></section></main>
`
    const $=this.$=s=>this.shadowRoot.querySelector(s)
    const mobile=()=>matchMedia('(max-width:760px)').matches
    $('aside').hidden=mobile()
    $('#menu').onclick=()=>{$('aside').hidden=!$('aside').hidden}
    $('section').onclick=e=>{if(![$('#models'),$('#test')].some(x=>e.composedPath().includes(x)))$('#models').open=false;if(mobile()&&!e.composedPath().includes($('#menu'))) $('aside').hidden=true}
    this.onkeydown=e=>{if(e.key==='Escape'){$('#models').open=false;if(mobile())$('aside').hidden=true}}
    $('#new').onclick=()=>this.open('')
    $('#refresh').onclick=()=>this.request('list')
    $('#mode').onchange=()=>{this.sendFailed=false;this.updateAgent()}
    $('#ollama').onchange=()=>{this.selectedModel=$('#ollama').value;this.updateAgent()}
    $('input').oninput=()=>this.list()
    $('#rename').onclick=()=>{const text=prompt('Chatname',this.chats[this.key].title);if(text?.trim())this.request('rename',{text})}
    $('#del').onclick=()=>{if(confirm('Diesen Verlauf dauerhaft löschen?'))this.request('delete')}
    $('#send').onclick=()=>{
      const text=$('textarea').value.trim()
      if(text&&!this.busy)this.request('send',{text,model:$('#ollama').value,mode:$('#mode').value})
    }
    $('#test').onclick=()=>this.testModel()
    $('#stop').onclick=async()=>{
      const key=this.key
      this.stopping=key;this.renderWorking()
      try{const d=await fetchJSON('chat',{op:'cancel',chat:key});if(d.code)throw d}
      catch(e){this.stopping=null;this.renderWorking();$('#info').textContent=e.message||String(e)}
    }
    $('textarea').oninput=()=>this.resize()
    $('textarea').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&!mobile()){e.preventDefault();$('#send').click()}}
  }

  resize(){
    const field=this.$('textarea')
    field.style.height='auto'
    field.style.height=field.scrollHeight+'px'
  }
  async pollModels(){
    clearTimeout(this.modelTimer)
    if(!this.isConnected||document.hidden||this.polling)return
    this.polling=true
    try{
      await Promise.all([
        fetchJSON('models').then(d=>this.renderModels(d)).catch(()=>this.renderModels({status:'offline'})),
        fetchJSON('status').then(d=>{
          Object.assign(this.h,d)
          this.updateAgent()
        }).catch(()=>{this.h.connected=false;this.updateAgent()})
      ])
    }finally{
      this.polling=false
      if(this.isConnected&&!document.hidden)
        this.modelTimer=setTimeout(()=>this.pollModels(),this.pending?.size?8000:30000)
    }
  }
  async testModel(){
    const $=this.$,box=$('#testResult'),model=$('#ollama').value
    const show=(text,cls)=>{const d=document.createElement('div');d.textContent=text;if(cls)d.className=cls;box.append(d)}
    const render=(state,note)=>{
      box.replaceChildren();show('Test · '+(model||'kein Modell'))
      for(const r of state.rows)show((r.ok?'✓ ':'✗ ')+r.label+': '+r.detail,r.ok?'ok':'bad')
      if(state.running)show('… '+state.running)
      if(note)show(note,'bad')
    }
    let state={running:'Start',rows:[]},errors=0
    this.testing=true;this.updateAgent();box.hidden=false;$('#models').open=true;render(state)
    try{
      const started=await fetchJSON('chat',{op:'test',model})
      if(started.code)throw Error(started.message)
      while(state.running&&this.isConnected){
        await new Promise(done=>setTimeout(done,700))
        try{state=await fetchJSON('test');errors=0;render(state)}catch(e){if(++errors>4)throw e}
      }
    }catch(e){render({...state,running:null},e.message||String(e))}
    finally{this.testing=false;this.updateAgent()}
  }
  renderModels(data){
    const $=this.$, summary=$('#modelSummary'), details=$('#modelText')
    const gb=n=>(n/1e9).toLocaleString('de-DE',{maximumFractionDigits:1})+' GB'
    const models=data?.models
    if(data?.status!=='ok'||!Array.isArray(models)){
      summary.textContent='PGX · '+({
        service:'Statusdienst nicht verfügbar',denied:'Zugriff verweigert',
        offline:'Ollama nicht erreichbar',http:'Ollama HTTP '+data?.code
      }[data?.status]||'Ungültige Antwort')
      details.textContent=data?.status==='service'?'Ollama-Verbindung prüfen.':'Die nächste Abfrage erfolgt automatisch.'
      return
    }
    const count=data.count??models.length
    const names=models.length?models[0].name+(count>1?' + '+(count-1):''):'Kein Modell geladen'
    const total=count===models.length&&models.length&&models.every(m=>Number.isFinite(m.size))?
      ' · '+gb(models.reduce((sum,m)=>sum+m.size,0)):''
    summary.textContent='PGX · '+names+total
    const lines=['Ollama · '+new Date().toLocaleTimeString('de-DE')]
    for(const m of models){
      const parts=[m.name,m.quant]
      if(Number.isFinite(m.size))parts.push(gb(m.size)+' Modell')
      if(Number.isFinite(m.size_vram))parts.push(gb(m.size_vram)+' im GPU-Speicher')
      if(m.context_length)parts.push('Kontext: '+m.context_length.toLocaleString('de-DE')+' Tokens')
      lines.push(parts.filter(Boolean).join('\n'))
    }
    if(count>models.length)lines.push('Weitere geladene Modelle: '+(count-models.length))
    details.textContent=lines.join('\n')
  }
  connectedCallback(){
    if(!this.h){
      this.h={models:[],connected:false}
      this.open('')
      this.request('list')
    }
    this.scheduleList()
    this.onVisibility=()=>{this.pollModels();this.scheduleList()}
    document.addEventListener('visibilitychange',this.onVisibility)
    this.pollModels()
    if(this.sentAt!=null)this.startTimer()
  }
  disconnectedCallback(){
    this.closeStream()
    clearInterval(this.timer)
    clearInterval(this.waitTimer);this.waitTimer=null
    clearTimeout(this.retryList)
    clearTimeout(this.modelTimer)
    document.removeEventListener('visibilitychange',this.onVisibility)
  }
  startTimer(){
    clearInterval(this.timer)
    const tick=()=>{this.$('#elapsed').textContent=Math.floor((performance.now()-this.sentAt)/1000)+' s';this.renderWorking()}
    tick()
    this.timer=setInterval(tick,1000)
  }
  updateAgent(){
    const $=this.$, select=$('#ollama'), models=this.h.models
    const signature=JSON.stringify(models)
    if(select.dataset.models!==signature){
      select.replaceChildren(...models.map(name=>new Option(name,name)))
      select.dataset.models=signature
    }
    const chat=this.chats[this.key], last=chat?.turns.at(-1)
    const preferred=this.selectedModel||chat?.model
    const id=models.includes(preferred)?preferred:models.find(name=>name==='qwen4:35b-a3b')||models[0]||''
    select.value=id
    const direct=$('#mode').value!=='ha', tools=$('#mode').value==='tools'
    const available=direct?!!id&&this.h.connected:true
    select.hidden=$('#test').hidden=!direct
    $('#test').disabled=!!this.testing||!!this.busy||!!this.pending?.size
    let state='ready', label=tools?'Ollama + HA bereit':direct?'Ollama bereit':'HA-Agent ausgewählt'
    if(this.otherRequest||this.pending?.has(this.key)||this.sentAt!=null){state='waiting';label='Anfrage läuft'}
    else if(!available){state='error';label='Ollama nicht verfügbar'}
    else if(this.sendFailed||failedTurn(last)){state='error';label='Antwort fehlt'}
    else if(last?.answer)label='Antwort erhalten'
    const name=direct?id||'Ollama':'HA-MCP'
    if(this.sentAt==null){
      if(this.pending?.has(this.key)){
        this.waitingSince=Date.parse(chat?.updated)||Date.now()
        if(!this.waitTimer)this.waitTimer=setInterval(()=>this.updateAgent(),1000)
        $('#elapsed').textContent=Math.max(0,Math.floor((Date.now()-this.waitingSince)/1000))+' s'
      }else{
        clearInterval(this.waitTimer);this.waitTimer=null;$('#elapsed').textContent=''
      }
    }
    if($('#agentName').textContent!==name)$('#agentName').textContent=name
    if($('#agentStatus').textContent!==label)$('#agentStatus').textContent=label
    if($('#agent').dataset.state!==state)$('#agent').dataset.state=state
    $('#agent').title=id||''
    const blocked=!!this.otherRequest||!!this.pending?.has(this.key)
    $('#send').disabled=!!this.busy||blocked||!available
    $('#rename').disabled=$('#del').disabled=!!this.busy||blocked
    select.disabled=!!this.busy||!select.length
    $('#mode').disabled=!!this.busy||blocked
    this.renderWorking()
  }
  scheduleList(){
    clearTimeout(this.retryList)
    if(this.isConnected&&!document.hidden&&(this.otherRequest||this.pending?.size))
      this.retryList=setTimeout(()=>this.request('list'),2500)
  }
  async request(op,extra={}){
    if(this.busy)return
    const $=this.$, origin=this.key, field=$('textarea')
    clearTimeout(this.retryList)
    this.busy=true
    if(!this.otherRequest&&(op!=='list'||!this.loaded))$('#info').textContent=op==='send'?'':op==='list'?'Lade …':'Speichere …'
    if(op==='send'){
      this.sentAt=performance.now()
      this.startTimer()
      this.pollModels()
    }
    this.updateAgent()
    field.disabled=op!=='list'
    try{
      const data=await fetchJSON('chat',{op,chat:origin,revision:this.otherRequest?null:this.revision,...extra})
      if(data.unchanged){$('#info').textContent='';return}
      if(data.code)throw data
      this.otherRequest=false
      this.pending=new Set(data.pending||[])
      this.revision=data.revision
      $('#usage').textContent=Math.ceil(data.used/1024)+' / '+data.limit/1024+' KiB'
      this.loaded=true
      this.chats=data.chats
      if(['send','delete'].includes(op)){field.value='';this.resize()}
      $('#info').textContent=''
      this.busy=false
      if(op==='list'&&this.key&&data.active===this.key&&this.chats[this.key]&&
          this.wasPending===this.pending.has(this.key)&&this.persisted===JSON.stringify(this.chats[this.key])){
        this.list()
      }else if(op==='list'&&!this.key&&$('.empty')){
        this.list()
        this.sendFailed=false
      }else this.open(this.chats[data.active]?data.active:'')
    }catch(e){
      if(e.code==='busy'||/anfrage läuft noch/i.test(e.message||'')){
        this.otherRequest=true
        this.list()
        this.sendFailed=false
        $('#info').textContent='Eine Anfrage läuft. Der Verlauf aktualisiert sich automatisch. Dein Entwurf bleibt erhalten.'
      }else if(op!=='list'||e.code!=='limit'){
        if(op==='send'&&e.code!=='limit')this.sendFailed=true
        $('#info').textContent=(e.message||String(e))+(op==='send'&&e.code!=='limit'?' Vor erneutem Senden aktualisieren.':'')
      }
    }finally{
      clearInterval(this.timer)
      this.sentAt=null
      if(op==='send')this.pollModels()
      $('#elapsed').textContent=''
      this.busy=false
      field.disabled=false
      this.updateAgent()
      this.scheduleList()
      this.watchStream()
    }
  }
  list(){
    const $=this.$, box=$('#list'),q=$('input').value.toLowerCase()
    box.replaceChildren()
    if(!Object.keys(this.chats).length){
      const note=document.createElement('small')
      note.textContent=this.otherRequest?'Verlauf wird geladen …':this.loaded?'Noch keine Chats':'Lade Verlauf …'
      box.append(note)
    }
    for(const [id,c] of Object.entries(this.chats).sort((a,b)=>(b[1].updated||'').localeCompare(a[1].updated||''))){
      if(![c.title,...c.turns.flatMap(t=>[t.question,t.answer])].join(' ').toLowerCase().includes(q))continue
      const btn=document.createElement('button')
      btn.className='name'+(this.key===id?' selected':'')
      btn.textContent=btn.title=c.title
      const d=document.createElement('small')
      const date=new Date(c.updated||NaN)
      d.textContent=(isNaN(date)?'':date.toLocaleDateString('de-DE')+' · ')+c.turns.length+(c.turns.length===1?' Frage':' Fragen')
      if(this.pending?.has(id))d.textContent='Anfrage läuft …'
      btn.append(d);btn.onclick=()=>this.open(id);box.append(btn)
    }
  }
  open(id){
    if(this.busy)return
    const $=this.$,c=this.chats[id],box=$('#body')
    this.drafts[this.key]=$('textarea').value
    if(id!==this.key){
      this.selectedModel=null
    }
    this.key=id
    $('textarea').value=this.drafts[id]||''
    this.resize()
    if(matchMedia('(max-width:760px)').matches)$('aside').hidden=true
    this.list()
    $('#models').open=false
    $('header b').textContent=c?.title||'ChatHA'
    $('#rename').hidden=$('#del').hidden=!c
    this.persisted=JSON.stringify(c)
    this.wasPending=!!this.pending?.has(id)
    this.streamBox=null
    if(this.streamKey!==id)this.closeStream()
    box.replaceChildren()
    if(!c){
      box.innerHTML='<div class="empty"><span class="mark"><ha-icon icon="mdi:creation"></ha-icon></span><h2>Was möchtest du wissen?</h2></div>'
      for(const [i,q] of [airQuestion,'Welche NSPanel-Blueprints sind aktiv? Nur prüfen.','Welche Lichter sind gerade an?'].entries()){
        const b=document.createElement('button');const icon=document.createElement('ha-icon')
        icon.icon=['mdi:lightning-bolt-outline','mdi:layers-outline','mdi:creation'][i]
        b.append(icon,q);b.onclick=()=>{$('textarea').value=i===0?airPrompt:q;this.resize();this.updateAgent();$('textarea').focus()};$('.empty').append(b)
      }
    }else for(const t of c.turns){
      const a=document.createElement('article')
      a.innerHTML='<div class="q"></div><small></small>'
      a.firstChild.textContent=t.question
      a.lastChild.textContent=t.mode==='ha'?'HA-MCP · '+t.model.replace(/^conversation\./,''):t.mode==='tools'?t.model+' · HA-Werkzeuge':t.model||c.agent||'Home Assistant'
      if(this.pending?.has(id)&&t===c.turns.at(-1)){
        const live=document.createElement('div'),phase=document.createElement('span')
        live.className='live';live.append(document.createElement('i'),phase)
        const log=document.createElement('details'),head=document.createElement('summary'),steps=document.createElement('div')
        log.className='log';log.open=this.showLog!==false;head.textContent='Zwischenschritte'
        log.ontoggle=()=>{if(log.isConnected)this.showLog=log.open;steps.scrollTop=steps.scrollHeight}
        log.append(head,steps)
        this.streamBox=document.createElement('div')
        this.streamBox.className='stream'
        a.append(live,log,this.streamBox)
        this.live={phase,log,steps}
        this.renderStream()
      }else if(failedTurn(t)){
        const error=document.createElement('div')
        error.className='failure'
        const apiError=/^api error:/i.test(t.answer?.trim()||'')
        const problem=apiError&&/context length/i.test(t.answer)
          ?'Das Kontextfenster des Modells ist voll. Versuche eine gezieltere Frage mit der konkreten Sensor-ID.'
          :apiError?t.answer:null
        error.textContent=t.error||problem||'Der Agent hat keine abschließende Antwort geliefert. Prüfe bei Aktionen vor erneutem Senden, ob sie ausgeführt wurden.'
        a.append(error)
        if(t===c.turns.at(-1)){
          const air=/^wie viel strom hat die ochsner( air hawk)? heute verbraucht[?]?$/i.test(t.question.trim())||t.question===airPrompt
          const edit=document.createElement('button')
          edit.textContent=air?'Frage mit Zähler-ID bearbeiten':'Frage bearbeiten'
          edit.onclick=()=>{
            const field=$('textarea')
            if(field.value.trim()&&!confirm('Aktuellen Entwurf ersetzen?'))return
            field.value=air?airPrompt:t.question
            field.focus()
          }
          error.append(edit)
        }
      }else{
        this.format(a,t.answer)
        const meta=document.createElement('div'),copy=document.createElement('button')
        meta.className='meta';copy.textContent='Kopieren'
        copy.onclick=async()=>{try{await navigator.clipboard.writeText(t.answer);copy.textContent='Kopiert'}catch{prompt('Antwort manuell kopieren',t.answer)}}
        meta.append(copy);a.append(meta)
        if(t.stopped){const note=document.createElement('small');note.textContent='Gestoppt';meta.append(note)}
        if(t.tokens){
          const stats=document.createElement('small')
          stats.className='tokens'
          const f=n=>n.toLocaleString('de-DE',{maximumFractionDigits:1})
          const {prompt_eval_count:input,eval_count:output,eval_duration:duration}=t.tokens
          stats.textContent=f(input)+' rein · '+f(output)+' raus · '+f(input+output)+' Tokens'
          if(duration>0)stats.textContent+=' · '+f(output/(duration/1e9))+' Tokens/s'
          if(t.ha_used)stats.textContent+=' · HA-MCP'
          if(t.truncated)stats.textContent+=' · Ausgabelimit erreicht'
          meta.append(stats)
        }
      }
      if(t.tools?.length&&!(this.pending?.has(id)&&t===c.turns.at(-1))){
        const calls=document.createElement('details'),sum=document.createElement('summary'),list=document.createElement('div')
        calls.className='calls'
        sum.textContent=t.tools.length+(t.tools.length===1?' Werkzeugaufruf':' Werkzeugaufrufe')
        list.textContent=t.tools.join('\n')
        calls.append(sum,list);a.append(calls)
      }
      for(const p of t.proposals||[])a.append(this.proposal(p))
      box.append(a)
    }
    this.sendFailed=false
    if(!this.otherRequest)$('#info').textContent=''
    this.updateAgent()
    box.scrollTop=c?box.scrollHeight:0
    this.watchStream()
  }
  renderWorking(){
    const $=this.$,pending=!!this.pending?.has(this.key),active=pending||this.sentAt!=null
    $('#working').hidden=!active
    if(!active){this.stopping=null;return}
    const stopping=this.stopping===this.key&&pending
    const phase=stopping?'Wird gestoppt …':pending?this.streamState?.phase||'Warte auf Antwort …':'Anfrage wird gesendet …'
    const seconds=$('#elapsed').textContent
    const text=phase+(seconds?' · '+seconds:'')
    if($('#workText').textContent!==text)$('#workText').textContent=text
    $('#stop').hidden=!pending||this.chats[this.key]?.turns.at(-1)?.mode==='ha'
    $('#stop').disabled=stopping
  }
  renderStream(){
    const {text='',phase='Warte auf Antwort …',log=''}=this.streamState||{}, {phase:label,log:details,steps}=this.live
    if(label.textContent!==phase)label.textContent=phase
    details.hidden=!log.trim()
    if(steps.textContent!==log.trim()){
      const atEnd=steps.scrollHeight-steps.scrollTop-steps.clientHeight<40
      steps.textContent=log.trim()
      if(atEnd)steps.scrollTop=steps.scrollHeight
    }
    this.streamBox.textContent=text
    this.renderWorking()
  }
  proposal(p){
    const el=(tag,text,cls)=>{const e=document.createElement(tag);if(text)e.textContent=text;if(cls)e.className=cls;return e}
    const card=el('div','','proposal')
    card.append(el('strong','Vorschlag: '+p.alias),el('small',p.entity_id))
    if(p.reason)card.append(el('p',p.reason))
    for(const row of p.rows)card.append(el('h4',row.key+('before' in row?'':' (bisher nicht gesetzt)')),diffView(row.before,row.after))
    for(const w of p.warnings||[])card.append(el('p','⚠ '+w,'warn'))
    const [label,op,state]={
      open:['Übernehmen','apply','Noch nicht gespeichert.'],applied:['Wiederherstellen','restore','Übernommen. Die vorherige Fassung ist gesichert.'],
      restored:['Erneut übernehmen','apply','Vorherige Fassung wiederhergestellt.'],
      unclear:['Wiederherstellen','restore','Ergebnis unklar, weil Home Assistant nicht geantwortet hat. Bitte die Automation prüfen.']
    }[p.status]||[]
    if(!op)return card
    card.append(el('p',state))
    const button=el('button',label,'act '+op)
    button.onclick=async()=>{
      if(this.busy)return
      const box=this.$('#body'),top=box.scrollTop
      button.disabled=true
      await this.request(op,{proposal:p.id})
      box.scrollTop=top;button.disabled=false
    }
    card.append(button)
    return card
  }
  closeStream(){
    clearTimeout(this.streamTimer)
    this.streamKey=null
    this.streamState=null
  }
  watchStream(){
    const key=this.key
    if(!this.isConnected||!this.pending?.has(key)){
      this.closeStream()
      return
    }
    if(this.streamKey===key)return
    this.closeStream()
    this.streamKey=key
    this.pollStream(key)
  }
  async pollStream(key){
    let wait=500
    try{
      const data=await fetchJSON('progress/'+key+'/'+(this.streamState?.sequence??0))
      if(this.streamKey!==key)return
      if(data.done){
        if(!this.busy){this.closeStream();this.request('list');return}
      }else if('log' in data||'phase' in data){
        this.streamState=data
        const box=this.$('#body'),atEnd=box.scrollHeight-box.scrollTop-box.clientHeight<80
        if(this.streamBox)this.renderStream()
        if(atEnd)box.scrollTop=box.scrollHeight
      }
    }catch{wait=2000}
    if(this.streamKey===key&&this.isConnected)this.streamTimer=setTimeout(()=>this.pollStream(key),wait)
  }
  format(a,text){
    const tick=String.fromCharCode(96)
    text.split(tick.repeat(3)).forEach((part,i)=>{
      if(i%2){
        const code=part.replace(/^[\w+-]*\r?\n/,'')
        const pre=document.createElement('pre'),b=document.createElement('button')
        b.textContent='Kopieren'
        b.onclick=async()=>{try{await navigator.clipboard.writeText(code);b.textContent='Kopiert'}catch{prompt('Code manuell kopieren',code)}}
        pre.append(b,code);a.append(pre)
      }else for(const str of part.split(/(\*\*[^*]+\*\*|\x60[^\x60]+\x60|^#{1,6} .+$|\[[^\]\n]+\]\(https?:\/\/[^\s)]+\)|https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/gm)){
        const link=/^\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)$/.exec(str)||(/^https?:\/\/\S+$/.test(str)&&[str,str,str])
        if(link){
          const el=document.createElement('a')
          el.href=link[2];el.textContent=link[1];el.target='_blank';el.rel='noopener noreferrer';a.append(el)
        }else if(str.startsWith('**')||str.startsWith(tick)||/^#+ /.test(str)){
          const el=document.createElement(str.startsWith(tick)?'code':'strong')
          el.textContent=str.replace(/^#+ |^\*\*|\*\*$|^\x60|\x60$/g,'');a.append(el)
        }else a.append(str)
      }
    })
  }
}
customElements.define('chatha-panel',KIChat)
