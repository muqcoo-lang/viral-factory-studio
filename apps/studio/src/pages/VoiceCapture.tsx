import {useEffect,useRef,useState} from 'react';
import {api} from '../lib/api';

export function VoiceCapture({saved}:{saved:(id:string)=>void}) {
  const [file,setFile]=useState<File>(), [url,setUrl]=useState(''), [name,setName]=useState('');
  const [ok,consent]=useState(false), [auto,automate]=useState(false), [busy,wait]=useState(false);
  const [message,say]=useState(''), [recording,record]=useState(false);
  const mic=useRef<MediaRecorder|null>(null), timer=useRef<number | undefined>(undefined);
  const live=useRef(true);
  useEffect(()=>{live.current=true;return ()=>{live.current=false;clearTimeout(timer.current);mic.current?.stream.getTracks().forEach(t=>t.stop())}},[]);
  useEffect(()=>{if(!file){setUrl('');return}const u=URL.createObjectURL(file);setUrl(u);return ()=>URL.revokeObjectURL(u)},[file]);
  function choose(f?:File){
    consent(false);automate(false);say('');
    if(f && f.size>50*1024*1024){setFile(undefined);say('En fazla 50 MB yükleyebilirsiniz.');return}
    setFile(f);
  }
  async function start(){
    wait(true);let stream:MediaStream|undefined;
    try{
      stream=await navigator.mediaDevices.getUserMedia({audio:true});
      if(!live.current)throw Error();
      const m=new MediaRecorder(stream,{mimeType:'audio/webm'});mic.current=m;
      const chunks:Blob[]=[];
      m.ondataavailable=e=>chunks.push(e.data);
      m.onstop=()=>{clearTimeout(timer.current);m.stream.getTracks().forEach(t=>t.stop());record(false);
        if(live.current)choose(new File(chunks,'mikrofon.webm',{type:'audio/webm'}))};
      m.start();record(true);timer.current=window.setTimeout(()=>{if(m.state==='recording')m.stop()},60000);
    }catch{stream?.getTracks().forEach(t=>t.stop());say('Mikrofon açılamadı. İzni kontrol edin veya dosya seçin.')}
    finally{wait(false)}
  }
  async function save(){
    if(!file||!ok||busy||recording||name.trim().length<2)return;
    wait(true);say('Ses kalitesi denetleniyor ve profil hazırlanıyor…');
    try{
      const data=new FormData();data.set('audio_file',file);data.set('display_name',name.trim());
      data.set('engine','voxcpm2');data.set('consent_confirmed','true');data.set('allow_in_automation',String(auto));
      data.set('source_type',file.name==='mikrofon.webm'?'microphone':'upload');
      const result=await api.createVoiceClone(data);
      const q=result.analysis;
      choose();setName('');saved(result.profile.id);
      say('Profil kaydedildi. '+Number(q.duration_sec).toFixed(1)+' sn · Sinyal/gürültü '+Number(q.snr_db).toFixed(1)+' dB · Kırpılan örnek '+q.clipped_samples+'. Aşağıda deneme metnini dinleyin. '+(q.warnings || []).join(' '));
    }catch(e){say(e instanceof Error?e.message:'Profil kaydedilemedi.')}
    finally{wait(false)}
  }
  return <section style={{display:'grid',gap:12,padding:18,border:'1px solid #8886',borderRadius:14}}>
    <strong>Sesimi klonla · VoxCPM2</strong>
    <span>Tek konuşmacı, müziksiz ve sessiz ortam. 20–60 saniye önerilir. Kayıt bir dakika sonra durur.</span>
    <input aria-label="Örnek ses" type="file" accept=".wav,.mp3,.m4a,.ogg,.webm,.flac" disabled={busy||recording} onChange={e=>{choose(e.target.files?.[0]);e.target.value=''}}/>
    <button type="button" className="ap5-btn" disabled={busy} onClick={()=>recording?mic.current?.stop():void start()}>{recording?'Kaydı durdur':'Mikrofonla kaydet'}</button>
    {url&&<><span>{file?.name}</span><audio controls src={url} style={{width:'100%'}}/></>}
    <input className="vf4-input" aria-label="Profil adı" placeholder="Profil adı" maxLength={120} value={name} disabled={busy} onChange={e=>setName(e.target.value)}/>
    <label><input type="checkbox" disabled={!file||busy} checked={ok} onChange={e=>consent(e.target.checked)}/> Ses bana ait veya klonlama ve kullanım için açık iznim var. Yerel işlemeyi ve 90 gün saklamayı onaylıyorum.</label>
    <label><input type="checkbox" disabled={!file||busy} checked={auto} onChange={e=>automate(e.target.checked)}/> Otomatik işlerde kullanıma da izin ver</label>
    <button type="button" className="ap5-btn primary" disabled={!ok||!file||busy||recording||name.trim().length<2} onClick={save}>Kaliteyi kontrol et ve profili kaydet</button>
    <div role="status">{message}</div>
  </section>
}
