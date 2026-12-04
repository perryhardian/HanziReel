import {test,expect} from '@playwright/test';
import {demoVideo} from '../src/demo';

const link='https://youtu.be/kfXdP7nZIiE?si=example';

test('OAuth return restores the link, imports the selected track, and syncs the YouTube player',async({page})=>{
  await page.addInitScript(()=>{
    Object.assign(window,{YT:{Player:class {
      time=0;playing=false;anchor=performance.now();
      constructor(public element:HTMLElement,public options:{events:{onReady:()=>void}}){
        element.textContent='YouTube IFrame API fixture';queueMicrotask(()=>options.events.onReady());
      }
      getCurrentTime(){return this.time+(this.playing?(performance.now()-this.anchor)/1000:0);}
      seekTo(seconds:number){this.time=seconds;this.anchor=performance.now();}
      playVideo(){this.anchor=performance.now();this.playing=true;}
      pauseVideo(){this.time=this.getCurrentTime();this.playing=false;}
      destroy(){this.element.remove();}
    }}});
  });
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
