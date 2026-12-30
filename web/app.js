const $=id=>document.getElementById(id)
const paths={
 panel:"M4 4h16v16H4zM10 4v16",plus:"M12 4v16M4 12h16",
 brief:"M3 7h18v13H3zM9 7V4h6v3M3 11q9 4 18 0M12 12v3",
 user:"M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21a8 7 0 0 1 16 0",
 file:"M6 3h8l5 5v13H6zM14 3v6h5M9 13h7m-7 4h5",
 search:"M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6",
 spark:"M10 3Q10 12 2 13Q10 13 10 22Q11 13 19 13Q11 12 10 3ZM19 2v6m-3-3h6",
 bookmark:"M6 3h12v18l-6-4-6 4z",clip:"M20 12l-8 8A6 6 0 0 1 4 12L14 2a4 4 0 0 1 6 6L10 18a2 2 0 0 1-3-3l9-9",
 send:"M12 20V4M5 11l7-7 7 7",close:"M5 5l14 14M5 19 19 5"}
for(const el of document.querySelectorAll('[data-icon]')){
 el.insertAdjacentHTML('afterbegin','<svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"><path d="'+paths[el.dataset.icon]+'"/></svg>')
}
function node(tag,text,cls){
 const el=document.createElement(tag)
 el.textContent=text
 if(cls)el.className=cls
 return el
}
const headers={'X-Scout':'1','X-Session':crypto.randomUUID()}
window.addEventListener('pagehide',e=>{
 if(!e.persisted)fetch('/api/end',{method:'POST',headers,keepalive:true}).catch(()=>{})
})
async function api(path,body){
 const options={headers:{...headers}}
 if(body){
   options.method='POST'
   if(body instanceof FormData)options.body=body
   else{options.headers['Content-Type']='application/json';options.body=JSON.stringify(body)}
 }
 const res=await fetch('/api/'+path,options)
 const data=await res.json()
 const timing=res.headers.get('Server-Timing')?.match(/backend;dur=([0-9.]+)/)
 const trace={backendMs:timing?Number(timing[1]):null,requestId:res.headers.get('X-Request-ID')}
 if(path==='chat')Object.assign(data,trace)
 if(!res.ok)throw Object.assign(Error(typeof data.detail==='string'?data.detail:'Request failed. Please try again.'),trace,{status:res.status})
 return data
}
let state={jobs:[],profile:{}},active,library=false,pending,busy=false
sessionStorage.removeItem('chats')
const chats=[]
async function refresh(){
 state=await api('state')
 $('count').textContent=state.jobs.length
 if(state.fetched_at)document.querySelector('[data-action="Fetch the latest jobs"]').title='Last fetched '+new Date(state.fetched_at).toLocaleString()
 document.querySelector('[data-action="Fetch the latest jobs"] small').textContent=
   state.fetched_at && Date.now()-Date.parse(state.fetched_at)<86400000?'Use recent results':'Search the last 24 hours'
 $('edit').lastChild.textContent=state.resume?'My résumé':'Add résumé'
 if(library)filter()
}
function showExplanation(host,assessment,detail){
 host.replaceChildren(node('p',detail.reason))
 for(const [name,items] of [
  ['Strengths',detail.strengths],['Skill gaps',detail.skill_gaps],
  ['Mandatory requirements',detail.mandatory_requirements.map(r=>r.requirement+' — '+r.status.replaceAll('_',' '))]
 ]){
  if(!items.length)continue
  const list=node('ul','')
  for(const item of items)list.append(node('li',item))
  host.append(node('b',name),list)
 }
 appendScores(host,assessment)
}
function appendScores(host,assessment,open=false){
 const breakdown=node('details','')
 breakdown.open=open
 breakdown.append(node('summary','Score breakdown'))
 for(const [key,val] of Object.entries(assessment.scores)){
  const row=node('div',key.replaceAll('_',' '),'rating')
  row.append(node('strong',val===null?'N/A':val+'/5'))
  breakdown.append(row)
 }
 host.append(breakdown)
}

async function viewDetails(job,button,host){
 if(job.explanation){
  host.hidden=!host.hidden
  button.textContent=host.hidden?'View details':'Hide details'
  button.setAttribute('aria-expanded',String(!host.hidden))
  return
 }
 if(busy)return
 const started=performance.now()
 busy=button.disabled=$('send').disabled=true
 runningTask=crypto.randomUUID()
 $('stop').hidden=$('stop').disabled=false
 $('stop').textContent='Stop task'
 host.hidden=false
 button.setAttribute('aria-expanded','true')
 button.textContent='Generating…'
 const tick=()=>{host.textContent='Explaining your match · '+duration(performance.now()-started)}
 tick()
 const clock=setInterval(tick,500)
 try{
  const reply=await api('chat',{session:'details',text:'View details',task_id:runningTask,
    detail_rank:job.rank, ranked_at:state.ranked_at})
  if(!reply.explanation)throw Error(reply.text)
  job.explanation=reply.explanation
  showExplanation(host,job.assessment,job.explanation)
  host.append(node('small','Took '+duration(performance.now()-started),'duration'))
 }catch(err){
  host.textContent=err.message
  if(err.status===502)appendScores(host,job.assessment,true)
 }finally{
  clearInterval(clock)
  runningTask=null
  $('stop').hidden=true
  busy=button.disabled=$('send').disabled=false
  button.textContent=job.explanation?'Hide details':'View details'
 }
}
function jobCard(job){
 const card=node('article','','job')
 const link=node('a',job.title+' ↗')
 if(job.jobUrl?.startsWith('https://'))link.href=job.jobUrl
 link.target='_blank';link.rel='noopener noreferrer'
 card.append(link,node('p',[job.company||job.board,job.location].filter(Boolean).join(' · ')))
 const a=job.assessment
 if(a){
  const score=node('div','#'+job.rank+' · '+a.overall_score+'/100 · '+a.recommendation.toLowerCase().replaceAll('_',' ')+' · '+a.confidence+' confidence','score')
  card.append(score)
  if(a.best_matching_role)card.append(node('small','Best role · '+a.best_matching_role))
  const host=node('div','','explanation')
  host.id='details-'+job.rank
  host.hidden=true
  host.setAttribute('aria-live','polite')
  if(job.explanation)showExplanation(host,a,job.explanation)
  const button=node('button','View details','view')
  button.setAttribute('aria-expanded','false')
  button.setAttribute('aria-controls',host.id)
  button.onclick=()=>viewDetails(job,button,host)
  card.append(button,host)
 }
 if(job.applyUrl?.startsWith('https://')&&job.applyUrl!==job.jobUrl){
  const apply=link.cloneNode();apply.href=job.applyUrl;apply.textContent='Apply ↗';card.append(apply)
 }
 return card
}
function duration(ms){
 if(ms<1000)return Math.max(1,Math.round(ms))+' ms'
 if(ms<60000)return (ms/1000).toFixed(2)+' s'
 return Math.floor(ms/60000)+' min '+Math.floor(ms/1000%60)+' s'
}
function tick(){
 const label=$('elapsed')
 if(label&&active?.waiting)label.textContent=((performance.now()-active.started)/1000).toFixed(1)+' s elapsed'
}
function render(){
 $('welcome').hidden=library||!!active
 $('thread').hidden=!active||library
 $('library').hidden=!library
 $('title').textContent=library?'Job matches':active?.title||'Job search assistant'
 $('personalized').classList.toggle('active',library)
 $('recent').replaceChildren()
 if(!chats.length)$('recent').append(node('small','No conversations yet'))
 for(const chat of chats){
  const b=node('button',chat.title,chat===active&&!library?'active':'')
  b.onclick=()=>show(chat);$('recent').append(b)
 }
 $('thread').replaceChildren()
 for(const msg of active?.messages||[]){
  const el=node('div',msg.text,msg.user?'user':'bot')
  if(msg.explanation){
   const host=node('div','','explanation')
   showExplanation(host,msg.assessment,msg.explanation)
   el.append(host)
  }
  if(msg.personalized){
   const link=node('button','Open personalized jobs →','view')
   link.onclick=()=>show(null,true)
   el.append(link)
  }
  if(msg.elapsedMs!=null){
   const label=node('small','Took '+duration(msg.elapsedMs),'duration')
   label.title=[msg.backendMs!=null?'Backend '+duration(msg.backendMs):'',msg.requestId?'Request ID '+msg.requestId:''].filter(Boolean).join(' · ')
   el.append(label)
  }
  $('thread').append(el)
 }
 if(active?.waiting){
  const wait=node('div','','bot')
  const status=node('span',active.status||'Working on your request…')
  status.id='taskStatus'
  wait.append(status)
  const timer=node('small','','duration')
  timer.id='elapsed'
  wait.append(timer)
  $('thread').append(wait)
  tick()
 }
 $('scroll').scrollTop=library?0:$('scroll').scrollHeight
}
function show(chat,view=false){
 document.body.classList.remove('mobile')
 active=chat;library=view
 if(library){$('filter').value='';filter()}
 render()
}
let matches=[],offset=0
function filter(){
 const q=$('filter').value.trim().toLowerCase()
 matches=state.jobs.filter(j=>[j.title,j.company,j.board,j.location].join(' ').toLowerCase().includes(q))
 const date=state.ranked_at?' · Last evaluated '+new Date(state.ranked_at).toLocaleString():''
 let summary=matches.length+(matches.length===1?' match':' matches')+date
 if(!state.jobs.length){
  summary=state.unscored?'No matches available. The last evaluation had errors. Check Qwen and try again.':
    state.ranked_at?'No eligible matches from your last evaluation.':'Personalize your jobs to see ranked matches here.'
 }else if(state.unscored)summary+=' · Some jobs could not be scored.'
 $('summary').textContent=summary
 $('rank').hidden=!!state.jobs.length
 $('filter').hidden=!state.jobs.length
 offset=0;$('results').replaceChildren();more()
}
function more(){
 for(const job of matches.slice(offset,offset+20))$('results').append(jobCard(job))
 offset+=20;$('more').hidden=offset>=matches.length
}
function profile(retry){
 document.body.classList.remove('mobile')
 pending=retry
 $('preferences').reset()
 for(const [k,v] of Object.entries(state.profile))$('preferences').elements[k].value=v.join(', ')
 $('filename').textContent=state.resume||'PDF, DOCX, TXT or MD'
 $('error').textContent=''
 $('save').textContent=retry?'Rank jobs':'Use profile'
 $('dialog').showModal()
}
$('preferences').onsubmit=async e=>{
 e.preventDefault();$('save').disabled=true
 try{
  await api('profile',new FormData(e.target));await refresh()
  $('dialog').close()
  if(pending)send(pending)
 }catch(err){$('error').textContent=err.message}
 finally{$('save').disabled=false}
}
let runningTask
$('stop').onclick=async()=>{
 const task_id=runningTask
 if(!task_id)return
 $('stop').disabled=true
 $('stop').textContent='Stopping…'
 try{
  const result=await api('stop',{task_id})
  if(!result.stopped&&runningTask===task_id)throw Error()
 }catch{
  if(runningTask===task_id){
   $('stop').disabled=false
   $('stop').textContent='Retry stop'
  }
 }
}
async function pollStatus(chat,task){
 try{
  const info=await api('progress')
  if(task!==runningTask||info.task_id!==task)return
  const stages={explaining:'Explaining your match…',extracting:'Extracting your résumé profile…',routing:'Waiting for the intent router…',fetch:'Checking job sources…',personalize:'Preparing your profile…'}
  chat.status=info.stage==='ranking'
    ? 'Ranking jobs · '+info.completed+' of '+info.total+' completed · '+info.active+' active · '+info.pending+' pending'+(info.retrying?' · '+info.retrying+' retrying':'')+(info.failed?' · '+info.failed+' failed':'')
    : stages[info.stage]||'Working on your request…'
  if(chat===active&&$('taskStatus'))$('taskStatus').textContent=chat.status
 }catch{}
}
async function send(text){
 if(!text||busy)return
 if(!active||library){
  active={id:crypto.randomUUID(),title:text.slice(0,56),messages:[]}
  chats.unshift(active);library=false
 }
 const chat=active
 chat.messages.push({text,user:true})
 busy=chat.waiting=$('send').disabled=true
 runningTask=crypto.randomUUID()
 $('stop').hidden=$('stop').disabled=false
 $('stop').textContent='Stop task'
 chat.started=performance.now()
 const clock=setInterval(tick,100)
 const monitor=setInterval(()=>pollStatus(chat,runningTask),3000)
 $('message').value='';$('message').style.height='auto'
 render()
 try{
  const reply=await api('chat',{session:chat.id,text,task_id:runningTask})
  reply.elapsedMs=performance.now()-chat.started
  chat.messages.push(reply)
  await refresh().catch(()=>{})
  if(reply.profile&&chat===active&&!$('dialog').open)profile(reply.retry?text:null)
 }catch(err){chat.messages.push({text:err.message,elapsedMs:performance.now()-chat.started,requestId:err.requestId,backendMs:err.backendMs})}
 finally{
  clearInterval(clock)
  clearInterval(monitor)
  delete chat.status
  runningTask=null
  $('stop').hidden=true
  delete chat.started
  busy=chat.waiting=$('send').disabled=false
  render()

  if(active===chat&&!library){
   const last=$('thread').lastElementChild
   if(last?.offsetHeight>$('scroll').clientHeight)last.scrollIntoView()
  }
 }
}
$('compose').onsubmit=e=>{e.preventDefault();send($('message').value.trim())}
$('message').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('compose').requestSubmit()}}
$('message').oninput=e=>{e.target.style.height='auto';e.target.style.height=e.target.scrollHeight+'px'}
$('new').onclick=()=>{show(null);$('message').focus()}
$('review').onclick=$('personalized').onclick=()=>{show(null,true);refresh()}
$('more').onclick=more;$('filter').oninput=filter
$('close').onclick=()=>$('dialog').close()
for(const b of document.querySelectorAll('.profile'))b.onclick=()=>profile(null)
for(const b of document.querySelectorAll('[data-action]'))b.onclick=()=>send(b.dataset.action)
for(const id of ['open','collapse','shade'])$(id).onclick=()=>document.body.classList.toggle(innerWidth<=780?'mobile':'collapsed')
render();refresh().catch(()=>{$('title').textContent='Could not connect to Scout'})
