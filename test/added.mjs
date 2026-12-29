// npm run test:added - a CR e-mail made by hand for a site that is in no plan comes into the e-mail loop, and is never sent twice. Needs a clean LOCAL copy, never the live one.
import { makePlan, parse } from './plan.mjs';
import { cairoDay } from '../public/js/shared.js';
const B='http://127.0.0.1:'+(process.env.PORT||8787); let ok=0; const t=(n,c,x='')=>{console.log(c?'  ok ':'FAIL ',n,x);c?ok++:process.exitCode=1;};
const raw=(p,b,tk)=>fetch(B+p,{method:b?'POST':'GET',headers:{authorization:'Bearer '+tk,'content-type':'application/json'},body:b&&JSON.stringify(b)}), login=async(u,p='1234')=>(await raw('/api/login',{username:u,password:p},'')).json();
const call=async(k,p,b)=>{const r=await raw(p,b,k); return {s:r.status,...await r.json()};}, D=(n)=>cairoDay(Date.now()+n*864e5);
const H=['Site Name','Region','Type','RAN action','owner','SBC'], R=(site,type='New',o='Hany Adel')=>[site,'Cairo',type,'BB Swap Action',o,'Afro'];
const up=async(k,rows,day)=>(await call(k,'/api/admin/plan',{filename:'p.xlsx',fileB64:'AAAA',tabs:parse(makePlan({'C-Band':[H,...rows]})).tabs,day})).s;
let A=(await login('admin')).token; await raw('/api/password',{oldPassword:'1234',newPassword:'boss77'},A); A=(await login('admin','boss77')).token;
await raw('/api/admin/mail',{set:{to:'NOC <noc@example.com>',cc:'a@example.com',codes:{cairo:'900001',delta:'900002'}},names:Array.from({length:40},(_,i)=>[`Tech ${i}`,String(1000000100+i),'Afro'])},A);
await up(A,[R('LCAIE20020','Sharing- ORG'),R('LCAIE20021')],D(-3)); await up(A,[R('LCAIE20001'),R('LCAIE20003','New','Nour Samy')],D(0));
let n=0; const mail=(site,day,x={})=>({key:'cband:'+site,site,sbc:'Afro',cr:'900001',name:'Hand '+(++n),phone:String(1000000300+n),day,...x}), note=(...items)=>call(A,'/api/admin/mails',{items});
let r=await note(mail('LCAIE20019',D(0))); t('no loop yet: only noted',r.s===200&&r.loop.length===0);
await raw('/api/admin/loop',{owner:'Hany Adel'},A); const ka=(await call(A,'/api/admin/loop',{link:1})).key;
const sync=async(lines=[])=>{const x=await (await fetch(B+'/api/loop/sync',{method:'POST',headers:{authorization:'Bearer '+ka},body:['LTE1\tauto\t\t19',...lines].join('\n')})).text(); return Object.fromEntries(x.split('\n').filter(l=>l[0]==='J').map(l=>l.split('\t')).map(j=>[j[1]+j[3],{cr:j[7],name:j[8],share:j[5],skip:j[17],gone:j[18],hold:j[19]}]));};
const st=(site,...x)=>['S',D(0),'cband:'+site,...x].join('\t'), at=(h)=>D(0)+' '+h, job=async(s)=>(await call(A,'/api/admin/loop')).jobs.find(j=>j.site_id===s);
let e=await sync(); t('the plan alone',Object.keys(e).join()===D(0)+'LCAIE20001');
r=await note(mail('LCAIE20010',D(0)),mail('LCAIE20020',D(0)),mail('LCAIE20021',D(1)),mail('LCAIE20001',D(0)),mail('LCAIE20003',D(0)),mail('LCAIE20022',D(-1)));
t('those in no plan come in, each on its day; not one of the plan, of another owner, or of a day before',r.loop.map(y=>y.day+y.site).sort().join()===[D(0)+'LCAIE20010',D(0)+'LCAIE20020',D(1)+'LCAIE20021'].sort().join(),JSON.stringify(r.loop));
e=await sync(); const a=e[D(0)+'LCAIE20010']; t('Excel gets them, with their own CR and technician, and is told to send nothing',a.cr==='900001'&&a.name==='Hand 2'&&a.skip==='1'&&a.gone==='0'&&e[D(1)+'LCAIE20021'].skip==='1'&&e[D(0)+'LCAIE20001'].skip==='0',JSON.stringify(e));
t('the type comes from the last plan that had it; else a person has to say it',e[D(0)+'LCAIE20020'].share==='ORG'&&!e[D(0)+'LCAIE20020'].hold&&a.share===''&&a.hold.startsWith('is it Normal')&&e[D(1)+'LCAIE20021'].hold==='');
let j=await job('LCAIE20010'); t('the page says so',j.wait===true&&j.ask===true&&j.share===''&&j.skip===0&&(await job('LCAIE20001')).wait===false);
e=await sync([st('LCAIE20010','','','','','','','')]); t('not found in Outlook: still nothing is sent',e[D(0)+'LCAIE20010'].skip==='1');
e=await sync([st('LCAIE20010','asked',at('11:42'),'','','','','')]); t('found: from now on it is a site like the others',e[D(0)+'LCAIE20010'].skip==='0'&&(await job('LCAIE20010')).tcr==='asked'&&e[D(0)+'LCAIE20020'].skip==='1');
t('... and it is noted once',(await call(A,'/api/admin/mail')).made.filter(m=>m.key==='cband:LCAIE20010').length===1);
t('type: only one of the four',(await call(A,'/api/admin/loop',{type:{day:D(0),key:'cband:LCAIE20010',share:'X'}})).s===400&&(await call(A,'/api/admin/loop',{type:{day:D(0),key:'cband:LCAIE20001',share:'ETS'}})).s===404);
await call(A,'/api/admin/loop',{type:{day:D(0),key:'cband:LCAIE20010',share:''}}); e=await sync([st('LCAIE20010','open',at('11:50'),'','','','','')]); t('Normal: access is asked for',e[D(0)+'LCAIE20010'].hold===''&&(await job('LCAIE20010')).ask===false);
await note(mail('LCAIE20011',D(0))); e=await sync([[...st('LCAIE20011','asked',at('11:50'),'','','','','').split('\t'),'ETS'].join('\t')]); t('the Sharing sheet of Excel knows it',e[D(0)+'LCAIE20011'].share==='ETS'&&!e[D(0)+'LCAIE20011'].hold);
// added on the loop page first, and then its e-mail is made by hand
await call(A,'/api/admin/loop',{add:{sites:'LCAIE20012 LCAIE20020',kind:'cband',day:D(0)}}); e=await sync(); t('added on the loop page: Excel sends it',e[D(0)+'LCAIE20012'].skip==='0'&&!!e[D(0)+'LCAIE20012'].name);
await note(mail('LCAIE20012',D(0))); e=await sync(); t('... its e-mail made by hand after that: Excel does not',e[D(0)+'LCAIE20012'].skip==='1'&&e[D(0)+'LCAIE20012'].name.startsWith('Hand'));
await call(A,'/api/admin/loop',{send:{day:D(0),key:'cband:LCAIE20012'}}); e=await sync(); t('... "I did not send it": Excel does',e[D(0)+'LCAIE20012'].skip==='0');
// a plan that has it after all, a deleted plan, and out again
await up(A,[R('LCAIE20001'),R('LCAIE20020','Sharing- ORG')],D(0)); j=await job('LCAIE20020'); t('in the plan after all: still not sent twice',j.wait===true&&j.gone===false&&j.share==='ORG');
await call(A,'/api/admin/loop',{out:D(1)}); t('taken out again',!(await job('LCAIE20021')));
const live=(await call(A,'/api/admin/loop')).jobs.filter(x=>x.site_id==='LCAIE20010'); t('one row for each',live.length===1&&live[0].tcr==='open');
console.log(ok+' checks passed');
