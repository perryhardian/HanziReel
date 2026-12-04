import {useEffect, useRef, useState, type FormEvent} from 'react';
import {youtubeVideoId} from './youtubeLink';
import {YouTubeSource} from './YouTubeSource';

type Track={id:string;language:string;name:string;auto_generated:boolean;draft:boolean};
type Connection={connected:boolean;configured:boolean;pending_url:string;error:string};
async function request<T>(url:string,init?:RequestInit):Promise<T> {
  let response:Response;
  try{response=await fetch(url,init);}catch{throw new Error('Cannot reach the backend. Check that HanziReel is running.');}
  let data;
  try{data=await response.json();}catch{throw new Error('The backend returned an unreadable YouTube response. Please try again.');}
  if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:'YouTube request failed. Please try again.');
  return data;
}
function savedLink() {try{return sessionStorage.getItem('hanzireel-youtube-link')??'';}catch{return '';}}

export function YouTubeImport({onImported,disabled,maxUploadMb=500,onBusyChange}:{onImported:(id:string)=>Promise<void>;disabled:boolean;maxUploadMb?:number;onBusyChange?:(busy:boolean)=>void}) {
  const [url,setUrl]=useState(savedLink);
  const [mode,setMode]=useState<'captions'|'source'>('captions');
  const [sourceBusy,setSourceBusy]=useState(false);
  const [connection,setConnection]=useState<Connection|null>(null);
  const [tracks,setTracks]=useState<Track[]>([]);
  const [caption,setCaption]=useState('');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const locked=useRef(false);
  const edited=useRef(false);
  useEffect(()=>{
    let cancelled=false;
    void request<Connection>('/api/youtube/status').then(result=>{
      if(cancelled)return;setConnection(result);
      if(!edited.current)setUrl(previous=>previous||result.pending_url);
      if(result.error)setError(result.error);
      if(new URLSearchParams(window.location.search).has('youtube')){
        const current=new URL(window.location.href);current.searchParams.delete('youtube');window.history.replaceState(null,'',current);
      }
    }).catch(()=>{if(!cancelled)setError('Could not check the YouTube connection. Start the backend and try again.');});
    return ()=>{cancelled=true;};
  },[]);
  function update(value:string) {
    edited.current=true;setUrl(value);setTracks([]);setCaption('');setError('');
    try{sessionStorage.setItem('hanzireel-youtube-link',value);}catch{/* Link restoration also exists on the server. */}
  }
  function connect() {
    if(!youtubeVideoId(url)){setError('Enter a valid HTTPS youtube.com/watch?v=… or youtu.be/… video link.');return;}
    if(window.location.hostname!=='127.0.0.1'){setError('Open HanziReel using 127.0.0.1 instead of localhost before connecting YouTube.');return;}
    try{sessionStorage.setItem('hanzireel-youtube-link',url);}catch{/* Server retains the pending URL. */}
    window.location.assign(`/api/youtube/oauth/start?${new URLSearchParams({url:url.trim(),return_origin:window.location.origin})}`);
  }
  async function perform(action:()=>Promise<void>) {
    if(locked.current||disabled)return;locked.current=true;setBusy(true);setError('');onBusyChange?.(true);
    try{await action();}catch(e){setError((e as Error).message);}finally{locked.current=false;setBusy(false);onBusyChange?.(false);}
  }
  function load(e:FormEvent) {
    e.preventDefault();void perform(async()=>{
      setTracks([]);setCaption('');
      const result=await request<{video_id:string;tracks:Track[]}>(`/api/youtube/captions?${new URLSearchParams({url:url.trim()})}`);
      setTracks(result.tracks);setCaption(result.tracks[0]?.id??'');
    });
  }
  function importTrack() {void perform(async()=>{
    const result=await request<{id:string}>('/api/youtube/import',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:url.trim(),caption_id:caption})});
    await onImported(result.id);
  });}
  async function disconnect() {void perform(async()=>{
    await request('/api/youtube/disconnect',{method:'POST'});setConnection(c=>c?{...c,connected:false}:c);setTracks([]);setCaption('');
  });}
  return <section className="link-import" aria-label="YouTube input">
    <div className="actions" role="group" aria-label="YouTube workflow">
      <button type="button" aria-pressed={mode==='captions'} disabled={busy||sourceBusy} onClick={()=>setMode('captions')}>Import subtitles</button>
      <button type="button" aria-pressed={mode==='source'} disabled={busy||sourceBusy} onClick={()=>setMode('source')}>Transcribe from source</button>
    </div>
    {mode==='source'?<YouTubeSource url={url} onUrlChange={update} onImported={onImported} disabled={disabled||busy} maxUploadMb={maxUploadMb} onBusyChange={value=>{setSourceBusy(value);onBusyChange?.(value);}}/>:<>
    <form onSubmit={load}>
      <label htmlFor="youtube-link">YouTube video link</label>
      <div className="link-fields"><input id="youtube-link" type="url" required maxLength={2048} placeholder="https://www.youtube.com/watch?v=…" value={url} onChange={e=>update(e.target.value)} disabled={busy}/>
        {connection?.connected ? <button disabled={busy||disabled}>{busy?'Working…':'Load Mandarin subtitles'}</button> : <button type="button" onClick={connect} disabled={busy||disabled||!connection?.configured}>Connect YouTube</button>}
      </div>
    </form>
    <p>Import original Mandarin subtitles from videos whose captions you can edit. Public CC visibility does not grant download permission. Use Upload MP4 if you have the source file.</p>
    {connection&&!connection.configured&&<p role="status">Configure Google OAuth in the backend before connecting YouTube.</p>}
    {connection?.connected&&<div className="actions"><span>YouTube connected</span><button type="button" onClick={()=>void disconnect()} disabled={busy}>Disconnect YouTube</button><button type="button" onClick={connect} disabled={busy||disabled}>Reconnect YouTube</button></div>}
    {tracks.length>0&&<div className="caption-selection"><label>Mandarin subtitle track<select value={caption} onChange={e=>setCaption(e.target.value)} disabled={busy}>{tracks.map(t=><option key={t.id} value={t.id}>{t.name} · {t.language}{t.auto_generated?' · Auto-generated':''}{t.draft?' · Draft':''}</option>)}</select></label><button className="primary" type="button" onClick={importTrack} disabled={busy||disabled||!caption}>{busy?'Importing…':'Import & Translate'}</button></div>}
    {error&&<p className="error" role="alert">{error}</p>}
    </>}
  </section>;
}
