import {it,expect} from 'vitest';
import {youtubeVideoId} from './youtubeLink';
it('accepts watch and short URLs without using tracking parameters as video IDs',()=>{
  expect(youtubeVideoId('https://youtu.be/kfXdP7nZIiE?si=example')).toBe('kfXdP7nZIiE');
  expect(youtubeVideoId('https://www.youtube.com/watch?v=kfXdP7nZIiE&t=3')).toBe('kfXdP7nZIiE');
});
it('rejects malformed IDs, duplicate IDs, lookalike hosts, credentials, and unsupported URLs',()=>{
  for(const url of ['https://youtu.be/short','https://youtube.com.evil.example/watch?v=kfXdP7nZIiE',
    'https://youtube.com/watch?v=kfXdP7nZIiE&v=abcdefghijk','http://youtu.be/kfXdP7nZIiE',
    'https://user@youtube.com/watch?v=kfXdP7nZIiE','https://youtube.com/shorts/kfXdP7nZIiE'])expect(youtubeVideoId(url)).toBeNull();
});
