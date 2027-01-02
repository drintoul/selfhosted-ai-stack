const $=selector=>document.querySelector(selector);
const byId=id=>document.getElementById(id);
const fmt=value=>JSON.stringify(value,null,2);
const operationTimers={};
const operationTokens={};
const RUN_POLL_INTERVAL_MS=2500;
const RUN_POLL_CAP_MS=30*60*1000;
const RUN_POLL_MAX_FAILURES=5;
const runPolling={token:0,timer:null};
let activeRunOperation=null;

async function api(path,options={}){
  const response=await fetch(path,{headers:{'Content-Type':'application/json'},...options});
  let body=null;
  try{body=await response.json()}catch{body={detail:'non-JSON response'}}
  if(!response.ok){
    const error=new Error(body.detail||`HTTP ${response.status}`);
    error.status=response.status;
    const retryAfter=parseInt(response.headers.get('retry-after')||'',10);
    if(Number.isFinite(retryAfter)) error.retryAfterSeconds=retryAfter;
    throw error;
  }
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
  if(tab.dataset.tab!=='run') stopRunPolling('polling stopped because the workspace changed');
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
  let finished=false;
  details.removeAttribute('hidden'); details.open=true;
  renderOperation(prefix,state);
  operationTimers[prefix]=setInterval(()=>updateOperationElapsed(prefix,state),500);
  const active=()=>operationTokens[prefix]===token;
  return {
    update(nextPhase,nextNote){
      if(!active()||finished) return;
      state.phase=nextPhase||state.phase;
      if(nextNote!==undefined) state.note=nextNote;
      state.elapsed=elapsedSince(started);
      renderOperation(prefix,state);
    },
    stop(nextPhase,nextNote){
      if(!active()||finished) return;
      finished=true;
      clearInterval(operationTimers[prefix]);
      state.phase=nextPhase||'stopped'; state.elapsed=elapsedSince(started);
      if(nextNote!==undefined) state.note=nextNote;
      renderOperation(prefix,state);
    },
    complete(status='ok'){
      if(!active()||finished) return;
      finished=true;
      clearInterval(operationTimers[prefix]);
      state.phase=`completed (${status})`; state.elapsed=elapsedSince(started);
      renderOperation(prefix,state);
      details.open=String(status).includes('error');
    },
    fail(error){
      if(!active()||finished) return;
      finished=true;
      clearInterval(operationTimers[prefix]);
      state.phase='failed'; state.elapsed=elapsedSince(started); state.error=error.message||String(error);
      renderOperation(prefix,state);
      details.open=true;
    },
    isFinished(){return finished||!active()}
  };
}

function resetRunOutputs(){
  byId('run-answer-card').hidden=true;
  byId('run-answer-text').innerHTML='';
  byId('run-answer-caveat').hidden=true;
  for(const id of ['run-research-body','run-evaluations','run-sources','run-kb','run-errors','run-synthesis','run-extraction-preview','run-trace','run-raw']) hideOutput(id);
  byId('run-graph').hidden=true; byId('run-graph').innerHTML='';
  byId('run-kb').innerHTML=''; byId('run-kb-meta').textContent='';
  for(const id of ['run-errors','run-trace']) byId(id).innerHTML='';
  byId('run-research-body').innerHTML=''; byId('run-evaluations').innerHTML=''; byId('run-sources').innerHTML='';
  for(const id of ['run-synthesis','run-extraction-preview','run-raw']) byId(id).textContent='';
  for(const id of ['run-research-meta','run-evaluations-meta','run-sources-meta','run-errors-meta','run-synthesis-meta','run-extraction-meta','run-trace-meta']) byId(id).textContent='';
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
const WORKFLOW_NODES=[['plan_node','plan'],['retrieve_node','retrieve'],['search_node','search'],['extract_node','extract'],['evaluate_node','evaluate'],['synthesize_node','synthesize']];
const TERMINAL_RUN_STATUSES=new Set(['ok','error','interrupted']);
function renderWorkflowGraph(result){
  const trace=Array.isArray(result.step_trace)?result.step_trace:[];
  const counts={},latest={};
  for(const step of trace){
    if(!step||!step.node) continue;
    counts[step.node]=(counts[step.node]||0)+1;
    latest[step.node]=step;
  }
  const tracedNames=new Set(Object.keys(counts));
  const runStatus=String(result.status||'');
  const terminal=TERMINAL_RUN_STATUSES.has(runStatus)||tracedNames.has('success_node')||tracedNames.has('error_node');
  const lastTrace=trace[trace.length-1]||null;
  let current=null;
  if(!terminal){
    if(!lastTrace) current='plan_node';
    else{
      const lastIndex=WORKFLOW_NODES.findIndex(([name])=>name===lastTrace.node);
      if(lastIndex>=0&&lastIndex<WORKFLOW_NODES.length-1) current=WORKFLOW_NODES[lastIndex+1][0];
      else if(lastTrace.node==='synthesize_node') current='outcome';
      const lastStatus=String(lastTrace.status||''),lastDetail=String(lastTrace.detail||'').toLowerCase();
      if(lastTrace.node==='search_node'&&(lastStatus.includes('fail')||lastStatus.includes('error'))) current='evaluate_node';
      if(lastTrace.node==='evaluate_node'&&lastDetail.includes('looping to search')) current='search_node';
    }
  }
  const parts=[];
  WORKFLOW_NODES.forEach(([name,label],index)=>{
    const count=counts[name]||0,step=latest[name];
    let state='pending';
    if(current===name) state='running';
    else if(count) state=String(step.status||'').includes('fail')||String(step.status||'').includes('error')?'failed':'completed';
    const detail=step?`${step.detail||step.status||state}${count>1?` · executed ${count} times`:''}`:state;
    const repeat=count>1?`<span class="wf-repeat" aria-label="executed ${count} times">×${count}</span>`:'';
    const loop=name==='evaluate_node'?'<span class="wf-loop" title="loops back to search when evidence is insufficient" aria-label="loops back to search when evidence is insufficient">↩</span>':'';
    parts.push(`<span class="wf-node ${state}" title="${escapeHtml(detail)}"><b>${escapeHtml(label)}</b>${loop}${repeat}<span>${escapeHtml(state)}</span></span>`);
    if(index<WORKFLOW_NODES.length-1) parts.push('<span class="wf-arrow" aria-hidden="true">→</span>');
  });
  let outcomeState='pending',outcomeLabel='pending';
  if(tracedNames.has('success_node')||runStatus==='ok'){outcomeState='completed';outcomeLabel='ok'}
  else if(tracedNames.has('error_node')||runStatus==='error'||runStatus==='interrupted'){outcomeState='failed';outcomeLabel=runStatus==='interrupted'?'interrupted':'error'}
  else if(current==='outcome'){outcomeState='running';outcomeLabel='running'}
  parts.push('<span class="wf-arrow" aria-hidden="true">→</span>');
  parts.push(`<span class="wf-node ${outcomeState}" title="${escapeHtml(outcomeLabel)}"><b>outcome</b><span>${escapeHtml(outcomeLabel)}</span></span>`);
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
function renderEvaluations(result){
  const evaluations=Array.isArray(result.evaluations)?result.evaluations:[];
  if(!evaluations.length) return;
  byId('run-evaluations').innerHTML=evaluations.map((evaluation,index)=>{
    const loop=evaluation.loop??index+1;
    const sufficient=evaluation.sufficient===true;
    const missing=Array.isArray(evaluation.missing)?evaluation.missing.join('; '):(evaluation.missing||'—');
    const followups=Array.isArray(evaluation.followup_queries)?evaluation.followup_queries.filter(Boolean):[];
    const outcome=evaluation.outcome||(sufficient?'sufficient':'insufficient');
    const outcomeState=sufficient?'ok':'warn';
    const followupList=followups.length?`<ol class="research-query-list evaluation-followups">${followups.map(query=>`<li><span>${escapeHtml(query)}</span></li>`).join('')}</ol>`:'<p class="empty-state">No follow-up queries.</p>';
    return `<details class="accordion nested-accordion evaluation-item"${index===0?' open':''}>
      <summary><span>Loop ${escapeHtml(loop)} · ${sufficient?'sufficient':'insufficient'}</span><span class="summary-meta">${escapeHtml(outcome)}</span></summary>
      <div class="hit-body">
        <div class="cards compact-cards">${cards([
          ['loop',loop],['sufficient',sufficient?'yes':'no'],['missing',missing]
        ])}</div>
        <p><span class="status-pill ${outcomeState}"><span>outcome</span><b>${escapeHtml(outcome)}</b></span></p>
        <h3>Follow-up queries</h3>
        ${followupList}
      </div>
    </details>`;
  }).join('');
  byId('run-evaluations-meta').textContent=`${evaluations.length} evaluation${evaluations.length===1?'':'s'}`;
  revealOutput('run-evaluations',evaluations.length>1);
}
function renderRunFailure(error){
  byId('run-summary').innerHTML=cards([['status','client_error']]);
  renderErrorList(byId('run-errors'),[{node:'client',message:error.message||String(error),recoverable:false}]);
  byId('run-errors-meta').textContent='1 error';
  revealOutput('run-errors',true);
}
function parseSynthesis(text){
  const raw=String(text||'');
  const match=raw.match(/(?:^|\n)\s*Answer:\s*/i);
  if(!match) return {evidence:'',answer:raw.trim()};
  const answer=raw.slice(match.index+match[0].length).trim();
  const evidence=raw.slice(0,match.index).replace(/^\s*Evidence:\s*/i,'').trim();
  return {evidence,answer};
}
function classifyVerdict(answer,status){
  if(status&&status!=='ok') return {label:status==='interrupted'?'Interrupted':'Run failed',tone:'bad'};
  if(!answer) return {label:'No answer produced',tone:'warn'};
  const first=answer.trim().split(/(?<=[.!?])\s|\n/,1)[0].slice(0,260).toLowerCase();
  const abstain=/(cannot|unable)\s+(to\s+)?(be\s+)?(determined|confirmed|verify|verified)|insufficient evidence|comparison cannot be|impossible to determine|cannot determine|no sufficient evidence/;
  if(abstain.test(first)){
    return {label:'Cannot determine',tone:'warn'};
  }
  if(abstain.test(answer.toLowerCase())||/missing from the local|not covered by|do(es)? not provide sufficient|only partial|partially covered|incomplete coverage|limited evidence/.test(answer.toLowerCase())){
    return {label:'Partial answer',tone:'warn'};
  }
  return {label:'Answered',tone:'good'};
}
function renderAnswerText(answer){
  const lines=answer.split('\n').map(line=>line.trim()).filter(Boolean);
  const cite=text=>escapeHtml(text).replace(/\[(Source|KB)\s*\d+\]/gi,'<span class="cite">$&</span>');
  let html='',inList=false;
  for(const line of lines){
    const bullet=line.match(/^[-•*]\s+(.*)/);
    if(bullet){
      if(!inList){html+='<ul>';inList=true}
      html+=`<li>${cite(bullet[1])}</li>`;
    }else{
      if(inList){html+='</ul>';inList=false}
      html+=`<p>${cite(line)}</p>`;
    }
  }
  if(inList) html+='</ul>';
  return html||`<p>${cite(answer)}</p>`;
}
let langfuseStatus=null;
function loadLangfuseStatus(){
  if(langfuseStatus!==null) return;
  langfuseStatus={enabled:false,available:false};
  fetch('/api/observability/langfuse').then(r=>r.ok?r.json():null).then(body=>{
    if(body) langfuseStatus=body;
    const nav=byId('nav-observability');
    if(nav&&langfuseStatus.enabled&&langfuseStatus.external_url){
      nav.href=langfuseStatus.external_url;
      nav.hidden=false;
    }
    updateTraceLink(window._lastCorrelationId||null);
  }).catch(()=>{});
}
function updateTraceLink(correlationId){
  const el=byId('run-answer-trace');
  if(!el) return;
  if(!correlationId||!langfuseStatus||!langfuseStatus.enabled){
    el.hidden=true;
    return;
  }
  if(!langfuseStatus.available){
    el.innerHTML='<span class="trace-unavailable">Langfuse observability is unreachable — trace unavailable.</span>';
    el.hidden=false;
    return;
  }
  const base=(langfuseStatus.external_url||'').replace(/\/+$/,'');
  const project=langfuseStatus.project_id||'';
  const url=base&&project?`${base}/project/${encodeURIComponent(project)}/traces/${encodeURIComponent(correlationId)}`:base;
  if(!url){el.hidden=true;return}
  el.innerHTML=`<a class="trace-link" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">View trace in Langfuse &#8599;</a>`;
  el.hidden=false;
}

function renderAnswerCard(result,envelope,status){
  const card=byId('run-answer-card');
  const {answer}=parseSynthesis(result.synthesis||'');
  const verdict=classifyVerdict(answer,status);
  const chip=byId('run-verdict');
  chip.textContent=verdict.label;
  chip.className=`verdict-chip ${verdict.tone}`;
  const stats=[];
  if(envelope.started_at&&envelope.finished_at){
    const seconds=(new Date(envelope.finished_at)-new Date(envelope.started_at))/1000;
    if(Number.isFinite(seconds)&&seconds>=0) stats.push(`${seconds.toFixed(0)}s`);
  }
  if(result.steps_used!=null) stats.push(`${result.steps_used} steps`);
  if(result.loop_count) stats.push(`${result.loop_count} research loop${result.loop_count===1?'':'s'}`);
  const sourceCount=(result.source_documents||[]).length;
  if(sourceCount) stats.push(`${sourceCount} sources`);
  byId('run-answer-stats').textContent=stats.join(' · ');
  byId('run-answer-text').innerHTML=answer?renderAnswerText(answer):'<p class="answer-empty">The run produced no synthesis text.</p>';
  const caveat=byId('run-answer-caveat');
  const errors=(result.errors||[]).filter(error=>!error.recoverable);
  if(errors.length&&status==='ok'){
    caveat.textContent=`${errors.length} non-recoverable error${errors.length===1?'':'s'} occurred during the run — see the Errors section below.`;
    caveat.hidden=false;
  }else{
    caveat.hidden=true;
  }
  card.hidden=false;
  const correlationId=result.correlation_id||envelope.correlation_id||null;
  window._lastCorrelationId=correlationId;
  updateTraceLink(correlationId);
}
function renderStepTrace(trace){
  const steps=(trace||[]).map((step,index)=>`<li><div class="step-top"><b>#${index+1} ${escapeHtml(step.node||'step')}</b><span>${escapeHtml(step.status||'')}</span></div><p>${escapeHtml(step.detail||'')}</p></li>`).join('');
  if(steps){
    byId('run-trace').innerHTML=steps;
    byId('run-trace-meta').textContent=`${(trace||[]).length} steps`;
    revealOutput('run-trace',false);
  }
}
function renderRunResult(result,envelope={}){
  const trace=Array.isArray(result.step_trace)?result.step_trace:(Array.isArray(envelope.step_trace)?envelope.step_trace:[]);
  const status=envelope.status||result.status;
  byId('run-badges').innerHTML=copyBadge('correlation_id',result.correlation_id||envelope.correlation_id)+copyBadge('thread_id',result.thread_id||envelope.thread_id);
  byId('run-summary').innerHTML=cards([
    ['status',status],['selected_url',result.selected_url],['source_adapter',result.source_adapter],
    ['rag_status',result.rag_status],['rag_hits',result.rag_hit_count],
    ['steps_used',result.steps_used],['loop_count',result.loop_count],['search_results',result.search_result_count],['extracted_chars',result.extracted_content_chars],['errors',(result.errors||[]).length]
  ]);
  renderWorkflowGraph({...result,step_trace:trace,status});
  renderAnswerCard(result,envelope,status);
  const errors=Array.isArray(result.errors)?result.errors:[];
  if(errors.length){
    renderErrorList(byId('run-errors'),errors);
    byId('run-errors-meta').textContent=`${errors.length} error${errors.length===1?'':'s'}`;
    const outcomeAffecting=status!=='ok'||errors.some(error=>!error.recoverable);
    revealOutput('run-errors',outcomeAffecting);
  }else if(envelope.error){
    renderErrorList(byId('run-errors'),[{node:'run',message:envelope.error,recoverable:false}]);
    byId('run-errors-meta').textContent='1 error';
    revealOutput('run-errors',true);
  }
  renderResearchPlan(result);
  renderEvaluations(result);
  renderSourceDocuments(result);
  renderRagHits(result);
  if(result.synthesis){
    show(byId('run-synthesis'),result.synthesis);
    byId('run-synthesis-meta').textContent=`${String(result.synthesis).length} chars`;
    revealOutput('run-synthesis',false);
  }
  if(result.extracted_content_preview){
    show(byId('run-extraction-preview'),result.extracted_content_preview);
    byId('run-extraction-meta').textContent=`${String(result.extracted_content_preview).length} preview chars`;
    revealOutput('run-extraction-preview',false);
  }
  renderStepTrace(trace);
  showOutput('run-raw',result,false);
}
function renderRunWarning(message){
  renderErrorList(byId('run-errors'),[{node:'client',message,recoverable:true}]);
  byId('run-errors-meta').textContent='polling warning';
  revealOutput('run-errors',true);
}
function renderTerminalRunWithoutResult(status){
  const trace=Array.isArray(status.step_trace)?status.step_trace:[];
  byId('run-badges').innerHTML=copyBadge('run_id',status.run_id)+copyBadge('correlation_id',status.correlation_id)+copyBadge('thread_id',status.thread_id);
  byId('run-summary').innerHTML=cards([
    ['status',status.status],['run_id',status.run_id],['created_at',status.created_at],['started_at',status.started_at],['finished_at',status.finished_at],['error',status.error]
  ]);
  renderWorkflowGraph(status);
  renderStepTrace(trace);
  renderErrorList(byId('run-errors'),[{node:'run',message:status.error||'run finished without a result object',recoverable:false}]);
  byId('run-errors-meta').textContent='1 error';
  revealOutput('run-errors',true);
  showOutput('run-raw',status,false);
}
function terminalRun(status){return TERMINAL_RUN_STATUSES.has(String(status.status||''))}
function clearRunPollTimer(){
  if(runPolling.timer) clearTimeout(runPolling.timer);
  runPolling.timer=null;
}
function stopRunPolling(reason){
  runPolling.token+=1;
  clearRunPollTimer();
  if(reason&&activeRunOperation&&!activeRunOperation.isFinished()){
    activeRunOperation.stop('polling stopped',`${reason}. The run may still be executing upstream; submit a new run to start another poll.`);
  }
  if(reason) activeRunOperation=null;
}
function scheduleRunPoll(runId,operation,token,startedAt,failures){
  if(token!==runPolling.token) return;
  clearRunPollTimer();
  runPolling.timer=setTimeout(()=>pollRunStatus(runId,operation,token,startedAt,failures),RUN_POLL_INTERVAL_MS);
}
async function pollRunStatus(runId,operation,token,startedAt,failures){
  if(token!==runPolling.token) return;
  if(Date.now()-startedAt>=RUN_POLL_CAP_MS){
    const message='Polling stopped after the 30 minute client-side cap; the run may still be executing upstream.';
    operation.stop('polling cap reached',message);
    renderRunWarning(message);
    activeRunOperation=null;
    return;
  }
  try{
    const status=await api(`/api/runs/${encodeURIComponent(runId)}`);
    if(token!==runPolling.token) return;
    renderWorkflowGraph(status);
    operation.update(`run ${status.status||'running'}`,`Polling run ${runId} every ${RUN_POLL_INTERVAL_MS/1000} seconds. Partial node states update as step_trace entries arrive.`);
    if(terminalRun(status)){
      clearRunPollTimer();
      activeRunOperation=null;
      if(status.result&&typeof status.result==='object'){
        const result={correlation_id:status.correlation_id,thread_id:status.thread_id,...status.result};
        operation.complete(status.status||'ok');
        renderRunResult(result,status);
      }else{
        operation.complete(status.status||'error');
        renderTerminalRunWithoutResult(status);
      }
      return;
    }
    scheduleRunPoll(runId,operation,token,startedAt,0);
  }catch(error){
    if(token!==runPolling.token) return;
    if(error.status===429){
      const backoffMs=Math.max(RUN_POLL_INTERVAL_MS,(error.retryAfterSeconds||10)*1000);
      operation.update('rate limited',`Gateway rate limit reached; pausing polling for ${Math.round(backoffMs/1000)} seconds before resuming. The run continues upstream regardless.`);
      clearRunPollTimer();
      runPolling.timer=setTimeout(()=>pollRunStatus(runId,operation,token,startedAt,failures),backoffMs);
      return;
    }
    const nextFailures=failures+1;
    if(nextFailures>=RUN_POLL_MAX_FAILURES){
      const message=`Polling failed ${nextFailures} consecutive times; giving up. Last error: ${error.message||error}`;
      operation.stop('polling failed',message);
      renderRunWarning(message);
      activeRunOperation=null;
      return;
    }
    operation.update(`polling warning ${nextFailures}/${RUN_POLL_MAX_FAILURES}`,`Transient poll failure: ${error.message||error}. Retrying without overlapping requests.`);
    scheduleRunPoll(runId,operation,token,startedAt,nextFailures);
  }
}
$('#run-form').addEventListener('submit',async event=>{
  event.preventDefault();
  stopRunPolling();
  const token=++runPolling.token;
  const payload=fields(event.target);
  resetRunOutputs();
  const operation=beginOperation('run',payload,'submitting asynchronous run','The gateway accepts the run immediately, then this console polls status every 2.5 seconds. The workflow graph below updates from partial step_trace data while nodes execute.');
  activeRunOperation=operation;
  let accepted;
  try{
    accepted=await api('/api/runs',{method:'POST',body:fmt(payload)});
  }catch(error){
    if(token!==runPolling.token) return;
    activeRunOperation=null;
    operation.fail(error);
    renderRunFailure(error);
    return;
  }
  if(token!==runPolling.token) return;
  if(!accepted.run_id){
    activeRunOperation=null;
    const error=new Error('gateway did not return a run_id');
    operation.fail(error);
    renderRunFailure(error);
    return;
  }
  const startedAt=Date.now();
  operation.update(`run ${accepted.status||'running'}`,`Accepted run ${accepted.run_id}; polling begins shortly.`);
  renderWorkflowGraph({status:accepted.status||'running',step_trace:[]});
  scheduleRunPoll(accepted.run_id,operation,token,startedAt,0);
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
  if(data.collection) payload.collection=data.collection;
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
$('#answer-submit').addEventListener('click',async()=>{
  const form=document.getElementById('search-form');
  const data=fields(form);
  if(!data.query){byId('answer-body').textContent='enter a query first';revealOutput('answer-body',true);return}
  const payload={query:data.query,limit:Number(data.limit||5)};
  if(data.score_threshold) payload.score_threshold=Number(data.score_threshold);
  if(data.collection) payload.collection=data.collection;
  byId('answer-meta').textContent='asking…';
  byId('answer-body').innerHTML='<p class="empty-state">Retrieving excerpts and synthesizing answer…</p>';
  revealOutput('answer-body',true);
  try{
    const result=await api('/api/rag/answer',{method:'POST',body:fmt(payload)});
    const cited=escapeHtml(result.answer||'').replace(/\s?\[(\d+)\]/g,'');
    const seen=new Map();
    for(const h of result.hits||[]){
      const meta=h.metadata||{};
      const url=meta.source_url||'';
      const key=url||meta.content_hash||'unknown';
      if(!seen.has(key)) seen.set(key,{url,title:meta.title||'',hash:(meta.content_hash||'').slice(0,10)});
    }
    const citations=[...seen.values()].map(doc=>{
      if(doc.url) return `<div class="citation-row"><span class="citation-plain" title="${escapeHtml(doc.url)}">${escapeHtml(doc.url)}</span></div>`;
      return `<div class="citation-row"><span>${escapeHtml(doc.title||`text document ${doc.hash}`)}</span></div>`;
    }).join('');
    const plainSources=[...seen.values()].map(doc=>doc.url||doc.title||`text document ${doc.hash}`);
    const cleanAnswer=(result.answer||'').replace(/\s?\[\d+\]/g,'');
    const clipboardText=cleanAnswer+(plainSources.length?'\n\nSources:\n'+plainSources.join('\n'):'');
    byId('answer-body').innerHTML=`<div class="answer-copy-row"><button id="answer-copy" type="button" class="ghost mini">Copy</button></div><div class="answer-text">${cited}</div>`+
      (citations?`<div class="citation-list"><div class="citation-heading">Sources</div>${citations}</div>`:'');
    byId('answer-copy').addEventListener('click',async ev=>{
      const btn=ev.currentTarget;
      try{
        await navigator.clipboard.writeText(clipboardText);
        btn.textContent='Copied';
      }catch{
        const ta=document.createElement('textarea');
        ta.value=clipboardText; document.body.appendChild(ta); ta.select();
        document.execCommand('copy'); ta.remove();
        btn.textContent='Copied';
      }
      setTimeout(()=>{btn.textContent='Copy'},1500);
    });
    byId('answer-meta').textContent=(result.model||'synthesizer')+' · '+(result.hits||[]).length+' excerpts';
    renderSearchResults(result);
  }catch(error){
    byId('answer-body').innerHTML=`<p class="error">${escapeHtml(error.message||String(error))}</p>`;
    byId('answer-meta').textContent='error';
  }
});

$('#search-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const data=fields(event.target),payload={query:data.query,limit:Number(data.limit||5)};
  if(data.score_threshold) payload.score_threshold=Number(data.score_threshold);
  if(data.collection) payload.collection=data.collection;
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
  const collection=rag.collection||'default_collection';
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
    const name=(byId('collection-name')?.value||'').trim();
    const status=await api('/api/rag/status'+(name?`?collection=${encodeURIComponent(name)}`:''));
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
$('#collection-name').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();refreshCollection();}});
$('#audit-refresh').addEventListener('click',refreshAudit);
$('#checkpoint-form').addEventListener('submit',async event=>{
  event.preventDefault();
  byId('checkpoint-badges').innerHTML=''; byId('checkpoint-summary').innerHTML=cards([['status','loading']]);
  try{renderCheckpoint(await api(`/api/checkpoints/${encodeURIComponent(event.target.thread_id.value.trim())}`))}catch(error){renderCheckpointFailure(error)}
});

document.addEventListener('DOMContentLoaded',()=>{
  loadLangfuseStatus();
  const qdrantNav=byId('nav-qdrant');
  if(qdrantNav) qdrantNav.href=`${location.protocol}//${location.hostname}:18084/dashboard`;
});

async function refreshSources(){
  const container=byId('sources-list');
  if(!container) return;
  try{
    const data=await api('/api/rag/sources');
    const sources=data.sources||[];
    if(!sources.length){container.innerHTML='<p class="empty-state">No sources registered yet.</p>';return}
    container.innerHTML=sources.map(src=>{
      const status=src.last_ingest_status?`<span class="badge ${src.last_ingest_status==='ok'?'badge-ok':'badge-bad'}">${escapeHtml(src.last_ingest_status)}${src.last_ingest_chunks!=null?' · '+src.last_ingest_chunks+' chunks':''}</span>`:'<span class="badge">never ingested</span>';
      const refresh=src.refresh_interval_hours?`every ${src.refresh_interval_hours}h`:'manual';
      const err=src.last_error?`<div class="source-error">${escapeHtml(src.last_error)}</div>`:'';
      return `<div class="source-row" data-id="${src.source_id}">
        <div class="source-main">
          <div class="source-url" title="${escapeHtml(src.url)}">${escapeHtml(truncateMiddle(src.url,72))}</div>
          <div class="source-meta">${escapeHtml(src.collection)} · ${refresh}${src.title?' · '+escapeHtml(src.title):''} ${status}</div>
          ${err}
        </div>
        <div class="source-actions">
          <button type="button" class="ghost mini source-ingest" data-id="${src.source_id}">Ingest</button>
          <button type="button" class="ghost mini source-edit" data-id="${src.source_id}" data-refresh="${src.refresh_interval_hours??''}" data-title="${escapeHtml(src.title||'')}" data-collection="${escapeHtml(src.collection)}">Edit</button>
          <button type="button" class="ghost mini source-delete" data-id="${src.source_id}">Delete</button>
        </div>
      </div>`;
    }).join('');
  }catch(error){
    container.innerHTML=`<p class="error">${escapeHtml(error.message||String(error))}</p>`;
  }
}
$('#source-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const data=fields(event.target),payload={url:data.url};
  if(data.collection) payload.collection=data.collection;
  if(data.title) payload.title=data.title;
  if(data.refresh_interval_hours) payload.refresh_interval_hours=Number(data.refresh_interval_hours);
  try{
    await api('/api/rag/sources',{method:'POST',body:fmt(payload)});
    event.target.reset();
    refreshSources();
  }catch(error){
    alert('failed to add source: '+(error.message||error));
  }
});
$('#sources-refresh').addEventListener('click',refreshSources);
byId('sources-list').addEventListener('click',async event=>{
  const btn=event.target.closest('button');
  if(!btn) return;
  const id=btn.dataset.id;
  if(btn.classList.contains('source-ingest')){
    btn.disabled=true; btn.textContent='Ingesting…';
    try{
      await api(`/api/rag/sources/${id}/ingest`,{method:'POST',body:'{}'});
    }catch(error){
      alert('ingest failed: '+(error.message||error));
    }
    refreshSources();
  }else if(btn.classList.contains('source-edit')){
    const payload={};
    const hours=prompt('Refresh interval in hours (empty = manual only):', btn.dataset.refresh);
    if(hours===null) return;
    payload.refresh_interval_hours=hours.trim()===''?null:Number(hours);
    const title=prompt('Title:', btn.dataset.title);
    if(title===null) return;
    payload.title=title;
    const collection=prompt('Collection:', btn.dataset.collection);
    if(collection===null) return;
    if(collection.trim()) payload.collection=collection.trim();
    try{
      await api(`/api/rag/sources/${id}`,{method:'PATCH',body:fmt(payload)});
    }catch(error){
      alert('update failed: '+(error.message||error));
    }
    refreshSources();
  }else if(btn.classList.contains('source-delete')){
    if(!confirm('remove this source from the registry? (vector data is kept)')) return;
    try{
      await api(`/api/rag/sources/${id}`,{method:'DELETE'});
    }catch(error){
      alert('delete failed: '+(error.message||error));
    }
    refreshSources();
  }
});
refreshSources();

async function refreshCollectionList(){
  try{
    const data=await api('/api/rag/collections');
    const list=byId('collection-list');
    if(list&&(data.collections||[]).length){
      list.innerHTML=data.collections.map(name=>`<option value="${escapeHtml(name)}">`).join('');
    }
  }catch{/* collection list is advisory only */}
}
refreshCollectionList();
