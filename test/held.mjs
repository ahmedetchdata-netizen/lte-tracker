// npm run test:held - nobody has two TCRs open: a technician is held until the TCR on their name is closed, whoever of the team asked for it.
// Needs a clean LOCAL copy, never the live one.
import { makePlan, parse } from './plan.mjs';
import { cairoDay } from '../public/js/shared.js';
const B='http://127.0.0.1:'+(process.env.PORT||8787); let ok=0; const t=(n,c,x='')=>{console.log(c?'  ok ':'FAIL ',n,x);c?ok++:process.exitCode=1;};
const raw=(p,b,tk)=>fetch(B+p,{method:b?'POST':'GET',headers:{authorization:'Bearer '+tk,'content-type':'application/json'},body:b&&JSON.stringify(b)}), login=async(u,p='1234')=>(await raw('/api/login',{username:u,password:p},'')).json();
const call=async(k,p,b)=>(await raw(p,b,k)).json(), D=(n)=>cairoDay(Date.now()+n*864e5), site=(n)=>'LCAIE2'+String(n).padStart(4,'0'), key=(n)=>'cband:'+site(n);
const H=['Site Name','Region','Type','RAN action','owner','SBC'], up=async(k,L,day)=>(await raw('/api/admin/plan',{filename:'p.xlsx',fileB64:'AAAA',tabs:parse(makePlan({'C-Band':[H,...L.map(n=>[site(n),'Cairo','New','BB Swap Action','Hany Adel','Afro'])]})).tabs,day},k)).json();
let A=(await login('admin')).token; await raw('/api/password',{oldPassword:'1234',newPassword:'boss77'},A); A=(await login('admin','boss77')).token;
const crew=Array.from({length:12},(_,i)=>[`Tech ${i}`,String(1000000100+i),i%2?'Afro':'RED']), list=(names)=>raw('/api/admin/mail',{set:{to:'NOC <noc@example.com>',codes:{cairo:'900001',delta:'900002'}},names},A); await list(crew);
await raw('/api/admin/user',{username:'Lobna Fathy',action:'add',role:'owner'},A); let N=(await login('lobna fathy')).token; await raw('/api/password',{oldPassword:'1234',newPassword:'lobna55'},N); N=(await login('lobna fathy','lobna55')).token;
await up(A,[1,2,3,4,5],D(0)); await raw('/api/admin/loop',{owner:'Hany Adel'},A); await up(N,[11,12,13,14,15],D(0));
const ka=(await call(A,'/api/admin/loop',{link:1})).key, kn=(await call(N,'/api/admin/loop',{link:1})).key;
const sync=async(k,lines=[])=>{const x=await (await fetch(B+'/api/loop/sync',{method:'POST',headers:{authorization:'Bearer '+k},body:['LTE1\tauto\t\t18',...lines].join('\n')})).text(); return x.split('\n').filter(l=>l[0]==='J').map(l=>l.split('\t')).map(j=>({day:j[1],site:j[3],name:j[8],phone:j[9]}));};
const S=(d,n,...x)=>['S',d,key(n),...x].join('\t'), who=async(k,n,d=D(0))=>(await sync(k)).find(j=>j.site===site(n)&&j.day===d), twice=(L)=>{const m=new Map(); for(const j of L) if(j.phone) m.set(j.phone,(m.get(j.phone)||new Set()).add(j.site)); return [...m.values()].filter(s=>s.size>1).length;};
// two people, at the very same moment, out of one short list
let [a,n]=await Promise.all([sync(ka),sync(kn)]); [a,n]=[await sync(ka),await sync(kn)];
t('two people who ask at the same moment never get the same technician',a.length===5&&n.length===5&&[...a,...n].every(j=>j.phone)&&twice([...a,...n])===0,JSON.stringify([a.length,n.length,twice([...a,...n])]));
await Promise.all([up(A,[6,7,8],D(1)),up(N,[16,17,18],D(1))]); await Promise.all([sync(ka),sync(kn),sync(ka),sync(kn)]); [a,n]=[await sync(ka),await sync(kn)]; const all=[...a,...n];
t('tomorrow too: 16 sites and 12 people, 4 sites wait without a name',all.length===16&&all.filter(j=>j.phone).length===12&&twice(all)===0,all.filter(j=>j.phone).length+' '+twice(all));
let p=await call(A,'/api/admin/loop'), pn=await call(N,'/api/admin/loop'); t('both pages show who is held, and that nobody is free',p.held.list.length===12&&p.held.free===0&&pn.held.list.length===12&&pn.held.free===0&&p.held.list.some(h=>h.who==='Lobna Fathy')&&p.held.list.some(h=>h.who==='Admin'));
// the CR e-mails page
const x1=a.find(j=>j.site===site(1)), item=(num,j,day=D(0))=>({key:key(num),site:site(num),sbc:'RED',cr:'900001',name:j.name,phone:j.phone,day}), note=async(k,...items)=>{const r=await raw('/api/admin/mails',{items},k); return {s:r.status,...await r.json()};};
const m=await call(N,'/api/admin/mail'); t('the e-mails page of the other one knows them',m.held[x1.phone]?.[0].join()===[key(1),site(1),'Admin'].join()&&Object.keys(m.held).length===12);
t('... and has the person that the loop chose for one\'s own sites',Object.keys(m.chosen).length===n.filter(j=>j.phone).length&&n.filter(j=>j.phone).every(j=>m.chosen[`${j.day}|cband:${j.site}`].phone===j.phone));
let r=await note(N,item(30,x1),item(31,{name:'New Man',phone:'1000000900'})); t('an e-mail with a held person is refused, with the site that holds them, and nothing is noted',r.s===409&&r.error.includes(site(1))&&r.error.includes('Admin')&&r.held.join()===x1.phone&&(await call(N,'/api/admin/mail')).made.every(y=>y.phone!=='1000000900'),r.error);
t('the same person for the same site is no second TCR',(await note(A,item(1,x1))).s===200); const free={name:'New Man',phone:'1000000900'};
t('one person for two sites in one download is refused',(await note(A,item(30,free),item(31,free))).s===409); t('without a phone it is only noted',(await note(A,item(30,{name:'',phone:''}))).s===200);
const both=await Promise.all([note(A,item(32,free)),note(N,item(33,free)),note(A,item(34,free)),note(N,item(35,free))]); t('four e-mails for one person at the same moment: one goes through',both.map(y=>y.s).sort().join()==='200,409,409,409',both.map(y=>y.s).join());
// a closed TCR, and nothing else, makes a person free
const T0=D(0)+' 08:20', wait=async()=>[...await sync(ka),...await sync(kn)].filter(j=>!j.phone).length;
await sync(ka,[S(D(0),1,'open',T0),S(D(0),2,'open',T0,'clear',T0,'asked',T0),S(D(0),3,'open',T0,'clear',T0,'problem',T0),S(D(0),4,'later',T0),S(D(0),5,'problem',T0)]);
t('open, close asked, close refused, waiting in the Outbox, refused today: all held',await wait()===4); await sync(ka,[S(D(0),1,'open',T0,'clear',T0,'closed',D(0)+' 18:00')]); t('closed by the NOC: free for a site that waited, also of the other person',await wait()===3);
const got=[...await sync(ka),...await sync(kn)].filter(j=>j.phone===x1.phone&&j.site!==site(1)); t('... which gets this very person',got.length===1&&got[0].day===D(1),JSON.stringify(got.map(j=>j.site)));
await raw('/api/admin/clearance',{items:[{key:key(11),cr:'closed'}]},N); t('closed by hand on the site: free too',await wait()===2);
await up(A,[6,7],D(1)); [a,n]=[await sync(ka),await sync(kn)]; t('a site that left the plan before its e-mail gives its person back',twice([...a,...n].filter(j=>![site(1),site(11)].includes(j.site)))===0&&[...a,...n].filter(j=>!j.phone).length<=1);
await list([...crew,...Array.from({length:3},(_,i)=>[`More ${i}`,String(1000000200+i),'Afro'])]); t('more people in the list: the rest get theirs',await wait()===0);
p=await call(A,'/api/admin/loop'); await sync(kn,[S(D(0),12,'open',T0)]); t('a TCR of today is closed in Excel, not here',(await raw('/api/admin/loop',{freed:D(0)+'|'+key(2)},A)).status===400&&p.held.list.filter(h=>h.kind==='loop').every(h=>!h.can));
// days later
const move=async(k,h)=>(await fetch(`${B}/__clock?at=${new Date(Date.parse(D(k))+(h-2)*36e5).toISOString()}`)).status===200;
if(!(await move(1,9))) console.log('skip  the next days need a server whose clock can be moved: see the README');
else {
  const x2=a.find(j=>j.site===site(2)), x5=a.find(j=>j.site===site(5)), H1=async(k=A)=>(await call(k,'/api/admin/loop')).held, has=(h,ph)=>h.list.some(y=>y.name===ph.name);
  let h=await H1(); t('the next day: open yesterday is still held',has(h,x2)&&has(h,x5)); await move(12,9); h=await H1(); t('twelve days later too, long after the list has let go of it; one that was refused is free',has(h,x2)&&!has(h,x5));
  t('... and no e-mail takes them',(await note(N,item(40,x2,D(12)))).s===409); const id=D(0)+'|'+key(2), nid=h.list.find(y=>y.who==='Lobna Fathy').id;
  t('only who asked for it says that it is closed',(await raw('/api/admin/loop',{freed:id},N)).status===403&&(await H1(N)).list.find(y=>y.id===id).can===false&&(await H1(N)).list.some(y=>y.can)); t('... the admin for everybody',(await raw('/api/admin/loop',{freed:nid},A)).status===200);
  t('said to be closed: free, once',(await raw('/api/admin/loop',{freed:[id,'x']},A)).status===200&&!has(await H1(),x2)&&(await raw('/api/admin/loop',{freed:id},A)).status===404&&(await note(N,item(40,x2,D(12)))).s===200&&has(await H1(),x2));
}
console.log(process.exitCode?'WRONG':`${ok} checks passed`);
