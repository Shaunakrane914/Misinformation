// Local, inspectable routing. The actual investigations run via AegisResearch
// or the single-response endpoints in app.js.
export const routes={
 claim:['Claim verifier','Check a specific statement against the available evidence.'],
 cross:['Verifier + coverage','Two requests. Verify the statement, then trace coverage of the same claim and compare source links.'],
 topic:['Topic coverage','Find recent reporting and follow where the wording appears.'],
 company:['Scout','Research a company or ticker and review the market reporting.'],
 brand:['BrandShield','Inspect public reports about a brand or product.'],
 person:['Personal Watch','Find public statements and coverage of the named person.'],
 link:['Source reader','Read the public page. You can send a passage to the verifier afterwards.'],
 saved:['History','Retrieve a saved investigation.']
};
const commands=[
 ['company',/^(?:scout|(?:check|analyze|investigate) (?:the )?(?:stock|ticker)(?: of)?)\s*:?\s+(.+)/i],
 ['brand',/^(?:brandshield|(?:check|investigate) (?:the )?brand)\s*:?\s+(.+)/i],
 ['person',/^(?:personal watch|(?:find|check) statements (?:from|by))\s*:?\s+(.+)/i],
 ['topic',/^(?:trace|track|find|show|research) (?:the )?(?:news|reporting|coverage|reports) (?:on|of|about)\s+(.+)/i],
 ['claim',/^(?:fact[- ]?check|verify)(?: (?:whether|if))?\s*:?\s+(.+)/i],
];
export function suggest(input){
 if(/^https?:\/\/\S+$/i.test(input))return {kind:'link',subject:input};
 for(const [kind,regex] of commands){
   const match=input.match(regex);
   if(match&&match[1].trim())return {kind,subject:match[1].trim()};
 }
 if(/^\$[A-Z]{1,6}$/.test(input))return {kind:'company',subject:input.slice(1)};
 if(/^(?:what(?:'s| is) (?:new|happening|trending)|latest|news about|coverage of|who (?:is|was))\b/i.test(input))return {kind:'topic',subject:input};
 const brief=input&&input.split(/\s+/).length<=3&&!/[.?!]/.test(input);
 return {kind:brief?'topic':'claim',subject:input};
}
export function plan(kind){
 return kind==='cross'?['claim','topic']:[kind];
}
export function sharedUrls(left,right){
 const urls=report=> new Set(report.records.map(row=>row.url).filter(Boolean));
 const a=urls(left),b=urls(right);
 const same=[...a].filter(url=>b.has(url));
 return {same,left:a.size,right:b.size,additional:[...b].filter(url=>!a.has(url))};
}
export function validate(kind,q,source){
 const max={claim:10000,cross:10000,company:80,brand:200,person:200,link:4096}[kind];
 if(!q)return 'Enter a statement, topic or link.';
 if(['claim','cross'].includes(kind)&&[...q].length<5)return 'Enter at least five characters to check a claim.';
 if(max&&[...q].length>max)return 'Shorten your input to '+max.toLocaleString()+' characters.';
 if(kind==='link'&&!publicUrl(q))return 'Enter a complete public http or https link without credentials.';
 if(source&&!publicUrl(source))return 'Check the optional source URL.';
 return '';
}
function publicUrl(text){
 try{
  const url=new URL(text);return ['http:','https:'].includes(url.protocol)&&!url.username&&!url.password;
 }catch{return false}
}

// This panel exists only for the active investigation. Reports keep their
// individual evidence and verdicts even if the next specialist fails.
export function firstStatement(text){
 const lines=String(text||'').split(/\n+/).map(line=>line.trim()).filter(Boolean);
 const sentence=lines.flatMap(line=>line.split(/(?<=[.!?])\s+/))
   .find(s=>s.length>=24 && s.length<=420 && !/^(?:#|https?:|!\[|\[)/i.test(s));
 return sentence || (lines[0]||'').slice(0,420);
}
export function missionPanel(host,results,selected,popup,select,launch){
 const esc=window.escapeHtml;
 const current=results[selected];
 const before=results[selected===0?1:selected-1];
 const overlap=before?sharedUrls(before.report,current.report):null;
 const compare=()=>{
   popup('Compare investigations',`<div class="pair">${[before,current].map(({kind,report})=>`
     <article><div class="role">${esc(routes[kind][0])}</div>
     <p>${esc(report.query)}</p><h3>${esc(report.headline)}</h3><p>${esc(report.detail)}</p>
     <small>${report.records.length} records</small></article>`).join('')}</div>
     <h3>Shared source links</h3>
     <p>${overlap.left&&overlap.right?overlap.same.length+(overlap.same.length===1?' exact URL match':' exact URL matches')+' across the two record sets.':'One or both reports have no record URLs to compare.'} Different URLs can repeat the same source.</p>
     <div class="tool-list">${overlap.same.map(url=>`<a href="${esc(url)}" target="_blank" rel="noreferrer noopener">${esc(url)}</a>`).join('')}</div>`);
 };
 function follow(passage,origin){
   const report=current.report;
   let subject=passage||report.query;
   let next=passage?'claim':current.kind==='claim'?'topic':'claim';
   if(!passage&&current.kind!=='claim'){
     const row=report.lead;
     subject=firstStatement(row?.passages[0]?.text||row?.text);
     origin=row?.passages[0]?.url||row?.url;
   }
   popup('Continue the investigation',`<form id="followTask">
     <label>Send to<select id="followAgent">${Object.keys(routes).filter(k=>k!=='saved').map(k=>`<option value="${k}" ${next===k?'selected':''}>${esc(routes[k][0])}</option>`).join('')}</select></label>
     <label>Review the task<textarea id="followText" rows="5" required></textarea></label>
     <label id="followSourceLabel">Source URL (optional)<input type="url" maxlength="2048" id="followSource"></label>
     <p id="followNote"></p><p id="followError" role="alert"></p>
     <button class="primary">Run investigation →</button></form>`);
   const form=document.getElementById('followTask'), agent=form.querySelector('select'), field=form.querySelector('textarea');
   field.value=subject;
   const source=form.querySelector('#followSource');
   source.value=origin&&publicUrl(origin)&&origin.length<=2048?origin:'';
   agent.onchange=()=>{
     source.disabled=!['claim','cross'].includes(agent.value);
     form.querySelector('#followSourceLabel').hidden=source.disabled;
     form.querySelector('#followNote').textContent=routes[agent.value][1]+
       (source.disabled?' Only the task text will be sent.':' Review the statement and source before submitting.');
   };
   agent.onchange();
   form.onsubmit=e=>{
    e.preventDefault();
    const q=field.value.trim(),url=source.disabled?'':source.value.trim(),warning=validate(agent.value,q,url);
    if(warning){form.querySelector('#followError').textContent=warning;return}
    form.closest('dialog').close();launch(agent.value,q,url);
   };
 }
 host.hidden=false;
 host.innerHTML=`<div class="run-tabs">${results.map(({kind},i)=>`<button data-run="${i}" aria-pressed="${i===selected}">${String(i+1).padStart(2,'0')} &nbsp; ${esc(routes[kind][0])}</button>`).join('')}</div>
   ${before?'<button id="overlap">Compare reports ↗</button>':''}
   <button id="delegate">${current.kind==='claim'?'Trace coverage':'Check a statement'} →</button>`;
 if(overlap?.left&&overlap.right&&overlap.additional.length){
   const investigate=document.createElement('button');
   investigate.id='unseen';
   const label=overlap.additional.length===1?' other link':' other links';
   investigate.textContent=overlap.additional.length+label+' ↗';
   investigate.onclick=()=>{
     const title='Only in investigation '+(selected+1);
     const other=selected===0?2:selected;
     popup(title,'<p>These record URLs were absent from investigation '+other+'. Different links may still share wording or a source.</p><div class="tool-list"></div>');
     const list=document.querySelector('#dialogBody .tool-list');
     const urls=new Set(overlap.additional);
     const items=current.report.records.filter(row=>urls.delete(row.url));
     let start=0;
     const more=document.createElement('button');more.textContent='Show more';
     function append(){
       for(const row of items.slice(start,start+10)){
         const button=document.createElement('button');
         button.textContent=row.publisher+' · '+row.title;
         button.onclick=()=>{list.closest('dialog').close();select(selected,row)};
         list.append(button);
       }
       start+=10;
       more.hidden=start>=items.length;
     }
     more.onclick=append;list.after(more);append();
   };
   host.querySelector('#overlap').after(investigate);
 }
 host.querySelectorAll('[data-run]').forEach(b=>b.onclick=()=>select(+b.dataset.run));
 host.querySelector('#delegate').onclick=()=>follow();
 if(before)host.querySelector('#overlap').onclick=compare;
 return follow;
}
