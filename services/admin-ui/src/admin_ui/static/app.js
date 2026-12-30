const $=selector=>document.querySelector(selector);
const byId=id=>document.getElementById(id);
const fmt=value=>JSON.stringify(value,null,2);
const operationTimers={};
const operationTokens={};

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
function outputContainer(id){return byId(id)?.closest('[data-empty-hide]')}
function hideOutput(id){outputContainer(id)?.setAttribute('hidden','')}
function revealOutput(id,open){
  const container=outputContainer(id);
  if(!container) return;
  container.removeAttribute('hidden');
  if(open!==undefined&&container instanceof HTMLDetailsElement) container.open=open;
}
function showOutput(id,value,open){
  show(byId(id),value);
  revealOutput(id,open);
}
function escapeHtml(value){return String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function truncateMiddle(value,max=48){
  const text=String(value);
  if(text.length<=max) return text;
  const side=Math.max(8,Math.floor((max-1)/2));
  return `${text.slice(0,side)}…${text.slice(-side)}`;
}
function scalar(value){
  if(value===undefined||value===null) return '—';
  if(typeof value==='object') return fmt(value);
  return String(value);
}
function cards(entries){
  return entries.filter(([,value])=>value!==undefined&&value!==null&&value!=='').map(([key,value])=>`<div class="card"><b>${escapeHtml(key)}</b><span>${escapeHtml(scalar(value))}</span></div>`).join('');
}
function copyBadge(label,value){
  if(value===undefined||value===null||value==='') return '';
  const text=String(value),short=text.length>18?`${text.slice(0,10)}…${text.slice(-6)}`:text;
  return `<span class="badge" title="${escapeHtml(text)}"><span>${escapeHtml(label)}</span><code>${escapeHtml(short)}</code><button type="button" class="copy-button" data-copy="${escapeHtml(text)}">Copy</button></span>`;
}
function pill(label,value,state='ok'){
  return `<span class="status-pill ${state}"><span>${escapeHtml(label)}</span><b>${escapeHtml(value)}</b></span>`;
}
async function copyText(value){
  if(navigator.clipboard&&window.isSecureContext){await navigator.clipboard.writeText(value);return}
  const area=document.createElement('textarea');
  area.value=value; area.style.position='fixed'; area.style.opacity='0';
  document.body.appendChild(area); area.select(); document.execCommand('copy'); area.remove();
}
document.addEventListener('click',async event=>{
  const button=event.target.closest('[data-copy]');
  if(!button) return;
  event.preventDefault(); event.stopPropagation();
  try{await copyText(button.dataset.copy);button.textContent='Copied'}catch{button.textContent='Failed'}
  setTimeout(()=>{button.textContent='Copy'},1200);
});
for(const button of document.querySelectorAll('[data-expand-target]')){
  button.addEventListener('click',event=>{
    event.preventDefault(); event.stopPropagation();
    const target=byId(button.dataset.expandTarget);
    if(!target) return;
    const expanded=target.classList.toggle('expanded');
    button.setAttribute('aria-expanded',String(expanded));
    button.textContent=expanded?'Bounded height':'Full height';
  });
}
const tabDataLoaded={rag:false,status:false};
for(const tab of document.querySelectorAll('.tab')) tab.addEventListener('click',()=>{
  document.querySelectorAll('.tab').forEach(x=>x.classList.toggle('active',x===tab));
  document.querySelectorAll('.panel').forEach(x=>x.classList.toggle('active',x.id===tab.dataset.tab));
  if(tab.dataset.tab==='rag'&&!tabDataLoaded.rag){
    tabDataLoaded.rag=true;
    refreshCollection();
  }
  if(tab.dataset.tab==='status'&&!tabDataLoaded.status){
    tabDataLoaded.status=true;
    refreshStatus();
    refreshAudit();
  }
});

function operationPreview(payload){
  const preview={};
  for(const [key,value] of Object.entries(payload||{})){
    if(typeof value==='string'&&value.length>240){
      preview[key]={characters:value.length,preview:`${value.slice(0,240)}…`};
    }else{
      preview[key]=value;
    }
  }
  return preview;
}
function elapsedSince(started){return `${((Date.now()-started)/1000).toFixed(1)}s`}
function renderOperation(prefix,state){
  byId(`${prefix}-operation-state`).textContent=`${state.phase} · ${state.elapsed}`;
  const error=state.error?`<p class="error operation-error">${escapeHtml(state.error)}</p>`:'';
  byId(`${prefix}-operation-body`).innerHTML=`
    <div class="operation-grid">
      <div><b>Phase</b><span>${escapeHtml(state.phase)}</span></div>
      <div><b>Elapsed</b><span data-operation-elapsed>${escapeHtml(state.elapsed)}</span></div>
      <div><b>Started</b><span>${escapeHtml(state.startedLabel)}</span></div>
    </div>
    <p class="hint compact-note">${escapeHtml(state.note)}</p>
    ${error}
    <details class="accordion nested-accordion request-accordion" open>
      <summary><span>Request context</span></summary>
      <pre>${escapeHtml(fmt(state.request))}</pre>
    </details>`;
}
function updateOperationElapsed(prefix,state){
  state.elapsed=elapsedSince(state.started);
  byId(`${prefix}-operation-state`).textContent=`${state.phase} · ${state.elapsed}`;
  const elapsed=byId(`${prefix}-operation-body`).querySelector('[data-operation-elapsed]');
  if(elapsed) elapsed.textContent=state.elapsed;
}
function beginOperation(prefix,payload,phase,note){
  const token=(operationTokens[prefix]||0)+1;
  operationTokens[prefix]=token;
  clearInterval(operationTimers[prefix]);
  const details=byId(`${prefix}-operation`);
  const started=Date.now();
  const state={phase,elapsed:'0.0s',started,startedLabel:new Date(started).toLocaleTimeString(),request:operationPreview(payload),note,error:''};
  details.removeAttribute('hidden'); details.open=true;
  renderOperation(prefix,state);
  operationTimers[prefix]=setInterval(()=>updateOperationElapsed(prefix,state),500);
  const active=()=>operationTokens[prefix]===token;
  return {
    complete(status='ok'){
      if(!active()) return;
      clearInterval(operationTimers[prefix]);
      state.phase=`completed (${status})`; state.elapsed=elapsedSince(started);
      renderOperation(prefix,state);
      details.open=String(status).includes('error');
    },
    fail(error){
      if(!active()) return;
      clearInterval(operationTimers[prefix]);
      state.phase='failed'; state.elapsed=elapsedSince(started); state.error=error.message||String(error);
      renderOperation(prefix,state);
      details.open=true;
    }
  };
}

function resetRunOutputs(){
  for(const id of ['run-research-body','run-sources','run-kb','run-errors','run-synthesis','run-extraction-preview','run-trace','run-raw']) hideOutput(id);
  byId('run-graph').hidden=true; byId('run-graph').innerHTML='';
  byId('run-kb').innerHTML=''; byId('run-kb-meta').textContent='';
  for(const id of ['run-errors','run-trace']) byId(id).innerHTML='';
  byId('run-research-body').innerHTML=''; byId('run-sources').innerHTML='';
  for(const id of ['run-synthesis','run-extraction-preview','run-raw']) byId(id).textContent='';
  for(const id of ['run-research-meta','run-sources-meta','run-errors-meta','run-synthesis-meta','run-extraction-meta','run-trace-meta']) byId(id).textContent='';
  byId('run-badges').innerHTML=''; byId('run-summary').innerHTML='';
}
function renderResearchPlan(result){
  const queries=Array.isArray(result.research_queries)?result.research_queries.filter(Boolean):[];
  if(!queries.length&&!result.planner_status) return;
  const queryItems=queries.map((query,index)=>`<li><b>#${index+1}</b><span>${escapeHtml(query)}</span></li>`).join('');
  byId('run-research-body').innerHTML=`
    <div class="cards compact-cards research-cards">${cards([
      ['planner_status',result.planner_status||'not_reported'],
      ['research_queries',queries.length],
      ['selected_sources',(result.selected_urls||[]).length]
    ])}</div>
    ${queryItems?`<ol class="research-query-list">${queryItems}</ol>`:''}`;
  byId('run-research-meta').textContent=`${escapeHtml(result.planner_status||'plan')} · ${queries.length} quer${queries.length===1?'y':'ies'}`;
  revealOutput('run-research-body',queries.length>1||String(result.planner_status||'').startsWith('fallback'));
}
function renderSourceDocuments(result){
  const documents=Array.isArray(result.source_documents)?result.source_documents:[];
  if(!documents.length) return;
  byId('run-sources').innerHTML=documents.map((document,position)=>{
    const title=document.title||document.url||`Source ${position+1}`;
    const adapter=document.adapter||'unknown';
    const chars=document.chars??0;
    return `<details class="accordion nested-accordion source-document" ${position===0?'open':''}>
      <summary><span>Source ${escapeHtml(document.index||position+1)} · ${escapeHtml(title)}</span><span class="summary-meta">${escapeHtml(adapter)} · ${escapeHtml(chars)} chars</span></summary>
      <div class="cards compact-cards">${cards([
        ['url',document.url],['research_query',document.research_query],['adapter',adapter],['chars',chars]
      ])}</div>
    </details>`;
  }).join('');
  byId('run-sources-meta').textContent=`${documents.length} source${documents.length===1?'':'s'}`;
  revealOutput('run-sources',documents.length>1);
}
function renderErrorList(target,errors){
  target.innerHTML=errors.map(error=>{
    const node=error.node||'error',message=error.message||scalar(error),recoverable=error.recoverable;
    return `<li><div class="step-top"><b>${escapeHtml(node)}</b><span class="${recoverable?'warn-text':'error'}">${recoverable?'recoverable':'error'}</span></div><p>${escapeHtml(message)}</p></li>`;
  }).join('');
}
const WORKFLOW_NODES=[['plan_node','plan'],['retrieve_node','retrieve'],['search_node','search'],['extract_node','extract'],['synthesize_node','synthesize']];
function renderWorkflowGraph(result){
  const trace=Array.isArray(result.step_trace)?result.step_trace:[];
  if(!trace.length) return;
  const byNode={};
  for(const step of trace) byNode[step.node]=step;
  const tracedNames=new Set(trace.map(step=>step.node));
  const furthest=Math.max(...WORKFLOW_NODES.map(([name],index)=>tracedNames.has(name)?index:-1),-1);
  const terminalReached=tracedNames.has('success_node')||tracedNames.has('error_node');
  const parts=[];
  WORKFLOW_NODES.forEach(([name,label],index)=>{
    let state='pending';
    if(byNode[name]) state=byNode[name].status==='completed'?'completed':'failed';
    else if(index<furthest||(terminalReached&&index<=furthest+1)) state='skipped';
    const detail=byNode[name]?escapeHtml(byNode[name].detail||''):state;
    parts.push(`<span class="wf-node ${state}" title="${detail}"><b>${escapeHtml(label)}</b><span>${escapeHtml(state)}</span></span>`);
    if(index<WORKFLOW_NODES.length-1) parts.push('<span class="wf-arrow" aria-hidden="true">→</span>');
  });
  const terminal=tracedNames.has('success_node')?['outcome','ok']:tracedNames.has('error_node')?['outcome','error']:null;
  if(terminal){
    parts.push('<span class="wf-arrow" aria-hidden="true">→</span>');
    parts.push(`<span class="wf-node ${terminal[1]==='ok'?'completed':'failed'}"><b>${escapeHtml(terminal[0])}</b><span>${escapeHtml(result.status||terminal[1])}</span></span>`);
  }
  const graph=byId('run-graph');
  graph.innerHTML=parts.join('');
  graph.hidden=false;
}
function renderRagHits(result){
  const hits=Array.isArray(result.rag_hits)?result.rag_hits:[];
  if(!hits.length) return;
  byId('run-kb').innerHTML=hits.map((hit,position)=>{
    const metadata=hit.metadata&&typeof hit.metadata==='object'?hit.metadata:{};
    const title=metadata.topic||metadata.source_url||metadata.source||`hit ${position+1}`;
    const provenanceCards=cards([
      ['source',metadata.source],['topic',metadata.topic],['source_url',metadata.source_url],
      ['ingested_at',metadata.ingested_at],['chunk',metadata.chunk_index!==undefined?`${metadata.chunk_index+1}/${metadata.chunk_count||'?'}`:null]
    ]);
    return `<details class="accordion nested-accordion kb-hit" ${position===0?'open':''}>
      <summary><span>KB ${position+1} · score ${escapeHtml(Number(hit.score||0).toFixed(3))} · ${escapeHtml(title)}</span></summary>
      <div class="hit-body">
        <div class="badge-row">${copyBadge('point_id',hit.id)}${copyBadge('content_hash',metadata.content_hash)}${copyBadge('correlation_id',metadata.correlation_id)}</div>
        <pre class="hit-text">${escapeHtml(hit.text||'')}</pre>
        ${provenanceCards?`<div class="cards compact-cards">${provenanceCards}</div>`:''}
      </div>
    </details>`;
  }).join('');
  byId('run-kb-meta').textContent=`${hits.length} hit${hits.length===1?'':'s'} · ${escapeHtml(result.rag_status||'ok')}`;
  revealOutput('run-kb',true);
}
function renderRunFailure(error){
  byId('run-summary').innerHTML=cards([['status','client_error']]);
  renderErrorList(byId('run-errors'),[{node:'client',message:error.message||String(error),recoverable:false}]);
  byId('run-errors-meta').textContent='1 error';
  revealOutput('run-errors',true);
}
function renderRunResult(result){
  byId('run-badges').innerHTML=copyBadge('correlation_id',result.correlation_id)+copyBadge('thread_id',result.thread_id);
  byId('run-summary').innerHTML=cards([
    ['status',result.status],['selected_url',result.selected_url],['source_adapter',result.source_adapter],
    ['rag_status',result.rag_status],['rag_hits',result.rag_hit_count],
    ['steps_used',result.steps_used],['search_results',result.search_result_count],['extracted_chars',result.extracted_content_chars],['errors',(result.errors||[]).length]
  ]);
  renderWorkflowGraph(result);
  const errors=Array.isArray(result.errors)?result.errors:[];
  if(errors.length){
    renderErrorList(byId('run-errors'),errors);
    byId('run-errors-meta').textContent=`${errors.length} error${errors.length===1?'':'s'}`;
    revealOutput('run-errors',true);
  }
  renderResearchPlan(result);
  renderSourceDocuments(result);
  renderRagHits(result);
  if(result.synthesis){
    show(byId('run-synthesis'),result.synthesis);
    byId('run-synthesis-meta').textContent=`${String(result.synthesis).length} chars`;
    revealOutput('run-synthesis',true);
  }
  if(result.extracted_content_preview){
    show(byId('run-extraction-preview'),result.extracted_content_preview);
    byId('run-extraction-meta').textContent=`${String(result.extracted_content_preview).length} preview chars`;
    revealOutput('run-extraction-preview',!result.synthesis);
  }
  const steps=(result.step_trace||[]).map((step,index)=>`<li><div class="step-top"><b>#${index+1} ${escapeHtml(step.node||'step')}</b><span>${escapeHtml(step.status||'')}</span></div><p>${escapeHtml(step.detail||'')}</p></li>`).join('');
  if(steps){
    byId('run-trace').innerHTML=steps;
    byId('run-trace-meta').textContent=`${(result.step_trace||[]).length} steps`;
    revealOutput('run-trace',true);
  }
  showOutput('run-raw',result,false);
}
$('#run-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const payload=fields(event.target);
  resetRunOutputs();
  const operation=beginOperation('run',payload,'waiting for harness response','The backend does not stream node events yet; this accordion tracks the live request. The ordered node trace, extraction preview, errors, and synthesis appear below when the response arrives.');
  try{
    const result=await api('/api/run',{method:'POST',body:fmt(payload)});
    operation.complete(result.status||'ok');
    renderRunResult(result);
  }catch(error){
    operation.fail(error);
    renderRunFailure(error);
  }
});

function syncIngestSourceInputs(){
  const form=$('#ingest-form'),useUrl=form.source_type.value==='url';
  const textInput=form.querySelector('[name="text"]'),urlInput=form.querySelector('[name="source_url"]');
  textInput.disabled=useUrl; urlInput.disabled=!useUrl;
  const both=Boolean(textInput.value.trim()&&urlInput.value.trim());
  $('#ingest-source-warning').hidden=!both;
  $('#ingest-submit').disabled=both;
}
for(const radio of document.querySelectorAll('#ingest-form [name="source_type"]')) radio.addEventListener('change',syncIngestSourceInputs);
for(const input of document.querySelectorAll('#ingest-form [name="text"],#ingest-form [name="source_url"]')) input.addEventListener('input',syncIngestSourceInputs);
syncIngestSourceInputs();

function resetIngestOutput(){
  byId('ingest-badges').innerHTML=''; byId('ingest-summary').innerHTML=''; byId('ingest-result-meta').textContent='';
}
function renderIngestFailure(error){
  resetIngestOutput();
  byId('ingest-summary').innerHTML=cards([['status','client_error']]);
  byId('ingest-result-meta').textContent='error';
  showOutput('ingest-result',`Error: ${error.message}`,true);
}
function renderIngestResult(result){
  byId('ingest-badges').innerHTML=copyBadge('content_hash',result.content_hash)+copyBadge('correlation_id',result.correlation_id)+copyBadge('thread_id',result.thread_id);
  byId('ingest-summary').innerHTML=cards([
    ['status',result.status],['source_type',result.source_type],['source_adapter',result.source_adapter],
    ['chunks',result.input_chunk_count],['upserted',result.upserted_count],['deduplicated',result.deduplicated_count],['overwritten',result.overwritten_count]
  ]);
  byId('ingest-result-meta').textContent=`${result.upserted_count??0} upserted · ${result.deduplicated_count??0} deduplicated`;
  showOutput('ingest-result',result,true);
}
$('#ingest-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const form=event.target,data=fields(form);
  const payload={thread_id:data.thread_id};
  if(!payload.thread_id) delete payload.thread_id;
  if(form.source_type.value==='url') payload.source_url=data.source_url; else payload.text=data.text;
  if(!payload.text&&!payload.source_url){renderIngestFailure(new Error('enter text or a source URL for the selected source type'));return}
  resetIngestOutput();
  const operation=beginOperation('ingest',payload,'extracting, embedding, and upserting','URL ingestion may include extraction and browser fallback before embedding. The request context is bounded so large pasted documents are not duplicated here.');
  try{
    const result=await api('/api/rag/ingest',{method:'POST',body:fmt(payload)});
    operation.complete(result.status||'ok');
    renderIngestResult(result);
    refreshCollection();
  }catch(error){
    operation.fail(error);
    renderIngestFailure(error);
  }
});

function metadataValue(metadata,key){
  if(!metadata||typeof metadata!=='object') return undefined;
  if(metadata[key]!==undefined) return metadata[key];
  if(metadata.metadata&&typeof metadata.metadata==='object') return metadata.metadata[key];
  return undefined;
}
function renderSearchFailure(error){
  byId('search-badges').innerHTML='';
  byId('search-results-meta').textContent='error';
  byId('search-results').innerHTML=`<p class="error">${escapeHtml(error.message||String(error))}</p>`;
  revealOutput('search-results',true);
}
function renderSearchResults(result){
  const hits=result.hits||[];
  byId('search-badges').innerHTML=copyBadge('correlation_id',result.correlation_id)+copyBadge('collection',result.collection);
  byId('search-results-meta').textContent=`${hits.length} hit${hits.length===1?'':'s'}`;
  revealOutput('search-results',true);
  if(!hits.length){
    byId('search-results').innerHTML='<p class="empty-state">No hits matched this query and threshold.</p>';
    return;
  }
  byId('search-results').innerHTML=hits.map((hit,index)=>{
    const metadata=hit.metadata||{};
    const source=metadataValue(metadata,'source_url')||metadataValue(metadata,'source')||metadataValue(metadata,'source_type')||hit.id;
    const badges=copyBadge('content_hash',metadataValue(metadata,'content_hash'))+copyBadge('correlation_id',metadataValue(metadata,'correlation_id'))+copyBadge('point_id',hit.id);
    const score=Number.isFinite(Number(hit.score))?Number(hit.score).toFixed(4):String(hit.score);
    return `<details class="accordion hit-accordion"${index===0?' open':''}>
      <summary><span>#${index+1} · score ${escapeHtml(score)}</span><span class="summary-meta" title="${escapeHtml(source||'')}">${escapeHtml(truncateMiddle(source||'document',56))}</span></summary>
      <div class="hit-body">
        <div class="badge-row">${badges}</div>
        <pre class="hit-text">${escapeHtml(hit.text||'')}</pre>
        <details class="accordion nested-accordion">
          <summary><span>Provenance metadata</span></summary>
          <pre>${escapeHtml(fmt(metadata))}</pre>
        </details>
      </div>
    </details>`;
  }).join('');
}
$('#search-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const data=fields(event.target),payload={query:data.query,limit:Number(data.limit||5)};
  if(data.score_threshold) payload.score_threshold=Number(data.score_threshold);
  const operation=beginOperation('search',payload,'embedding query and searching vectors','Search waits for query embedding plus the Qdrant lookup. Result accordions show chunk text first; provenance metadata remains collapsed inside each hit.');
  try{
    const result=await api('/api/rag/query',{method:'POST',body:fmt(payload)});
    operation.complete(result.status||'ok');
    renderSearchResults(result);
  }catch(error){
    operation.fail(error);
    renderSearchFailure(error);
  }
});

function renderStatusPills(health,status){
  const gateway=status.gateway||{},rag=status.rag||{};
  const collection=rag.collection||'harness_documents';
  const vector=`points_count ${rag.points_count??'—'} / ${rag.vector_size??'—'} / ${rag.distance??'—'}`;
  $('#status-pills').innerHTML=[
    pill('/healthz',health.status==='ok'?'ok':'error',health.status==='ok'?'ok':'bad'),
    pill('/readyz',gateway.available?'ready':'unavailable',gateway.available?'ok':'bad'),
    pill(collection,vector,rag.available?'ok':'bad'),
  ].join('');
}
async function refreshStatus(){
  $('#status-output').textContent='Loading…'; $('#status-pills').innerHTML=pill('status','loading','warn');
  try{
    const [health,status]=await Promise.all([api('/healthz'),api('/api/status')]);
    renderStatusPills(health,status); show($('#status-output'),status);
  }catch(error){
    $('#status-pills').innerHTML=pill('status','error','bad'); show($('#status-output'),`Error: ${error.message}`);
  }
}
function renderCollectionPills(status){
  const exists=status.exists===true;
  $('#collection-pills').innerHTML=[
    pill(status.collection||'collection',exists?'exists':'missing',exists?'ok':'bad'),
    pill('points',scalar(status.points_count),exists?'ok':'warn'),
    pill('vector',`${scalar(status.vector_size)} / ${scalar(status.distance)}`,exists?'ok':'warn')
  ].join('');
}
async function refreshCollection(){
  $('#collection-status').textContent='Loading…'; $('#collection-pills').innerHTML=pill('collection','loading','warn');
  try{
    const status=await api('/api/rag/status');
    renderCollectionPills(status); show($('#collection-status'),status);
  }catch(error){
    $('#collection-pills').innerHTML=pill('collection','error','bad'); show($('#collection-status'),`Error: ${error.message}`);
  }
}
function renderCheckpoint(result){
  byId('checkpoint-badges').innerHTML=copyBadge('thread_id',result.thread_id)+copyBadge('latest_checkpoint',result.latest_checkpoint_id)+copyBadge('correlation_id',result.correlation_id);
  byId('checkpoint-summary').innerHTML=cards([
    ['checkpoints',result.checkpoint_count],['writes',result.write_count],['blobs',result.blob_count],
    ['namespaces',(result.checkpoint_namespaces||[]).length],['channels',(result.channels||[]).length]
  ]);
  showOutput('checkpoint-output',result,false);
}
function renderCheckpointFailure(error){
  byId('checkpoint-badges').innerHTML='';
  byId('checkpoint-summary').innerHTML=cards([['status','client_error']]);
  showOutput('checkpoint-output',`Error: ${error.message}`,true);
}
function auditTime(value){
  const text=String(value||''),date=new Date(text);
  if(Number.isNaN(date.getTime())) return text;
  return `${date.toISOString().slice(0,19).replace('T',' ')}Z`;
}
function renderAuditEvents(result){
  const events=result.events||[];
  if(!events.length){
    showOutput('audit-events','No audit events returned.',true);
  }else{
    byId('audit-events').innerHTML=events.map((event,index)=>{
      const badges=copyBadge('correlation_id',event.correlation_id)+copyBadge('thread_id',event.thread_id)+copyBadge('event_id',event.id);
      const metadata=event.metadata&&Object.keys(event.metadata).length?fmt(event.metadata):'{}';
      return `<details class="accordion audit-accordion"${index===0?' open':''}>
        <summary><span>${escapeHtml(event.event_type)} · ${escapeHtml(event.status)}</span><span class="summary-meta">${escapeHtml(auditTime(event.created_at))}</span></summary>
        <div class="hit-body">
          <div class="badge-row">${badges}</div>
          <details class="accordion nested-accordion"${index===0?' open':''}>
            <summary><span>Operational metadata</span></summary>
            <pre>${escapeHtml(metadata)}</pre>
          </details>
        </div>
      </details>`;
    }).join('');
    revealOutput('audit-events');
  }
  showOutput('audit-output',result,false);
}
function renderAuditFailure(error){
  showOutput('audit-events',`Error: ${error.message}`,true);
  hideOutput('audit-output');
}
async function refreshAudit(){
  showOutput('audit-events','Loading…',true);
  try{renderAuditEvents(await api('/api/audit/events?limit=10'))}catch(error){renderAuditFailure(error)}
}
$('#status-refresh').addEventListener('click',refreshStatus);
$('#collection-refresh').addEventListener('click',refreshCollection);
$('#audit-refresh').addEventListener('click',refreshAudit);
$('#checkpoint-form').addEventListener('submit',async event=>{
  event.preventDefault();
  byId('checkpoint-badges').innerHTML=''; byId('checkpoint-summary').innerHTML=cards([['status','loading']]);
  try{renderCheckpoint(await api(`/api/checkpoints/${encodeURIComponent(event.target.thread_id.value.trim())}`))}catch(error){renderCheckpointFailure(error)}
});
