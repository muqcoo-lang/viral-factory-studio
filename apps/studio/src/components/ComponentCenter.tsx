import React,{useCallback,useEffect,useState} from 'react';
import {createPortal} from 'react-dom';
import {Download,RefreshCw,CheckCircle2,Box,Cpu,Film,Mic} from 'lucide-react';
import {apiRequest} from '../lib/api';
import './component-center.css';

type Item={id:string;title:string;size:number;need:number;free:number;volume:string;path:string;found:boolean;register:boolean;blocked:string;source:string};
type Scan={items:Item[];root:string;comfy:boolean;plugin:boolean;voice:boolean;vram:number;directors:string[];recommended:string[];warning:string};
type Task={id:string;title:string;status:string;stage:string;index:number;count:number;percent:number};
const base='/api/v1/v7/components';
const size=(n:number)=>n>=2**30?(n/2**30).toFixed(2)+' GiB':(n/2**20).toFixed(1)+' MiB';
const groups:[string,string[]][]=[
 ['Medya araçları',['ffmpeg','blender']],['Senaryo',['qwen4b','qwen8b']],['Video ve görüntü',['wan22_ti2v_5b_q4','wan22_ti2v_5b_q5','umt5_xxl_q4','wan22_vae','realesrgan_x4plus']],['Seslendirme',['vox']]
];
export function ComponentCenter(){
 const [data,setData]=useState<Scan>();
 const [plan,setPlan]=useState<Item[]>([]);
 const [task,setTask]=useState<Task>();
 const [busy,setBusy]=useState(false);
 const [notice,setNotice]=useState('');
 const running=task?.status==='running';
 const scan=useCallback(async()=>{
  setBusy(true); setNotice('');
  try{setData(await apiRequest<Scan>(base))}catch(e){setNotice(String(e))}finally{setBusy(false)}
 },[]);
 useEffect(()=>{void scan()},[scan]);
 useEffect(()=>{
  let active=true,timer:number;
  async function poll(){
   try{
    const job=await apiRequest<Task>(base+'/job');
    if(!active)return;
    setTask(job);
    if(job.status!=='running'){if(running)void scan();return}
   }catch(e){if(!active)return;setNotice(String(e))}
   timer=window.setTimeout(poll,1400);
  }
  void poll();return()=>{active=false;window.clearTimeout(timer)};
 },[running,scan]);
 const ready=(i:Item)=>!i.found&&!i.blocked;
 const rec=data?.items.filter(i=>ready(i)&&data.recommended.includes(i.id))||[];
 const low=plan.some(i=>plan.filter(p=>p.volume===i.volume).reduce((s,p)=>s+p.need,0)+512*2**20>i.free);
 const lock=running||busy||plan.length>0;
 function choose(i:Item){
  const extras=i.id.startsWith('wan22_ti2v')?data?.items.filter(p=>ready(p)&&['umt5_xxl_q4','wan22_vae'].includes(p.id))||[]:[];
  setNotice('');setPlan([i,...extras]);
 }
 async function install(){
  if(!plan.length||low||running||busy)return;
  setBusy(true);
  try{
   const payload={ids:plan.map(p=>p.id),targets:Object.fromEntries(plan.map(p=>[p.id,p.path])),confirm:true};
   setTask(await apiRequest<Task>(base+'/install',{method:'POST',body:JSON.stringify(payload)}));setPlan([]);
  }catch(e){setNotice(String(e))}finally{setBusy(false)}
 }
 async function register(i:Item){
  if(!window.confirm(i.title+' yerel Lemonade sunucusuna kaydedilsin mi?'))return;
  setBusy(true);setNotice('GGUF doğrulanıyor…');
  try{
   const result=await apiRequest<{id:string}>(base+'/lemonade/'+i.id,{method:'POST',body:JSON.stringify({confirm:true})});
   setNotice(result.id+' eklendi. AI Router üzerinden seçebilirsin.');
  }catch(e){setNotice(String(e))}finally{setBusy(false)}
 }
 return <section className="vf-setup">
  <header><div><h2>Kurulum Merkezi</h2><p>{data?data.items.filter(i=>i.found).length+' / '+data.items.length+' bileşen bulundu':'Yerel araçlar ve model dosyaları'}{data?.vram?' · '+(data.vram/1024).toFixed(1)+' GiB VRAM':''}</p></div>
   <div className="vf-tools"><button className="ap5-btn" disabled={lock} onClick={scan}><RefreshCw size={14}/>{busy?'Kontrol ediliyor…':'Yeniden tara'}</button>
   <button className="ap5-btn primary" disabled={lock||!rec.length} onClick={()=>setPlan(rec)}><Download size={14}/>Önerilen eksikleri kur {rec.length?'('+rec.length+')':''}</button></div>
  </header>
  {notice&&<div role="status">{notice}</div>}
  {task&&task.status!=='idle'&&<div className="ap5-card vf-task" role="status">
   <strong>{task.index}/{task.count} · {task.title} · {task.stage}</strong>
   {running&&<div className="vf-tools"><progress value={task.percent} max="100"/>{task.percent}% <button className="ap5-btn" onClick={()=>void apiRequest(base+'/cancel/'+task.id,{method:'POST'}).catch(e=>setNotice(String(e)))}>Durdur</button></div>}
  </div>}
  {data&&<>
   <div className="vf-tools">{[['ComfyUI',data.comfy],['GGUF eklentisi',data.plugin],['VoxCPM ortamı',data.voice]].map(([tool,found])=><span key={String(tool)}>{tool} <b>{found?'bulundu':'bulunamadı'}</b></span>)}</div>
   <details><summary>Algılanan senaryo modelleri ({data.directors.length})</summary><p>{data.directors.join(' · ')||'Lemonade, Ollama veya taranan dizinlerde model bulunamadı.'}</p></details>
   <p>{data.warning} Model klasörü · {data.root} · Konumu Model &amp; Disk sekmesinden değiştirebilirsin.</p>
   {groups.map(([title,ids])=><div key={title}><h3>{title}</h3>
    <div className="ap5-card vf-files">{data.items.filter(i=>ids.includes(i.id)).map(i=>{
     const Icon=i.id==='ffmpeg'?Film:i.id==='blender'?Box:i.id==='vox'?Mic:Cpu;
     return <div className="vf-file" key={i.id}><Icon size={19}/>
      <div><strong>{i.title}</strong><p>{i.found?i.path:size(i.size)+' · '+i.source}</p>
       {i.blocked&&<p className="vf-warning">{i.blocked}</p>}</div>
      <div className="vf-tools">{i.register&&<button className="ap5-btn" disabled={lock} onClick={()=>register(i)}>Lemonade’a ekle</button>}
       {i.found?<span className="vf-found"><CheckCircle2 size={15}/>{['ffmpeg','blender'].includes(i.id)?'Çalışıyor':'Dosya bulundu'}</span>:
        <button aria-label={i.title+' kur'} className="ap5-btn" disabled={lock||!!i.blocked} onClick={()=>choose(i)}><Download size={14}/>Kur</button>}</div>
     </div>
    })}</div></div>)}
   <p>İndirmeler sırayla yapılır ve SHA-256 ile kontrol edilir. Model dosyaları için uyumlu bir çalışma ortamı gerekir.</p>
  </>}
  {plan.length>0&&createPortal(<div className="vf-overlay" role="dialog" aria-modal="true" aria-label="Kurulumu onayla" onKeyDown={e=>{if(!busy&&e.key==='Escape')setPlan([])}}>
    <div className="vf-approval"><h2>Kurulumu onayla</h2><p>{plan.length} bileşen · {size(plan.reduce((s,i)=>s+i.size,0))} indirme</p>
    {plan.map(i=><div key={i.id}><strong>{i.title} · {size(i.size)}</strong><p>{i.source} · {size(i.free)} boş</p><p>{i.path}</p></div>)}
    {low&&<p>Yetersiz disk alanı</p>}{notice&&<p>{notice}</p>}
    <div className="vf-tools"><button autoFocus className="ap5-btn" disabled={busy} onClick={()=>setPlan([])}>Vazgeç</button>
    <button className="ap5-btn primary" disabled={busy||low} onClick={install}>Onayla ve kur</button></div></div>
  </div>,document.body)}
 </section>
}
