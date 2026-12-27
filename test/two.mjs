// npm run test:two - two people side by side, each with plans, a panel and an e-mail loop of their own. Needs a clean LOCAL copy, never the live one.
import { makePlan, parse } from './plan.mjs';
import { cairoDay } from '../public/js/shared.js';
const B='http://127.0.0.1:'+(process.env.PORT||8787); let ok=0; const t=(n,c,x='')=>{console.log(c?'  ok ':'FAIL ',n,x);c?ok++:process.exitCode=1;};
const raw=(p,b,tk)=>fetch(B+p,{method:b?'POST':'GET',headers:{authorization:'Bearer '+tk,'content-type':'application/json'},body:b&&JSON.stringify(b)}), login=async(u,p='1234')=>(await raw('/api/login',{username:u,password:p},'')).json();
const call=async(k,p,b)=>(await raw(p,b,k)).json(), D=(n)=>cairoDay(Date.now()+n*864e5);
const H=['Site Name','Region','Type','RAN action','owner','SBC'], R=(site,o='Hany Adel',sbc='Afro',type='New')=>[site,'Cairo',type,'BB Swap Action',o,sbc];
const up=async(k,rows,day,x={},of='')=>{const r=await raw('/api/admin/plan'+(of&&'?of='+of),{filename:'p.xlsx',fileB64:'AAAA',tabs:parse(makePlan({'C-Band':[H,...rows]})).tabs,day,...x},k); return {s:r.status,...await r.json()};};
const ids=(L)=>L.map(s=>s.site_id||s.siteId).sort().join(), view=async(k,q='')=>call(k,'/api/admin/overview'+q), key=(n)=>'cband:LCAIE2000'+n;
let A=(await login('admin')).token; await raw('/api/password',{oldPassword:'1234',newPassword:'boss77'},A); A=(await login('admin','boss77')).token;
await raw('/api/admin/mail',{set:{to:'NOC <noc@example.com>',cc:'a@example.com',codes:{cairo:'900001',delta:'900002'}},names:[['Sami Ali','0100 000 0001','Afro'],['Mona Adel','1000000002','RED'],['Ali Omar','1000000003','RED']]},A);
await up(A,[R('LCAIE20001'),R('LCAIE20002','Hany Adel','RED'),R('LCAIE20003','Nour Samy')],D(0)); await raw('/api/admin/loop',{owner:'Hany Adel'},A);
const before=JSON.stringify([(await view(A)).sites,(await call(A,'/api/admin/loop')).jobs]);
// the second person
t('the admin makes the login',(await call(A,'/api/admin/user',{username:'Lobna Fathy',action:'add',role:'owner'})).ok); let N=(await login('lobna fathy')).token;
t('an empty panel, and nobody else\'s sites',(await view(N)).sites.length===0&&(await call(N,'/api/me')).upload===true);
t('no plan with the password everybody knows',(await up(N,[R('LCAIE20004')],D(0))).s===403); await raw('/api/password',{oldPassword:'1234',newPassword:'lobna55'},N); N=(await login('lobna fathy','lobna55')).token;
let r=await up(N,[R('LCAIE20004','Whoever'),R('LCAIE20005','','Afro','Sharing- ETS'),R('LCAIE20006','Hany Adel','NewCo')],D(0),{line:'lobna fathy'});
t('the second plan of the day goes in beside the first',r.ok&&r.live&&r.sites===3&&r.newSuppliers.join()==='NewCo'&&r.newOwners.length===0&&r.shared.length===0,JSON.stringify(r).slice(0,200));
let v=await view(N); t('every site is that person\'s, whatever the sheet says',ids(v.sites)==='LCAIE20004,LCAIE20005,LCAIE20006'&&v.sites.every(s=>s.owner==='Lobna Fathy')&&v.plan.filename==='p.xlsx'&&v.users.map(u=>u.username).sort().join()==='afro,newco');
t('nothing changed for the first one',JSON.stringify([(await view(A)).sites,(await call(A,'/api/admin/loop')).jobs])===before);
let h=await call(N,'/api/admin/history'); t('a history of one\'s own',h.days.length===1&&JSON.parse(h.sites[D(0)]).length===3&&JSON.parse(h.sites[D(0)]).every(x=>x[6]==='Lobna Fathy')&&JSON.parse((await call(A,'/api/admin/history')).sites[D(0)]).length===3);
// tomorrow, a correction, and the first one's own days
await up(N,[R('LCAIE20007')],D(1)); v=await view(N); t('one\'s own tomorrow',v.next?.day===D(1)&&ids((await view(N,'?day='+D(1))).sites)==='LCAIE20007'&&(await view(A)).next===null);
await up(A,[R('LCAIE20008')],D(1)); t('... beside the other one\'s',ids((await view(A,'?day='+D(1))).sites)==='LCAIE20008'&&ids((await view(N,'?day='+D(1))).sites)==='LCAIE20007'&&ids((await view(A)).sites)==='LCAIE20001,LCAIE20002,LCAIE20003');
// two loops, two keys, two files
const ka=(await call(A,'/api/admin/loop',{link:1})).key, kn=(await call(N,'/api/admin/loop',{link:1})).key;
const sync=async(k,lines=[],file=15)=>{const x=await (await fetch(B+'/api/loop/sync',{method:'POST',headers:{authorization:'Bearer '+k},body:[`LTE1\tauto\t\t${file}`,...lines].join('\n')})).text(); return {x,J:x.split('\n').filter(l=>l[0]==='J').map(l=>l.split('\t'))};}, today=(s)=>s.J.filter(j=>j[1]===D(0)).map(j=>j[3]).join(), next=(s)=>s.J.filter(j=>j[1]===D(1)).map(j=>j[3]).join();
let sa=await sync(ka), sn=await sync(kn); t('each Excel gets its own sites, today and tomorrow',today(sa)==='LCAIE20001,LCAIE20002'&&next(sa)==='LCAIE20008'&&today(sn)==='LCAIE20004,LCAIE20005,LCAIE20006'&&next(sn)==='LCAIE20007',today(sn)+' / '+next(sn));
t('each switched on, with CR numbers and technicians',sa.x.startsWith('LTE1\ton\n')&&sn.x.startsWith('LTE1\ton\n')&&sn.J.every(j=>j[7]==='900001'&&j[8]&&j[9])&&sn.J[1][5]==='ETS');
await sync(kn,[],16); t('a newer file of one does not stop the file of the other',(await sync(ka)).x.startsWith('LTE1\ton\n')&&(await sync(kn)).x==='LTE1\told\nEND\n');
const st=(k,...x)=>['S',D(0),k,...x].join('\t'); await sync(kn,[st(key(4),'open',D(0)+' 08:20','clear',D(0)+' 09:00'),st(key(1),'open',D(0)+' 08:20')],16);
const row=async(k,s)=>(await call(k,'/api/admin/loop')).jobs.find(j=>j.site_id===s); t('what one Excel says is about that person\'s sites only',(await row(N,'LCAIE20004')).tcr==='open'&&(await row(A,'LCAIE20001')).tcr===''&&!(await row(A,'LCAIE20004')));
t('CR and access show on that panel, on no other',(await call(N,'/api/admin/requests')).clearance.map(c=>c.site_key).join()===key(4)&&(await call(N,'/api/admin/requests')).loop.length>0&&(await call(N,'/api/admin/loop')).seen.file===16&&(await call(A,'/api/admin/loop')).seen.file===15);
// the company that works for both
const F=(await login('afro')).token, G=(await login('newco')).token, sites=async(k,q='')=>call(k,'/api/my/sites'+q);
let my=await sites(F); t('a company of both sees its sites of both',ids(my.sites)==='LCAIE20001,LCAIE20003,LCAIE20004,LCAIE20005'&&my.plan.day===D(0)&&my.next?.n===2&&ids((await sites(F,'?ahead=1')).sites)==='LCAIE20007,LCAIE20008'&&my.sites.find(s=>s.siteId==='LCAIE20004').gate.ready===true); t('... and one of one its own',ids((await sites(G)).sites)==='LCAIE20006');
const say=(k,n,status,text)=>raw('/api/my/feedback',{key:key(n),status,text},k); t('its reports are taken',(await say(F,4,'done','up')).status===200&&(await say(F,1,'working','on it')).status===200&&(await say(F,6,'working','x')).status>=400&&(await say(G,6,'access','no key')).status===200);
const last=(v,n)=>v.sites.find(s=>s.site_key===key(n))?.last; t('each report goes to the panel of its site',last(await view(N),4).text==='up'&&(await view(N)).log.length===2&&last(await view(A),1).text==='on it'&&(await view(A)).log.length===1);
await raw('/api/my/request',{key:key(5),text:'need SFP'},F); await raw('/api/my/request',{key:key(1),text:'need cable'},F); await raw('/api/my/request',{key:key(7),text:'for tomorrow'},F);
const asks=async(k,q='')=>(await call(k,'/api/admin/requests'+q)).requests, txt=(L)=>L.map(x=>x.text).sort().join(); t('... and each request',txt(await asks(N))==='for tomorrow,need SFP'&&txt(await asks(A))==='need cable');
const rq=(await asks(N)).find(x=>x.text==='need SFP').id, ra=(await asks(A))[0].id; t('one answers one\'s own only',(await raw('/api/admin/request',{id:rq,state:'solved',reply:'sent'},N)).status===200&&(await raw('/api/admin/request',{id:ra,state:'solved'},N)).status===403);
t('one touches one\'s own sites only',(await raw('/api/my/feedback',{key:key(4),status:'done',text:'Integrated'},N)).status===200&&(await raw('/api/my/feedback',{key:key(1),status:'done',text:'x'},N)).status>=400&&(await raw('/api/admin/clearance',{items:[{key:key(5),access:'clear'}]},N)).status===200&&(await raw('/api/admin/clearance',{items:[{key:key(1),access:'clear'}]},N)).status===403&&(await raw('/api/my/history?key='+key(1),null,N)).status===403&&(await call(N,'/api/my/history?key='+key(4))).history.length===2);
t('done there: that Excel closes the TCR',(await sync(kn,[],16)).J.find(j=>j[3]==='LCAIE20004'&&j[1]===D(0))[16]==='1');
// files
const pa=(await view(A)).plan.id, pn=(await view(N)).plan.id; t('the sheet itself: one\'s own only',(await raw('/api/admin/export',null,N)).status===200&&(await raw('/api/admin/export?plan='+pn,null,N)).status===200&&(await raw('/api/admin/export?plan='+pa,null,N)).status===403&&(await call(N,'/api/admin/export')).rows.length===3&&(await call(A,'/api/admin/export')).rows.length===3);
t('what is the admin\'s stays the admin\'s',(await raw('/api/admin/user',{username:'x',action:'add'},N)).status===403&&(await raw('/api/admin/owner',{keys:[key(1)],owner:'Lobna Fathy'},N)).status===403&&(await raw('/api/admin/settings',{hidden:[]},N)).status===403&&(await raw('/api/admin/plan',{},F)).status===403&&(await raw('/api/admin/export',null,F)).status===403);
// the admin looks in
const me=await call(A,'/api/me'), q='?of='+encodeURIComponent('lobna fathy'); t('the admin sees who has a panel, and what is on it',me.lines.map(x=>x.display).join()==='Lobna Fathy'&&ids((await view(A,q)).sites)===ids((await view(N)).sites)&&txt(await asks(A,q))===txt(await asks(N))&&(await call(A,'/api/admin/loop'+q)).jobs.length===(await call(N,'/api/admin/loop')).jobs.length&&(await view(A,q)).users.length>4);
t('... and cannot press in that loop by mistake',(await raw('/api/admin/loop'+q,{link:1},A)).status===403&&(await sync(kn,[],16)).x.startsWith('LTE1\ton')&&(await raw('/api/admin/overview?of=nobody',null,A)).status===404); t('nobody else can look in',ids((await view(N,'?of=hany%20adel')).sites)==='LCAIE20004,LCAIE20005,LCAIE20006');
t('a page that was open before does not upload in the wrong place',(await up(A,[R('LCAIE20009')],D(0),{line:''},'lobna fathy')).s===409&&(await up(N,[R('LCAIE20009')],D(0),{line:''})).s===409);
// the same site in both plans of one day
r=await up(N,[R('LCAIE20004'),R('LCAIE20005'),R('LCAIE20001')],D(0)); t('a site that somebody else has the same day is told',r.shared.length===1&&r.shared[0].site==='LCAIE20001'&&r.shared[0].who==='the office'); t('... stays in the loop of who had it first, so one TCR goes out and not two',ids((await call(A,'/api/admin/loop')).jobs.filter(j=>j.day===D(0)))==='LCAIE20001,LCAIE20002'&&today(await sync(kn,[],16))==='LCAIE20004,LCAIE20005'&&(await call(N,'/api/admin/loop')).taken.map(x=>x.site_id+x.who).join()==='LCAIE20001the office'&&(await call(A,'/api/admin/loop')).taken.length===0&&ids((await view(N)).sites)==='LCAIE20001,LCAIE20004,LCAIE20005');
my=await sites(F); t('... once for the company',my.sites.filter(s=>s.siteId==='LCAIE20001').length===1); await say(F,1,'integration','ready'); t('... whose report reaches both',last(await view(N),1).text==='ready'&&last(await view(A),1).text==='ready'&&(await call(F,'/api/my/history?key='+key(1))).history.filter(x=>x.text==='ready').length===1);
t('a correction keeps the reports',last(await view(N),4).text==='Integrated'&&(await view(N)).plan.baseId===pn);
// the owner whose sites the admin runs is the same person: one line, not two
let Y=(await login('hany adel')).token; await raw('/api/password',{oldPassword:'1234',newPassword:'hany66'},Y); Y=(await login('hany adel','hany66')).token; t('the admin\'s own second name works on the admin\'s plans',(await call(Y,'/api/me')).to===''&&(await up(Y,[R('LCAIE20001'),R('LCAIE20002','Hany Adel','RED'),R('LCAIE20010')],D(0))).live&&ids((await view(A)).sites)==='LCAIE20001,LCAIE20002,LCAIE20010'&&(await raw('/api/admin/export',null,Y)).status===403);
// an owner without plans goes on in the office's
const S=(await login('nour samy')).token; await up(A,[R('LCAIE20001'),R('LCAIE20003','Nour Samy')],D(0)); t('an owner without plans of their own sees their sites in the office\'s',ids((await view(S)).sites)==='LCAIE20003');
t('at the end the first one has the first one\'s',ids((await view(A)).sites)==='LCAIE20001,LCAIE20003'&&ids((await view(N)).sites)==='LCAIE20001,LCAIE20004,LCAIE20005');
t('... and goes to the other one when the first leaves it out of the plan',(await up(A,[R('LCAIE20003','Nour Samy')],D(0))).ok&&(await call(A,'/api/admin/loop')).jobs.every(j=>j.site_id!=='LCAIE20001'||j.day!==D(0))&&today(await sync(kn,[],16))==='LCAIE20001,LCAIE20004,LCAIE20005');
console.log(process.exitCode?'WRONG':`${ok} checks passed`);
