export function youtubeVideoId(value:string):string|null {
  try {
    const url=new URL(value.trim());
    if(url.protocol!=='https:'||url.username||url.password||(url.port&&url.port!=='443'))return null;
    let id:string|null=null;
    if(url.hostname==='youtu.be')id=url.pathname.slice(1);
    else if(['youtube.com','www.youtube.com','m.youtube.com'].includes(url.hostname)&&url.pathname==='/watch'&&url.searchParams.getAll('v').length===1)id=url.searchParams.get('v');
    return id&&/^[A-Za-z0-9_-]{11}$/.test(id)?id:null;
  }catch{return null;}
}
