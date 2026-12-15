'use strict';
const content=document.querySelector('#content');
const status=document.querySelector('#status');
const sessionActions=document.querySelector('#session-actions');
let session;
let countdown;
let generation=0;
const labels={concepts:'Concepts',application:'Practical application',problem_solving:'Problem-solving',architecture:'Architecture',strategy:'Strategy',capstone:'Capstone'};
function node(tag,text,attrs={}) {
  const el=document.createElement(tag);
  if(text!==undefined) el.textContent=String(text);
  for(const [name,val] of Object.entries(attrs)) if(val!==undefined) el.setAttribute(name,val);
  return el;
}
function resetView(){ clearInterval(countdown);generation++;content.replaceChildren(); status.textContent=''; }
async function api(path, data) {
  const req=data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':session?.csrf||''},body:JSON.stringify(data)};
  const res=await fetch('/api/'+path,req);
  if (!res.ok) {
    let detail;
    try{detail=(await res.json()).detail;}catch{}
    throw new Error(typeof detail==='string'?detail:'Request failed ('+res.status+').');
  }
  return res.status===204 ? null : res.json();
}
function button(text, action) {
  const el=node('button',text,{type:'button'});
  el.onclick=async()=>{el.disabled=true;try{await action();}catch(e){status.textContent=e.message;}finally{el.disabled=false;}};
  return el;
}
function field(parent,title,input) {
  const label=node('label',title+' ');
  label.append(input);parent.append(label);return input;
}
function section(parent,title,tag='section') {
  const panel=node(tag,undefined,{class:'card'});
  panel.append(node('h2',title));parent.append(panel);return panel;
}
function disclosure(parent,title) {
  const panel=node('details');panel.append(node('summary',title));parent.append(panel);return panel;
}
function date(s){return new Date(s*1000).toLocaleDateString();}
function link(text,href) {return node('a',text,{href});}
function score(parent,result) {
  parent.append(node('p',result.display+'% · '+result.band+' · '+result.result));
  if(result.focus?.length)parent.append(node('p','Review these competencies before your next attempt: '+result.focus.join(', ')+'.'));
  for(const [skill,value] of Object.entries(result.competencies||{})){
    const labelled=node('label',skill+' · '+value+'% ');
    labelled.append(node('progress',undefined,{value,max:100}));parent.append(labelled);
  }
  for(const feedback of result.feedback||[]) parent.append(node('p',feedback));
}
function login(){
  resetView();
  const panel=section(content,'Sign in');
  const email=field(panel,'Email',node('input',undefined,{type:'email',autocomplete:'username',required:''}));
  const pw=field(panel,'Password',node('input',undefined,{type:'password',autocomplete:'current-password',required:''}));
  panel.append(button('Sign in',async()=>{session=await api('login',{email:email.value,password:pw.value});await openHome();}));
}
async function openHome(){
  session=await api('me');
  sessionActions.replaceChildren(button('Dashboard',openHome),button('Sign out',async()=>{await api('logout',{});session=null;sessionActions.replaceChildren();login();}));
  if(session.role==='learner') await learner(); else await admin();
}
async function learner(){
  const [data,appeals]=await Promise.all([api('dashboard'),api('appeals')]);resetView();
  content.append(node('h2','My Assessments & Certifications'),node('p','Signed in as '+session.name));
  if(session.mode==='test')content.append(node('p','Testing environment. Any credential issued here is a test credential.',{class:'test'}));
  const grid=node('div',undefined,{class:'grid'});content.append(grid);
  for(const exam of data.exams){
    const card=section(grid,exam.title);
    card.append(node('p',exam.eligible?'Learning eligibility confirmed.':exam.note),node('p',exam.settings.minutes+' minutes · '+exam.remaining+' attempts remaining.'));
    const open=exam.attempts.find(a=>a.state==='active');
    if(open)card.append(button('Resume exam',()=>openExam(open.id)));
    else if(exam.eligible && exam.remaining>0)card.append(button('Review rules and start',()=>instructions(exam)));
    for(const attempt of exam.attempts){
      const details=disclosure(card,'Attempt '+attempt.id.slice(0,8)+' · '+attempt.state);
      if(attempt.result){
        score(details,attempt.result);
        const previous=appeals.filter(row=>row.attempt_id===attempt.id);
        previous.forEach(row=>details.append(node('p','Review request '+row.state+(row.resolution?' · '+row.resolution:''))));
        if(!previous.some(row=>row.state==='open')){
          const note=field(details,'Reason for a result review',node('textarea',undefined,{maxlength:3000}));
          details.append(button('Request review',async()=>{await api('appeal/'+attempt.id,{message:note.value});await learner();}));
        }
      }
    }
  }
  const credentials=section(content,'Issued credentials');
  if(!data.credentials.length)credentials.append(node('p','No credentials issued yet.'));
  for(const c of data.credentials){
    const panel=disclosure(credentials,c.title+' · '+c.status);
    panel.append(node('p',date(c.issued)+' · '+c.code),link('Public verification','/verify/'+c.code));
    if(c.status==='valid'){
      panel.append(node('p'),link('Download PDF','/api/credential/'+c.code+'/pdf'));
      const name=field(panel,'Show my verified name on the public verification page',node('input',undefined,{type:'checkbox'}));
      name.checked=!!c.show_name;
      panel.append(button('Save visibility',async()=>{await api('credential/'+c.code+'/privacy',{show:name.checked});status.textContent='Visibility saved.';}));
      if(c.kind==='competency' && !c.code.startsWith('test-')){
        const linkedin=disclosure(panel,'Add to LinkedIn manually');
        linkedin.append(node('p','In your LinkedIn profile, open Licenses & Certifications and add the credential with the fields below. LinkedIn does not independently endorse this award.'),
          node('pre','Name: '+c.title+'\nIssuing organisation: SkillForgeAI\nIssue date: '+date(c.issued)+'\nCredential ID: '+c.code+'\nCredential URL: '+location.origin+'/verify/'+c.code));
      }
    }
  }
}
function instructions(exam){
  resetView();
  const panel=section(content,exam.title);
  panel.append(node('p','You have '+exam.settings.minutes+' minutes. The server deadline continues while offline. Only acknowledged saved answers are assessed. Answer every item to qualify for either award.'),
    node('p','Passing score: 85% before display rounding. Written answers are graded for accuracy, reasoning, feasibility, risk awareness, relevance and completeness. The examiner confirms the result before an administrator verifies identity and issues a credential.'));
  if(exam.stage===6){
    panel.append(node('p','All six layers must reach 70%, the capstone must reach 80%, and all critical checks must pass. The capstone is in this timed session.'),
      node('p',Object.entries(exam.settings.master_weights).map(([k,v])=>labels[k]+' '+v+'%').join(' · ')));
  }
  panel.append(node('p','Wait between attempts: '+exam.settings.wait_hours+' hours. One full attempt determines an award.'),button('Start timed assessment',async()=>{const a=await api('start/'+exam.stage,{});await openExam(a.id,a);}),button('Back',learner));
}
async function openExam(id,loaded){
  let attempt=loaded||await api('attempt/'+id);
  resetView();
  if(attempt.state!=='active'){
    const panel=section(content,'Assessment '+attempt.state);if(attempt.result)score(panel,attempt.result);
    panel.append(button('Dashboard',learner));return;
  }
  const view=generation;
  const heading=section(content,'Active assessment');
  const timer=node('p',undefined,{role:'timer'});heading.append(timer);
  const saved=node('p',undefined,{role:'status'});heading.append(saved);
  let pending=Promise.resolve(), unsaved=new Set(), submitting=false;
  function updateClock(){
    if(view!==generation) return;
    const left=Math.max(0,attempt.deadline-Math.floor(Date.now()/1000));
    timer.textContent='Time remaining: '+Math.floor(left/60)+':'+String(left%60).padStart(2,'0');
    if(!left){clearInterval(countdown);status.textContent='Time is up. Reconnect or reload to see your saved outcome.';openExam(id).catch(e=>status.textContent=e.message);}
  }
  countdown=setInterval(updateClock,1000);updateClock();
  function queue(qid,value){
    if(submitting) return;
    unsaved.add(qid);saved.textContent='Saving…';
    pending=pending.then(async()=>{
      if(view!==generation)return;
      try{
        const next=await api('attempt/'+id,{qid,answer:value,revision:attempt.revision});
        if(next.state!=='active'){await openExam(id,next);return;}
        attempt=next;unsaved.delete(qid);
        saved.textContent=unsaved.size?'Other changes still pending.':'Saved on server.';
      }catch(e){saved.textContent='Answer not saved. Edit or retry when connected. '+e.message;}
    });
  }
  for(const [i,q] of attempt.questions.entries()){
    const card=node('fieldset');
    card.append(node('legend',(i+1)+'. '+q.prompt));
    const answer=attempt.answers[q.id];
    if(q.kind==='written'||q.kind==='number'){
      const input=q.kind==='written'?node('textarea',undefined,{maxlength:8000,'aria-label':'Answer '+(i+1)}):node('input',undefined,{'aria-label':'Answer '+(i+1),inputmode:'decimal',maxlength:40});
      input.value=answer||'';
      input.onchange=()=>queue(q.id,input.value.trim()||null);
      card.append(input,button('Save answer',()=>queue(q.id,input.value.trim()||null)));
    }else if(q.kind==='sequence'){
      const rows=q.choices.map((_,idx)=>{
        const select=node('select',undefined,{'aria-label':'Position '+(idx+1)});
        select.append(node('option','Choose',{value:''}));
        q.choices.forEach((choice,j)=>select.append(node('option',choice,{value:j})));
        select.value=answer?.[idx]??'';
        field(card,'Position '+(idx+1),select);return select;
      });
      card.append(button('Save order',()=>{
        const values=rows.map(el=>el.value);
        if(values.includes('')||new Set(values).size!==values.length)throw new Error('Choose each option once.');
        queue(q.id,values.map(Number));
      }));
    }else{
      const list=q.choices.map((choice,j)=>{
        const input=node('input',undefined,{type:q.kind==='single'?'radio':'checkbox',name:q.id});
        input.checked=(answer||[]).includes(j);const label=node('label');label.append(input,document.createTextNode(' '+choice));card.append(label);return input;
      });
      const chosen=()=>list.flatMap((el,j)=>el.checked?[j]:[]);
      for(const el of list)el.onchange=()=>queue(q.id,chosen().length?chosen():null);
      card.append(button('Save selection',()=>queue(q.id,chosen().length?chosen():null)));
    }
    content.append(card);
  }
  content.append(button('Submit assessment',async()=>{
    submitting=true;
    try{
      await pending;
      if(view!==generation)return;
      if(unsaved.size)throw new Error('Some answers are not saved. Retry saving before submitting.');
      if(!confirm('Submit the answers saved on the server? This closes the attempt.'))return;
      const next=await api('attempt/'+id,{revision:attempt.revision,submit:true});
      await openExam(id,next);
    }finally{submitting=false;}
  }));
}
async function admin(){
  const data=await api('admin');resetView();
  content.append(node('h2',session.role==='admin'?'Assessment administration':'Examiner review'));
  if(session.mode==='test')content.append(node('p','Testing environment. Test credentials are marked and unsuitable for professional use.',{class:'test'}));
  const work=section(content,'Examiner queue');
  for(const a of data.attempts){
    const panel=disclosure(work,'Stage '+a.stage+' · learner #'+a.user_id+' · '+a.state+' · '+a.id.slice(0,8));
    if(a.state==='review')panel.append(button('Grade written answers',()=>reviewForm(a.id)));
    if(a.result){score(panel,a.result);
      if(session.role==='admin'&&a.result.result!=='incomplete'){
        const ref=field(panel,'Verified identity review reference',node('input',undefined,{maxlength:350}));
        panel.append(button('Approve issuance',async()=>{const c=await api('admin/action/issue',{id:a.id,reference:ref.value});status.textContent='Credential issued: '+c.code;}));
      }
    }
  }
  const stats=section(content,'Assessment analytics');
  for(const row of data.analytics)stats.append(node('p','Stage '+row.stage+' · attempts '+row.attempts+' · finalised '+(row.completed||0)+' · passed '+(row.pass||0)));
  stats.append(button('Load item facility and group contrast',async()=>{
    const items=await api('admin/items');
    stats.append(node('pre',items.map(x=>x.item+' · n='+x.n+' · facility '+(x.facility*100).toFixed(1)+'% · upper/lower contrast '+(x.upper_lower_difference===null?'insufficient groups':x.upper_lower_difference.toFixed(3))).join('\n')||'No final attempts.'));
  }));
  if(session.role!=='admin')return;
  stats.append(link('Download aggregate CSV','/api/admin/report'));
  const learners=section(content,'Learners and audit');
  learners.append(node('pre',data.users.map(u=>'#'+u.id+' '+u.name+' · '+u.role).join('\n')));
  disclosure(learners,'Recent audit events').append(node('pre',data.audit.map(log=>date(log.at)+' · #'+log.actor+' · '+log.action+' · '+log.target).join('\n')));
  const actions=section(content,'Configuration and evidence entry');
  const type=field(actions,'Administrative action',node('select'));
  const examples={
    completion:{learner:2,stage:1,module:'Introduction to AI for Beginners',reference:'Verified learning evidence reference'},
    settings:{stage:1,minutes:45,attempts:3,wait_hours:48,draw:12},
    accommodation:{learner:2,stage:1,extra:15,max_attempts:null,wait_hours:null,reason:'Approved support reference'},
    'save-question':{id:'custom-stage1-v1',stage:1,module:'Introduction to AI for Beginners',skill:'AI Foundations',layer:'stage',kind:'single',difficulty:'foundational',prompt:'Write a mapped, reviewed assessment item.',choices:['Option A','Option B'],answer:[0],rationale:'Enter reviewed rationale.',critical:false},
    'approve-question':{id:'S1-01',reference:'Examiner review, validation and rights record'},
    'retire-question':{id:'S1-01',reference:'Retirement rationale'},
    revoke:{id:'credential ID',reason:'Decision record'},
    supersede:{id:'credential ID',reason:'Replacement decision record'},
    expire:{id:'credential ID',reason:'Approved expiry decision'},
    'resolve-appeal':{id:'appeal ID',resolution:'Document review outcome and follow-up'}
  };
  for(const key of Object.keys(examples))type.append(node('option',key,{value:key}));
  const editor=field(actions,'Action data (JSON)',node('textarea',undefined,{rows:8}));
  const fill=()=>editor.value=JSON.stringify(examples[type.value],null,2);
  type.onchange=fill;fill();
  actions.append(button('Apply administrative action',async()=>{await api('admin/action/'+type.value,JSON.parse(editor.value));await admin();status.textContent='Action recorded.';}));
  const bank=section(content,'Question bank');
  for(const row of data.bank){
    const q=JSON.parse(row.data), item=disclosure(bank,row.id+' · '+row.status+' · '+q.skill);
    item.append(node('p',q.prompt),node('pre',JSON.stringify(q,null,2)));
    if(row.evidence) item.append(node('p','Review reference: '+row.evidence));
  }
  const issues=section(content,'Appeals and issued credentials');
  for(const row of data.appeals)issues.append(node('p',row.id+' · '+row.state+' · '+row.message+(row.resolution?' · '+row.resolution:'')));
  for(const row of data.credentials)issues.append(node('p',row.code+' · '+row.kind+' · '+row.status));
}
async function reviewForm(id){
  const items=await api('admin/grade/'+id);resetView();
  const panel=section(content,'Independent written review');
  const responses={};
  for(const item of items){
    const card=section(panel,item.id);
    card.append(node('p',item.prompt),node('pre',item.answer));
    const dimensions={};
    for(const [key,anchor] of Object.entries(item.rubric)){
      card.append(node('p',anchor));
      dimensions[key]=field(card,key+' (0–4)',node('input',undefined,{type:'number',min:0,max:4,step:1,value:0}));
    }
    const note=field(card,'Written review feedback',node('textarea',undefined,{maxlength:2000}));
    const gate=field(card,'Critical requirement satisfied',node('input',undefined,{type:'checkbox'}));
    if(!item.critical)gate.disabled=true;
    responses[item.id]={dimensions,note,gate};
  }
  panel.append(button('Confirm grades',async()=>{
    const grades={};
    for(const [key,entry] of Object.entries(responses)){
      if(Object.values(entry.dimensions).some(el=>!el.value||!el.validity.valid))throw new Error('Review all rubric scores.');
      grades[key]={dimensions:Object.fromEntries(Object.entries(entry.dimensions).map(([k,el])=>[k,Number(el.value)])),note:entry.note.value,passes_critical:entry.gate.checked};
    }
    await api('admin/grade/'+id,grades);await admin();
  }));
}
async function verify(){
  resetView();
  const code=location.pathname.split('/')[2]||'';
  try{
    const v=await api('verify/'+encodeURIComponent(code));
    const panel=section(content,v.title);
    if(v.test)panel.append(node('p','Test credential. Not for professional use.',{class:'test'}));
    panel.append(node('p','Issuer: '+v.issuer),node('p','Status: '+v.status),node('p','Issue date: '+date(v.issued)),node('p','Credential ID: '+v.code),
      node('p',v.name?'Holder: '+v.name:'Holder name is private.'));
  }catch(e){const panel=section(content,'Credential verification');panel.append(node('p',e.message));}
}
if(location.pathname.startsWith('/verify/')) verify();else openHome().catch(e=>{login();if(!e.message.includes('Sign in'))status.textContent=e.message;});
