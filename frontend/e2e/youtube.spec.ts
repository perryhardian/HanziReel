import {test,expect,type Page} from '@playwright/test';
import {demoVideo} from '../src/demo';

const link='https://youtu.be/kfXdP7nZIiE?si=example';

async function mockYouTubePlayer(page:Page) {
  await page.addInitScript(()=>{
    Object.assign(window,{__ytSeeks:[]});
    Object.assign(window,{YT:{Player:class {
      time=0;playing=false;anchor=performance.now();
      constructor(public element:HTMLElement,public options:{events:{onReady:()=>void}}){
        element.textContent='YouTube IFrame API fixture';queueMicrotask(()=>options.events.onReady());
      }
      getCurrentTime(){return this.time+(this.playing?(performance.now()-this.anchor)/1000:0);}
      seekTo(seconds:number){this.time=seconds;this.anchor=performance.now();(window as unknown as {__ytSeeks:number[]}).__ytSeeks.push(seconds);}
      playVideo(){this.anchor=performance.now();this.playing=true;}
      pauseVideo(){this.time=this.getCurrentTime();this.playing=false;}
      destroy(){this.element.remove();}
    }}});
  });
}

test('OAuth return restores the link, imports the selected track, and syncs the YouTube player',async({page})=>{
  await mockYouTubePlayer(page);
  const video={...demoVideo,id:'yt-job',name:'YouTube video kfXdP7nZIiE',demo:0,source_type:'youtube',youtube_video_id:'kfXdP7nZIiE',media_ready:true,status:'importing',segments:[] as typeof demoVideo.segments};
  let imported=0;
  await page.route('**/api/**',async route=>{
    const request=route.request();const url=new URL(request.url());
    if(url.pathname==='/api/youtube/status')return route.fulfill({json:{connected:true,configured:true,pending_url:link,error:''}});
    if(url.pathname==='/api/youtube/captions')return route.fulfill({json:{video_id:'kfXdP7nZIiE',tracks:[{id:'cn',name:'Simplified',language:'zh-Hans',auto_generated:false,draft:false},{id:'tw',name:'Traditional',language:'zh-TW',auto_generated:true,draft:false}]}});
    if(url.pathname==='/api/youtube/import'){
      imported++;expect(request.postDataJSON()).toEqual({url:link,caption_id:'tw'});
      return route.fulfill({status:202,json:{id:video.id,status:'queued'}});
    }
    if(url.pathname==='/api/videos')return route.fulfill({json:imported?[video]:[]});
    if(url.pathname==='/api/config')return route.fulfill({json:{max_upload_mb:500,max_duration_seconds:3600}});
    return route.fulfill({json:video});
  });
  await page.goto('/?youtube=connected');
  await expect(page.getByLabel('YouTube video link')).toHaveValue(link);
  await page.getByRole('button',{name:'Load Mandarin subtitles'}).click();
  await page.getByLabel('Mandarin subtitle track').selectOption('tw');
  await page.getByRole('button',{name:'Import & Translate',exact:true}).click();
  await expect(page.getByRole('heading',{name:video.name})).toBeVisible();
  await expect(page.getByRole('status')).toHaveText('Importing Mandarin subtitles');
  await expect(page.locator('video')).toHaveCount(0);
  video.status='ready';video.segments=[{...demoVideo.segments[0],start_ms:0,end_ms:500},{...demoVideo.segments[1],start_ms:500,end_ms:1000}];
  await expect(page.getByRole('button',{name:/Play from 00:00/})).toHaveCount(2,{timeout:6000});
  const rows=page.locator('.segment');
  await rows.nth(1).getByRole('button',{name:/Play from/}).click();
  await expect(rows.nth(1)).toHaveAttribute('aria-current','true');
  await rows.nth(0).getByRole('button',{name:/Replay segment/}).click();
  await expect.poll(()=>rows.nth(1).getAttribute('aria-current')).toBe('true');
  await page.waitForTimeout(150);
  await expect(rows.nth(1)).toHaveAttribute('aria-current','true');
  await expect(page.getByText('English translation',{exact:true})).toBeVisible();
  expect(imported).toBe(1);
  await expect(page.getByRole('alert')).toHaveCount(0);
});

test('permission denial explains ownership and keeps the MP4 alternative',async({page})=>{
  await page.route('**/api/youtube/status',route=>route.fulfill({json:{connected:true,configured:true,pending_url:'',error:''}}));
  await page.route('**/api/youtube/captions?**',route=>route.fulfill({status:403,json:{detail:'This Google account does not have permission to edit this video’s captions. Use Upload MP4 if you have the source file.'}}));
  await page.goto('/');
  await page.getByRole('button',{name:'YouTube',exact:true}).click();
  await page.getByLabel('YouTube video link').fill(link);
  await page.getByRole('button',{name:'Load Mandarin subtitles'}).click();
  await expect(page.getByRole('alert')).toContainText('permission to edit');
  await expect(page.locator('input[type=file]')).toBeEnabled();
});

test('invalid link stays on the form before starting OAuth',async({page})=>{
  await page.route('**/api/youtube/status',route=>route.fulfill({json:{connected:false,configured:true,pending_url:'',error:''}}));
  await page.goto('/');
  await page.getByRole('button',{name:'YouTube',exact:true}).click();
  await page.getByLabel('YouTube video link').fill('https://example.com/not-youtube');
  await page.getByRole('button',{name:'Connect YouTube',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('valid HTTPS');
  await expect(page.getByLabel('YouTube video link')).toHaveValue('https://example.com/not-youtube');
});

for(const source of ['file','url']) {
  test(`transcribes a YouTube ${source} source without OAuth or caption selection`,async({page})=>{
    await mockYouTubePlayer(page);
    let submitted=0;let captionOrOAuthCalls=0;
    let release:()=>void=()=>{};const hold=new Promise<void>(resolve=>{release=resolve;});
    const video={...demoVideo,id:'source-job',name:'Matching source.mp4',demo:0,source_type:'youtube',youtube_video_id:'kfXdP7nZIiE',processing_mode:'media',status:'transcribing',segments:[] as typeof demoVideo.segments};
    await page.route('**/api/**',async route=>{
      const request=route.request();const url=new URL(request.url());
      if(url.pathname==='/api/youtube/status')return route.fulfill({json:{connected:false,configured:false,pending_url:'',error:''}});
      if(url.pathname.startsWith('/api/youtube/')){captionOrOAuthCalls++;return route.fulfill({status:500,json:{detail:'This flow must not use captions or OAuth'}});}
      if(request.method()==='POST'&&(url.pathname==='/api/videos'||url.pathname==='/api/videos/import')){
        submitted++;
        if(source==='url')expect(request.postDataJSON()).toEqual({url:'https://example.com/source.mp4?token=1',youtube_url:link});
        else{
          const data=request.postDataBuffer()!.toString('utf8');
          expect(data.includes('name="youtube_url"')).toBe(true);expect(data.includes(link)).toBe(true);
          expect(request.headers()['content-type']).toContain('multipart/form-data');
        }
        await hold;return route.fulfill({status:source==='file'?201:202,json:{id:video.id,status:'queued'}});
      }
      if(url.pathname==='/api/videos')return route.fulfill({json:submitted?[video]:[]});
      if(url.pathname==='/api/config')return route.fulfill({json:{max_upload_mb:500,max_duration_seconds:3600}});
      return route.fulfill({json:video});
    });
    await page.goto('/');
    await page.getByRole('button',{name:'YouTube',exact:true}).click();
    await page.getByRole('button',{name:'Transcribe from source',exact:true}).click();
    const form=page.getByRole('form',{name:'YouTube source transcription'});
    await expect(form.getByText(/No Google connection/)).toBeVisible();
    await page.getByLabel('YouTube video link').fill(link);
    if(source==='file')await page.getByLabel('Source MP4 file').setInputFiles('public/demo.mp4');
    else{
      await page.getByRole('radio',{name:'Direct MP4 URL',exact:true}).check();
      await page.getByLabel('Source MP4 URL',{exact:true}).fill('https://example.com/source.mp4?token=1');
    }
    await form.getByRole('button',{name:'Transcribe & Translate',exact:true}).click();
    await expect(form.getByRole('button',{name:/Uploading source|Validating source|Creating job/})).toBeDisabled();
    await form.evaluate((element:HTMLFormElement)=>element.requestSubmit());
    await expect.poll(()=>submitted).toBe(1);
    release();
    await expect(page.getByRole('heading',{name:video.name})).toBeVisible();
    await expect(page.getByRole('status')).toHaveText('Transcribing Mandarin');
    await expect(page.locator('video')).toHaveCount(0);
    await expect(page.locator('.watch .notice')).toContainText('same version');
    video.status='ready';video.segments=[{...demoVideo.segments[0],start_ms:1250,end_ms:2345},{...demoVideo.segments[1],start_ms:4000,end_ms:5000}];
    await expect(page.getByRole('button',{name:/Play from 00:04/})).toBeVisible({timeout:6000});
    await page.getByRole('button',{name:/Play from 00:04/}).click();
    await expect(page.locator('[data-segment="2"]')).toHaveAttribute('aria-current','true');
    expect(await page.evaluate(()=>(window as unknown as {__ytSeeks:number[]}).__ytSeeks.includes(4))).toBe(true);
    await page.getByRole('button',{name:'Replay segment 00:01'}).click();
    await expect.poll(()=>page.evaluate(()=>(window as unknown as {__ytSeeks:number[]}).__ytSeeks.at(-1))).toBe(2.345);
    expect(captionOrOAuthCalls).toBe(0);
    await expect(page.getByRole('alert')).toHaveCount(0);
  });
}

test('a YouTube link alone requests a source file and rejects subtitle files',async({page})=>{
  await page.route('**/api/youtube/status',route=>route.fulfill({json:{connected:false,configured:false,pending_url:'',error:''}}));
  await page.goto('/');
  await page.getByRole('button',{name:'YouTube',exact:true}).click();
  await page.getByRole('button',{name:'Transcribe from source',exact:true}).click();
  await page.getByLabel('YouTube video link').fill(link);
  await page.getByRole('button',{name:'Transcribe & Translate',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('Choose an MP4 source file');
  await page.getByLabel('Source MP4 file').setInputFiles({name:'captions.srt',mimeType:'text/plain',buffer:Buffer.from('not a media file')});
  await page.getByRole('button',{name:'Transcribe & Translate',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('SRT/VTT files are not needed');
});
