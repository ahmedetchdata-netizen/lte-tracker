// npm run test:loop - the server's side of the e-mail loop. Needs a clean LOCAL copy running on this machine (see README); never the live one.
import * as XLSX from 'xlsx';
import { ab, makePlan, parse } from './plan.mjs';
import { shareOf } from '../src/loop.js';
import { cairoDay } from '../public/js/shared.js';
const B='http://127.0.0.1:'+(process.env.PORT||8787); let ok=0; const t=(n,c,x='')=>{console.log(c?'  ok ':'FAIL ',n,x);c?ok++:process.exitCode=1;};
const raw=(p,b,tk)=>fetch(B+p,{method:b?'POST':'GET',headers:{authorization:'Bearer '+tk,'content-type':'application/json'},body:b&&JSON.stringify(b)}), login=async(u,p='1234')=>(await raw('/api/login',{username:u,password:p},'')).json();
let A=(await login('admin')).token; const call=async(p,b,k=A)=>(await raw(p,b,k)).json(), D=(n)=>cairoDay(Date.now()+n*864e5);
const H=['Site Name','Region','Type','RAN action','owner','SBC','Access','Access Spoc'];
const tabs=(rows)=>parse(makePlan({'C-Band':[H,...rows]})).tabs, up=(rows,day)=>call('/api/admin/plan',{filename:'p.xlsx',fileB64:'AAAA',tabs:tabs(rows),day});
const R=(site,o='Hany Adel',type='New',more=[])=>[site,'Cairo',type,'BB Swap Action',o,'Afro',...more];
const P=[R('LCAIE20001'),R('LCAIE20002','Hany Adel','Sharing- ETS'),R('LCAIE20003','Someone Else'),R('LCAIE20004','Hany Adel','Sharing VOD'),R('LCAIE20005','Hany Adel','New',['','TE Rigger plan']),R('LDELE20006','Hany Adel','MOD',['Clear'])];
await up(P,D(0));
t('what a Type says about sharing',[['Sharing-ETS'],['Sharing- ETS'],['sharing ORG'],['Sharing VOD'],['Sharing'],['New']].map(([x])=>shareOf({Type:x})).join()==='ETS,ETS,ORG,VDF,SHARING,');
const page=()=>call('/api/admin/loop'), post=(b,k=A)=>raw('/api/admin/loop',b,k), sync=async(key,lines=[],mode='review',note='')=>{const r=await fetch(B+'/api/loop/sync',{method:'POST',headers:{authorization:'Bearer '+key},body:[`LTE1\t${mode}\t${note}`,...lines].join('\r\n')});const x=await r.text();return {s:r.status,x,J:x.split('\n').filter(l=>l[0]==='J').map(l=>l.split('\t'))}};
t('nothing before an owner is chosen',(await page()).jobs.length===0&&(await page()).owner==='');
t('the key waits for a password of one\'s own',(await post({link:1})).status===403); await raw('/api/password',{oldPassword:'1234',newPassword:'boss77'},A); A=(await login('admin','boss77')).token;
await raw('/api/admin/mail',{set:{to:'NOC <noc@example.com>',cc:'a@example.com',codes:{cairo:'900001',delta:'900002'}},names:[['Sami Ali','0100 000 0001','Afro'],['Mona Adel','1000000002','RED'],['Ali Omar','1000000003','RED']]},A);
await post({owner:'Hany Adel'}); let p=await page();
t('the sites of the owner, and nobody else\'s',p.jobs.map(j=>j.site_id).join()==='LCAIE20001,LCAIE20002,LCAIE20004,LCAIE20005,LDELE20006'&&p.linked===false,p.jobs.map(j=>j.site_id).join());
t('each with its CR number and a technician',p.jobs.every(j=>j.cr===(j.site_id[1]==='C'?'900001':'900002')&&j.name&&/^1\d{9}$/.test(j.phone)&&j.sbc)&&new Set(p.jobs.map(j=>j.name)).size===3);
t('sharing, the plan\'s own Access column and the rigger plan',p.jobs.map(j=>j.share).join()===',ETS,VDF,,'&&p.jobs[4].accessBy==='plan'&&p.jobs[3].hold==='TE rigger plan'&&!p.jobs[0].hold);
const key=(await (await post({link:1})).json()).key; t('a key of its own for Excel',/^[0-9a-f]{48}$/.test(key)&&(await page()).linked===true&&!JSON.stringify(await page()).includes(key));
t('no key, no list',(await sync('0'.repeat(48))).s===401&&(await sync('')).s===401&&(await fetch(B+'/api/loop/sync',{method:'POST',headers:{authorization:'Bearer '+A},body:'LTE1\toff'})).status===401&&(await raw('/api/admin/overview',null,key)).status===401);
let s=await sync(key); const T=s.x.split('\n').find(l=>l[0]==='T').split('\t');
t('the list, the template and an end',s.s===200&&s.x.startsWith('LTE1\ton\n')&&s.x.endsWith('\nEND\n')&&s.J.length===5&&s.J.every(j=>j.length===20)&&T[1]==='noc@example.com'&&T[3].includes('@@SITE@@')&&T[3].includes('@@PHONE@@')&&s.J[0][11]==='Open TCR // Site LCAIE20001'&&s.J[0][6]==='BB Swap Action');
t('the same people the next time',JSON.stringify((await sync(key)).J)===JSON.stringify(s.J)); t('the page sees Excel',(await page()).seen.mode==='review');
const K='cband:LCAIE20001', st=(k,...x)=>['S',D(0),k,...x].join('\t'), row=async(k=K)=>(await page()).jobs.find(j=>j.site_key===k), clear=async(k=K)=>(await call('/api/admin/requests')).clearance.find(c=>c.site_key===k), gate=async(site='LCAIE20001')=>{const a=(await login('Afro')).token;return (await call('/api/my/sites',null,a)).sites.find(x=>x.siteId===site).gate};
await sync(key,[st(K,'asked',D(0)+' 08:00')],'auto','call 01000000000 now'); let j=await row();
t('asked: the site still waits, the e-mails page knows',j.tcr==='asked'&&j.tcr_at===D(0)+' 08:00'&&!(await clear())&&(await call('/api/admin/mail')).made.some(m=>m.key===K&&m.name===j.name)&&(await page()).seen.note==='call … now');
await sync(key,[st(K,'open',D(0)+' 08:20','asked',D(0)+' 08:21')]); t('open: CR approved for everybody',(await clear()).cr==='approved'&&(await clear()).updated_by==='Outlook'&&(await gate()).cr==='approved'&&!(await gate()).ready&&!(await row()).crBy);
await sync(key,[st(K,'open',D(0)+' 08:20','problem',D(0)+' 08:30','','','Access is not clear, call 0123 456 78-90')]); j=await row(); t('a problem is shown, without phones',(await clear()).access==='problem'&&j.need==='Access is not clear, call …');
await sync(key,[st(K,'open',D(0)+' 08:20','clear',D(0)+' 09:00')]); t('clear: the supplier may start',(await gate()).ready&&(await row()).need===''&&!(await row()).accessBy);
await call('/api/admin/clearance',{items:[{key:K,access:'problem'}]}); await sync(key,[st(K,'open',D(0)+' 08:20','clear',D(0)+' 09:00')]); t('what a person sets afterwards stays',(await clear()).access==='problem'); await call('/api/admin/clearance',{items:[{key:K,access:'clear'}]});
await call('/api/my/feedback',{key:K,status:'done',text:'Integrated'}); s=await sync(key); t('done on the site: Excel is told, to close the TCR',s.J.find(x=>x[2]===K)[16]==='1'&&s.J.filter(x=>x[16]==='1').length===1);
await sync(key,[st(K,'open',D(0)+' 08:20','clear',D(0)+' 09:00','closed',D(0)+' 18:00')]); t('closed',(await clear()).cr==='closed'&&(await clear()).cr_day===D(0)&&!(await row()).closeBy);
const K2='cband:LCAIE20005'; await call('/api/admin/clearance',{items:[{key:K2,cr:'approved',access:'clear'}]}); s=await sync(key); let q=s.J.find(x=>x[2]===K2); t('set by hand on the site: Excel does not ask for it',q[13]==='hand'&&q[14]==='hand');
await post({skip:{day:D(0),key:K2,on:true}}); t('a site can be left out',(await sync(key)).J.find(x=>x[2]===K2)[17]==='1');
await sync(key,['S\t'+D(0)+'\tcband:LCAIE20003\topen\t','S\tx\ty\tz','rubbish',st('cband:LCAIE20002','<b>','x','clear','25:00')]); t('nonsense and other people\'s sites change nothing',!(await clear('cband:LCAIE20003'))&&(await row('cband:LCAIE20002')).tcr===''&&(await row('cband:LCAIE20002')).access==='clear'&&(await row('cband:LCAIE20002')).access_at==='');
await sync(key,[st('cband:LCAIE20002','','','','','','','','ETS')]);
// tomorrow's plan comes in the evening, while the sites of today are still open
const K4='cband:LCAIE20004'; await sync(key,[st(K4,'open',D(0)+' 08:20','clear',D(0)+' 10:00')]); await up([R('LCAIE20004','Hany Adel','Sharing VOD'),R('LCAIE20007')],D(1)); s=await sync(key);
t('today goes on beside tomorrow',s.J.filter(x=>x[1]===D(0)).length===5&&s.J.filter(x=>x[1]===D(1)).map(x=>x[3]).join()==='LCAIE20004,LCAIE20007'); t('... which does not take today\'s open TCR for its own',s.J.find(x=>x[1]===D(1)&&x[2]===K4)[13]===''&&(await clear(K4)).access==='clear');
await up([R('LCAIE20007'),R('LCAIE20008')],D(1)); t('a corrected plan: what has no e-mail yet follows it',(await sync(key)).J.filter(x=>x[1]===D(1)).map(x=>x[3]).join()==='LCAIE20007,LCAIE20008');
await sync(key,[`S\t${D(1)}\tcband:LCAIE20008\tlater\t${D(1)} 08:00`]); await up([R('LCAIE20007')],D(1)); q=(await sync(key)).J.find(x=>x[3]==='LCAIE20008'); t('... what has one stays, and says it is not planned any more',q&&q[18]==='1');
// a site of today that the next plan gives to somebody else stays out of that day until the day starts; an e-mail made for a day is for that day only
await call('/api/admin/mails',{items:[{key:'cband:LCAIE20009',site:'LCAIE20009',sbc:'RED',cr:'900001',name:'Made Before',phone:'1000000009',day:D(1)},{key:'cband:LCAIE20001',site:'LCAIE20001',sbc:'RED',cr:'900001',name:'Of Today',phone:'1000000008',day:D(0)}]});
await up([R('LCAIE20007'),R('LCAIE20002','Someone Else'),R('LCAIE20001'),R('LCAIE20009')],D(1)); q=(await sync(key)).J.filter(x=>x[1]===D(1)); t('... nor what goes to somebody else',q.map(x=>x[3]).join()==='LCAIE20001,LCAIE20007,LCAIE20008,LCAIE20009',q.map(x=>x[3]).join()); t('the person of an e-mail made for that day stays, one of today is not taken',q.find(x=>x[3]==='LCAIE20009')[8]==='Made Before'&&q.find(x=>x[3]==='LCAIE20001')[8]!=='Of Today');
await up([R('LCAIE20007')],D(1));
let a=await (await post({add:{sites:'lcaiw30001, LCAIW30002 and LCAIE20007',kind:'cband',day:D(1)}})).json(); t('sites written in by hand',a.n===2&&a.of===3&&(await sync(key)).J.filter(x=>x[1]===D(1)&&x[8]&&x[7]==='900001').map(x=>x[3]).join()==='LCAIE20007,LCAIE20008,LCAIW30001,LCAIW30002'&&(await post({add:{sites:'nothing'}})).status===400);
const own=(await login('hany adel')).token, p2=await call('/api/admin/loop',null,own); t('an owner\'s own page: a site is in one person\'s loop only, no names with 1234',p2.owner==='Hany Adel'&&p2.jobs.length===0&&p2.shut===true&&(await raw('/api/admin/loop',{link:1},own)).status===403&&(await raw('/api/admin/loop',null,(await login('Afro')).token)).status===403);
// the Excel files say their number: the newest one works, the others get nothing and change nothing
const nr=async(file,lines=[])=>{const r=await fetch(B+'/api/loop/sync',{method:'POST',headers:{authorization:'Bearer '+key},body:['LTE1\treview\t'+(file===null?'':'\t'+file),...lines,''].join('\n')}); return {s:r.status,x:await r.text()};};
t('a file without a number works while there is no newer one',(await nr(null)).x.startsWith('LTE1\ton\n')&&!(await page()).oldFile); t('file 9 works, and the page names it',(await nr(9)).x.startsWith('LTE1\ton\n')&&(await page()).seen.file===9);
const kept=JSON.stringify((await page()).jobs), oldies=[await nr(null,[st('cband:LCAIE20004','problem',D(0)+' 08:00')]),await nr(8),await nr('x')];
t('an older one after it: an empty list, and nothing of it is taken',oldies.every(r=>r.s===200&&r.x==='LTE1\told\nEND\n')&&JSON.stringify((await page()).jobs)===kept&&(await page()).seen.file===9&&!!(await page()).oldFile); t('... and file 9 goes on',(await nr(9)).x.split('\n').some(l=>l.startsWith('J\t'))&&(await nr(10)).x.startsWith('LTE1\ton\n')&&(await nr(9)).x==='LTE1\told\nEND\n');
// the question that is held: the answer comes when something changes, or when the time is over
const hold=async(s,k=key)=>{const t0=Date.now(),r=await fetch(B+'/api/loop/wait',{method:'POST',headers:{authorization:'Bearer '+k},body:s}); return {s:r.status,x:await r.text(),t:(Date.now()-t0)/1000};}, soon=(f)=>new Promise((g)=>setTimeout(async()=>{await f(); g();},1500));
const [quiet,own2,bad1,bad2]=await Promise.all([hold('LTE1\t2\n'),(async()=>{const h=hold('LTE1\t2\n'); await nr(10); return h;})(),hold('x'),hold('LTE1\t2\n','0'.repeat(48))]);
t('a held question: nothing new, it says so when the time is over',quiet.x==='LTE1\ttime\nEND\n'&&quiet.t>1.8&&quiet.t<8&&own2.x===quiet.x&&bad1.s===400&&bad2.s===401);
const h1=hold('LTE1\t60\n'); await soon(()=>up([R('LCAIE20007')],D(1))); const r1=await h1; t('... and at once when a plan comes',r1.x==='LTE1\tnew\nEND\n'&&r1.t<20);
const h2=hold('LTE1\t60\n'); await soon(()=>post({skip:{key:'cband:LCAIE20007',day:D(1),on:1}})); const r2=await h2; console.log('      skip:',r2.x.split('\n')[0].split('\t')[1]);
const key2=(await (await post({link:1})).json()).key; t('a new key ends the one before',(await sync(key)).s===401&&(await sync(key2)).s===200&&(await sync(key2)).J.length>0); t('... for whichever file gets it',(await page()).seen.file===0&&!(await page()).oldFile); await post({unlink:1}); t('... and it can be ended',(await sync(key2)).s===401&&(await page()).linked===false);
// the next days: every site of a plan is asked for again, whatever became of the day before
const move=async(n,h)=>(await fetch(`${B}/__clock?at=${new Date(Date.parse(D(n))+(h-2)*36e5).toISOString()}`)).status===200; // h: the hour in Cairo, in winter
if(!(await move(0,20))) console.log('skip  the next days need a server whose clock can be moved: see the README');
else {
  const key3=(await (await post({link:1})).json()).key, S=(n,k,...x)=>['S',D(n),'cband:'+k,...x].join('\t'), of=(r,n)=>r.J.filter(x=>x[1]===D(n)).map(x=>x[3]).join(), one=(r,n,site)=>r.J.find(x=>x[1]===D(n)&&x[3]===site), seen=async()=>(await call('/api/admin/requests')).loop.map(x=>x.day+x.site_id).join(), said=async(k)=>{const c=await clear('cband:'+k);return `${c?.cr} ${c?.cr_day===D(0)?0:c?.cr_day===D(1)?1:2}`};
  const H2=[...H,'CR Status'], up2=(rows,day)=>call('/api/admin/plan',{filename:'p.xlsx',fileB64:'AAAA',tabs:parse(makePlan({'C-Band':[H2,...rows.map(r=>[...r,...Array(H.length-r.length).fill(''),'Approved'])]})).tabs,day});
  await post({skip:{day:D(0),key:K2,on:false}}); await up([R('LCAIE20001'),R('LCAIE20002'),R('LCAIE20004','Hany Adel','Sharing VOD'),R('LCAIE20005')],D(1));
  await sync(key3,[S(0,'LCAIE20004','open',D(0)+' 08:20','clear',D(0)+' 10:00'),S(0,'LCAIE20005','asked',D(0)+' 08:00'),S(0,'LDELE20006','open',D(0)+' 08:20'),S(0,'LCAIE20002','open',D(0)+' 08:20')]); await call('/api/admin/clearance',{items:[{key:K2,cr:'wait',access:'wait'}]});
  s=await sync(key3); t('open today: tomorrow asks for its own all the same',['LCAIE20001','LCAIE20002','LCAIE20004','LCAIE20005'].every(x=>one(s,1,x)?.[13]===''));
  await sync(key3,[S(1,'LCAIE20005','open',D(0)+' 20:10'),S(1,'LCAIE20004','open',D(0)+' 20:10')]); s=await sync(key3); t('opened in the evening for tomorrow: that says nothing about today',one(s,0,'LCAIE20005')[13]===''&&one(s,0,'LCAIE20005')[14]===''&&await said('LCAIE20005')==='approved 1');
  await sync(key3,[S(0,'LCAIE20004','open',D(0)+' 08:20','clear',D(0)+' 10:00','closed',D(0)+' 20:20')]); t('... and today\'s close, answered after it, nothing about tomorrow',await said('LCAIE20004')==='approved 1'&&(await page()).jobs.find(x=>x.day===D(0)&&x.site_id==='LCAIE20004').close==='closed');
  await sync(key3,[S(1,'LCAIE20001','later',D(1)+' 08:00'),S(1,'LCAIE20004','','')]);
  await move(1,9); s=await sync(key3); t('the next morning: one row for each site of the plan, and under them what is open and not in it',of(s,1)===of(s,1).split(',').filter((x,i,a)=>a.indexOf(x)===i).join()&&['LCAIE20001','LCAIE20002','LCAIE20004','LCAIE20005'].every(x=>of(s,1).includes(x))&&of(s,0)==='LDELE20006',of(s,0)+' | '+of(s,1));
  t('the page and its alerts show the same',(await page()).jobs.filter(x=>x.day===D(0)).map(x=>x.site_id).join()==='LDELE20006'&&(await seen()).startsWith(D(0)+'LDELE20006,'+D(1))); t('what was opened and clear yesterday does not count today',(await gate('LCAIE20002')).cr==='wait'&&(await gate('LCAIE20004')).access==='wait');
  await post({skip:{day:D(1),key:'cband:LCAIE20002',on:true}}); s=await sync(key3); t('left out today: the open one of yesterday is there again',of(s,0)==='LCAIE20002,LDELE20006',of(s,0)); await post({skip:{day:D(1),key:'cband:LCAIE20002',on:false}});
  const base=await up([R('LCAIE20001'),R('LCAIE20002'),R('LCAIE20004','Hany Adel','Sharing VOD'),R('LCAIE20005')],D(1)); await call('/api/my/feedback',{key:'cband:LCAIE20002',status:'done',text:'Integrated'}); s=await sync(key3); t('done before today\'s request went out: the one of yesterday is to be closed',of(s,0)==='LCAIE20002,LDELE20006'&&one(s,0,'LCAIE20002')[16]==='1'&&one(s,0,'LDELE20006')[16]==='0',of(s,0));
  await sync(key3,[S(1,'LCAIE20002','open',D(1)+' 09:20')]); s=await sync(key3); t('... and today\'s, once it is there',of(s,0)==='LDELE20006'&&one(s,1,'LCAIE20002')[16]==='1'); await sync(key3,[S(1,'LCAIE20002','open',D(1)+' 09:20','','','closed',D(1)+' 10:00')]);
  await up2([R('LCAIE20001'),R('LCAIE20005')],D(2)); await move(2,9); s=await sync(key3); t('closed on a later day: the older one does not come back',!s.J.some(x=>x[3]==='LCAIE20002')&&of(s,1)===''&&of(s,0)==='LDELE20006',s.J.map(x=>x[1].slice(8)+x[3]).join());
  t('a plan that calls the CR approved: it is asked for all the same',of(s,2)==='LCAIE20001,LCAIE20005'&&one(s,2,'LCAIE20001')[13]===''&&(await gate()).cr==='approved'); await call('/api/admin/clearance',{items:[{key:K,cr:'approved'}]}); t('... but not what a person says on that day',one(await sync(key3),2,'LCAIE20001')[13]==='hand');
}
console.log(ok,'checks passed');
