import {useRef, useState, type FormEvent} from 'react';
import {youtubeVideoId} from './youtubeLink';

type Props={url:string;onUrlChange:(url:string)=>void;onImported:(id:string)=>Promise<void>;
  disabled:boolean;maxUploadMb:number;onBusyChange:(busy:boolean)=>void};

async function jobResponse(response:Response):Promise<{id:string}> {
  let value;
  try{value=await response.json();}catch{throw new Error('The backend returned an unreadable response. Please try again.');}
  if(!response.ok)throw new Error(typeof value.detail==='string'?value.detail:'The source could not be submitted. Check the media and try again.');
  return value;
}

export function YouTubeSource({url,onUrlChange,onImported,disabled,maxUploadMb,onBusyChange}:Props) {
  const [source,setSource]=useState<'file'|'url'>('file');
  const [file,setFile]=useState<File|null>(null);
  const [sourceUrl,setSourceUrl]=useState('');
  const [working,setWorking]=useState(false);
  const [progress,setProgress]=useState<number|null>(null);
  const [error,setError]=useState('');
  const locked=useRef(false);
  function uploadSource(media:File) {
    return new Promise<{id:string}>((resolve,reject)=>{
      const xhr=new XMLHttpRequest();xhr.open('POST','/api/videos');
      xhr.upload.onprogress=e=>{if(e.lengthComputable)setProgress(Math.round(e.loaded/e.total*100));};
      xhr.onerror=()=>reject(new Error('The source upload was interrupted. Check the backend connection and try again.'));
      xhr.onabort=()=>reject(new Error('The source upload was cancelled. Please try again.'));
      xhr.onload=()=>{
        try{
          const value=JSON.parse(xhr.responseText);
          if(xhr.status===201)resolve(value);
          else reject(new Error(typeof value.detail==='string'?value.detail:'The source file could not be read. Choose a valid MP4.'));
        }catch{reject(new Error('The source upload failed. Make sure the backend is running.'));}
      };
      const form=new FormData();form.append('file',media);form.append('youtube_url',url.trim());xhr.send(form);
    });
  }
  async function submit(e:FormEvent) {
    e.preventDefault();
    if(locked.current||disabled)return;
    setError('');
    if(!youtubeVideoId(url)){setError('Enter a valid HTTPS youtube.com/watch?v=… or youtu.be/… video link.');return;}
    if(source==='file'&&(!file||!file.name.toLowerCase().endsWith('.mp4')||file.size>maxUploadMb*1024*1024)){
      setError(`Choose an MP4 source file up to ${maxUploadMb} MB. SRT/VTT files are not needed.`);return;
    }
    if(source==='url'){
      try{if(new URL(sourceUrl.trim()).protocol!=='https:')throw new Error();}
      catch{setError('Enter a direct HTTPS URL to the source MP4, not a YouTube watch page.');return;}
    }
    locked.current=true;setWorking(true);setProgress(source==='file'?0:null);onBusyChange(true);
    try{
      const job=source==='file' ? await uploadSource(file!) : await jobResponse(await fetch('/api/videos/import',{
        method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:sourceUrl.trim(),youtube_url:url.trim()})}));
      await onImported(job.id);
    }catch(e){setError(e instanceof TypeError?'Cannot reach the backend. Check the connection and try again.':(e as Error).message);}
    finally{locked.current=false;setWorking(false);setProgress(null);onBusyChange(false);}
  }
  return <form onSubmit={e=>void submit(e)} aria-label="YouTube source transcription">
    <label htmlFor="youtube-source-link">YouTube video link</label>
    <input className="source-input" id="youtube-source-link" type="url" placeholder="https://www.youtube.com/watch?v=…" maxLength={2048} value={url} onChange={e=>onUrlChange(e.target.value)} disabled={working||disabled}/>
    <p>Add the matching MP4 file or a direct HTTPS source URL to transcribe this video. No Google connection, subtitles, or subtitle-track selection is needed.</p>
    <p className="notice" id="source-sync-help">Use the same version of the video as YouTube. A trimmed intro or different duration can shift transcript timestamps.</p>
    <fieldset className="source-options" disabled={working||disabled}><legend>Transcription source</legend>
      <label><input type="radio" name="youtube-source" checked={source==='file'} onChange={()=>setSource('file')}/>Upload MP4</label>
      <label><input type="radio" name="youtube-source" checked={source==='url'} onChange={()=>setSource('url')}/>Direct MP4 URL</label>
    </fieldset>
    {source==='file'?<label>Source MP4 file<input type="file" accept="video/mp4,.mp4" onChange={e=>setFile(e.target.files?.[0]??null)} disabled={working||disabled} aria-describedby="source-sync-help"/></label>:
      <label>Source MP4 URL<input className="source-input" type="url" placeholder="https://example.com/video.mp4" maxLength={8192} value={sourceUrl} onChange={e=>setSourceUrl(e.target.value)} disabled={working||disabled} aria-describedby="source-sync-help"/></label>}
    <p>MP4 only, up to {maxUploadMb} MB. Direct URLs use the same download limits and public-network checks as Paste Video Link.</p>
    <button className="primary" type="submit" disabled={working||disabled}>{working?(progress===null?'Creating job…':progress===100?'Validating source…':`Uploading source ${progress}%`):'Transcribe & Translate'}</button>
    {error&&<p className="error" role="alert">{error}</p>}
  </form>;
}
