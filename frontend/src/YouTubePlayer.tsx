import {useEffect, useRef, useState, type RefObject} from 'react';

export type YouTubeHandle = {
  getCurrentTime():number; seekTo(seconds:number, allowSeekAhead:boolean):void;
  playVideo():void; pauseVideo():void; destroy():void;
};
type YouTubeAPI = {Player:new (element:HTMLElement, options:{videoId:string;playerVars:Record<string,string|number>;events:{onReady():void;onError():void}})=>YouTubeHandle};
declare global {interface Window {YT?:YouTubeAPI;onYouTubeIframeAPIReady?:()=>void}}
let loading:Promise<YouTubeAPI>|undefined;

function loadYouTube() {
  if(window.YT?.Player) return Promise.resolve(window.YT);
  if(!loading) loading=new Promise<YouTubeAPI>((resolve,reject)=>{
    const previous=window.onYouTubeIframeAPIReady;
    const timer=window.setTimeout(()=>reject(new Error('YouTube player did not load. Check your connection and reload.')),20000);
    window.onYouTubeIframeAPIReady=()=>{previous?.();window.clearTimeout(timer);if(window.YT)resolve(window.YT);};
    const script=document.createElement('script');script.src='https://www.youtube.com/iframe_api';script.async=true;
    script.onerror=()=>{window.clearTimeout(timer);reject(new Error('Could not load the YouTube player. Check your connection.'));};
    document.head.appendChild(script);
  }).catch(error=>{loading=undefined;throw error;});
  return loading;
}

export function YouTubePlayer({videoId,playerRef}:{videoId:string;playerRef:RefObject<YouTubeHandle|null>}) {
  const container=useRef<HTMLDivElement>(null);
  const [error,setError]=useState('');
  useEffect(()=>{
    let cancelled=false;
    let instance:YouTubeHandle|undefined;
    const holder=document.createElement('div');
    container.current?.appendChild(holder);
    setError('');
    void loadYouTube().then(YT=>{
      if(cancelled) return;
      instance=new YT.Player(holder,{videoId,playerVars:{playsinline:1,origin:window.location.origin},events:{
        onReady:()=>{if(!cancelled && instance)playerRef.current=instance;},
        onError:()=>{if(!cancelled)setError('This YouTube video cannot be played here. Check video access and embedding permissions.');}
      }});
    }).catch(e=>{if(!cancelled)setError((e as Error).message);});
    return ()=>{cancelled=true;playerRef.current=null;instance?.destroy();holder.remove();};
  },[videoId,playerRef]);
  return <><div className="youtube-player" ref={container} aria-label="YouTube video player"/>{error&&<p className="error" role="alert">{error}</p>}</>;
}
