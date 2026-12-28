const $=s=>document.querySelector(s);
const fmt=value=>JSON.stringify(value,null,2);
async function api(path,options={}){
  const response=await fetch(path,{headers:{'Content-Type':'application/json'},...options});
  let body=null;
  try{body=await response.json()}catch{body={detail:'non-JSON response'}}
  if(!response.ok) throw new Error(body.detail||`HTTP ${response.status}`);
  return body;
}
function fields(form){
  const data=new FormData(form),out={};
  for(const [key,value] of data.entries()) if(String(value).trim()) out[key]=String(value).trim();
  return out;
}
function show(el,value){el.textContent=typeof value==='string'?value:fmt(value)}
for(const tab of document.querySelectorAll('.tab')) tab.addEventListener('click',()=>{
  document.querySelectorAll('.tab').forEach(x=>x.classList.toggle('active',x===tab));
  document.querySelectorAll('.panel').forEach(x=>x.classList.toggle('active',x.id===tab.dataset.tab));
});
$('#run-form').addEventListener('submit',async event=>{
  event.preventDefault(); const form=event.target;
  $('#run-synthesis').textContent='Running…'; $('#run-raw').textContent=''; $('#run-trace').innerHTML=''; $('#run-summary').innerHTML='';
  try{
    const result=await api('/api/run',{method:'POST',body:fmt(fields(form))});
    show($('#run-synthesis'),result.synthesis||'');
    show($('#run-raw'),result);
    $('#run-summary').innerHTML=['status','correlation_id','thread_id','selected_url','source_adapter','steps_used','search_result_count','extracted_content_chars'].filter(k=>result[k]!==undefined).map(k=>`<div class="card"><b>${k}</b>${String(result[k])}</div>`).join('');
    $('#run-trace').innerHTML=(result.step_trace||[]).map(step=>`<li><b>${step.node||'step'}</b> ${step.status||''} ${step.detail||''}</li>`).join('');
  }catch(error){show($('#run-synthesis'),`Error: ${error.message}`)}
});
function syncIngestSourceInputs(){
  const form=$('#ingest-form'),useUrl=form.source_type.value==='url';
  const textInput=form.querySelector('[name="text"]'),urlInput=form.querySelector('[name="source_url"]');
  textInput.disabled=useUrl; urlInput.disabled=!useUrl;
  const both=Boolean(textInput.value.trim()&&urlInput.value.trim());
  $('#ingest-source-warning').hidden=!both;
}
for(const radio of document.querySelectorAll('#ingest-form [name="source_type"]')) radio.addEventListener('change',syncIngestSourceInputs);
for(const input of document.querySelectorAll('#ingest-form [name="text"],#ingest-form [name="source_url"]')) input.addEventListener('input',syncIngestSourceInputs);
syncIngestSourceInputs();
$('#ingest-form').addEventListener('submit',async event=>{
  event.preventDefault(); const form=event.target,data=fields(form);
  const payload={thread_id:data.thread_id}; delete payload.undefined;
  if(!payload.thread_id) delete payload.thread_id;
  if(form.source_type.value==='url') payload.source_url=data.source_url; else payload.text=data.text;
  if(!payload.text&&!payload.source_url){show($('#ingest-result'),'Error: enter text or a source URL for the selected source type');return}
  $('#ingest-result').textContent='Ingesting…';
  try{show($('#ingest-result'),await api('/api/rag/ingest',{method:'POST',body:fmt(payload)}))}catch(error){show($('#ingest-result'),`Error: ${error.message}`)}
});
$('#search-form').addEventListener('submit',async event=>{
  event.preventDefault(); const data=fields(event.target),payload={query:data.query,limit:Number(data.limit||5)};
  if(data.score_threshold) payload.score_threshold=Number(data.score_threshold);
  $('#search-results').textContent='Searching…';
  try{
    const result=await api('/api/rag/query',{method:'POST',body:fmt(payload)});
    $('#search-results').innerHTML=(result.hits||[]).map(hit=>`<article class="hit"><div class="score">score ${Number(hit.score).toFixed(4)}</div><p>${escapeHtml(hit.text||'')}</p><pre>${fmt(hit.metadata||{})}</pre></article>`).join('')||'<p>No hits.</p>';
  }catch(error){$('#search-results').innerHTML=`<p class="error">${escapeHtml(error.message)}</p>`}
});
function escapeHtml(value){return String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
async function refreshStatus(){ $('#status-output').textContent='Loading…'; try{show($('#status-output'),await api('/api/status'))}catch(error){show($('#status-output'),`Error: ${error.message}`)} }
async function refreshAudit(){ $('#audit-output').textContent='Loading…'; try{show($('#audit-output'),await api('/api/audit/events?limit=10'))}catch(error){show($('#audit-output'),`Error: ${error.message}`)} }
async function refreshCollection(){ $('#collection-status').textContent='Loading…'; try{show($('#collection-status'),await api('/api/rag/status'))}catch(error){show($('#collection-status'),`Error: ${error.message}`)} }
$('#status-refresh').addEventListener('click',refreshStatus);
$('#collection-refresh').addEventListener('click',refreshCollection);
$('#audit-refresh').addEventListener('click',refreshAudit);
$('#checkpoint-form').addEventListener('submit',async event=>{
  event.preventDefault(); $('#checkpoint-output').textContent='Loading…';
  try{show($('#checkpoint-output'),await api(`/api/checkpoints/${encodeURIComponent(event.target.thread_id.value.trim())}`))}catch(error){show($('#checkpoint-output'),`Error: ${error.message}`)}
});
refreshStatus(); refreshCollection(); refreshAudit();
