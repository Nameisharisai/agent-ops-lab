const $=id=>document.getElementById(id);
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let activeRun=null,busy=false;
async function api(path,body){
 const r=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 const data=await r.json();if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail));return data;
}
function render(run){
 activeRun=run;$('runPanel').hidden=false;$('runTitle').textContent='Run '+run.id.slice(0,10);$('state').textContent=run.state.replaceAll('_',' ');$('taskText').textContent=run.task;
 $('advance').hidden=run.state!=='ready';$('approval').hidden=run.state!=='awaiting_approval';
 if(run.state==='awaiting_approval')$('approvalInput').textContent=run.steps[run.cursor].tool+': '+run.steps[run.cursor].input;
 $('steps').innerHTML=run.steps.map(s=>'<div class="step"><div class="split"><strong>'+String(s.ordinal+1)+'. '+esc(s.tool.replaceAll('_',' '))+'</strong><span class="chip">'+esc(s.state)+'</span></div><p>'+esc(s.input)+'</p>'+(s.approval_required?'<small>Approval required</small>':'')+(s.output?'<p><strong>Output:</strong> '+esc(s.output)+'</p>':'')+'</div>').join('');
 $('events').innerHTML=run.events.map(e=>'<div class="event"><small>'+esc(e.at)+' UTC</small><div><strong>'+esc(e.kind.replaceAll('_',' '))+'</strong><p>'+esc(JSON.stringify(e.payload))+'</p></div></div>').join('');
}
async function refresh(){
 const [runs,tickets]=await Promise.all([api('/api/runs'),api('/api/tickets')]);
 $('history').innerHTML=runs.map(r=>'<button class="history-button" data-id="'+esc(r.id)+'">'+esc(r.task.slice(0,70))+' <small>· '+esc(r.state)+'</small></button>').join('')||'No runs yet.';
 document.querySelectorAll('.history-button').forEach(b=>b.onclick=()=>act(()=>api('/api/runs/'+b.dataset.id)));
 $('tickets').innerHTML=tickets.map(t=>'<div class="queue-item"><small class="run-id">'+esc(t.id)+'</small><p>'+esc(t.body)+'</p></div>').join('')||'No tickets yet.';
}
async function act(fn){
 if(busy)return;busy=true;$('error').textContent='';document.querySelectorAll('button').forEach(b=>b.disabled=true);
 try{render(await fn());await refresh();}catch(e){$('error').textContent=e.message;}finally{busy=false;document.querySelectorAll('button').forEach(b=>b.disabled=false);}
}
$('create').onclick=()=>act(()=>api('/api/runs',{task:$('task').value,planner:$('planner').value}));
$('advance').onclick=()=>act(()=>api('/api/runs/'+activeRun.id+'/advance',{}));
$('approve').onclick=()=>act(()=>api('/api/runs/'+activeRun.id+'/decision',{decision:'approve'}));
$('reject').onclick=()=>act(()=>api('/api/runs/'+activeRun.id+'/decision',{decision:'reject'}));
api('/api/health').then(h=>{$('health').textContent=h.llm_configured?'API · LLM configured':'API · Offline ready';return refresh();}).catch(e=>{$('health').textContent='API unavailable';$('error').textContent=e.message;});
