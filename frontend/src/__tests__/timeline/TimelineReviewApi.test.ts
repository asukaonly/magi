import { beforeEach, expect, it, vi } from 'vitest';
import { cancelReview, editionAction, readReview, type ReviewGrant, type ReviewOriginal, type ReviewView } from '@/api/modules/timelineReview';
import { recentAlbumWindow } from '@/domain/timeline/calendarWindow';

const post = vi.hoisted(() => vi.fn());
vi.mock('@/api/client', async original => ({...await original<typeof import('@/api/client')>(), api: {post}}));

const period = {
  month: '2024-02', timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  start: new Date(2024,1,1).getTime()/1000, end: new Date(2024,2,1).getTime()/1000,
};
const grant: ReviewGrant = {read:['chat','browser'],share:['chat']};
const controller = new AbortController();
const {signal} = controller;
const token = 'a'.repeat(43);
const receipt = 'b'.repeat(43);
const action = {intent:'select' as const, token};
const row: ReviewOriginal = {
  event_id:'chat-row', timestamp:period.start + 60, source:'chat', kind:'words',
  text:'A pot of tea', detail:'', album:'', origin:'',
};
const view: ReviewView = {
  start:period.start, end:period.end, blocked:null, receipt, offer:null, passages:[[row]],
  coverage:[
    {family:'chat', readable:3, shareable:2, missing_metadata:0,partial:false},
    {family:'browser', readable:1,shareable:0,missing_metadata:0,partial:false},
  ],
};
const offer = {token, local:false, recipient:'Fixture', count:2, estimated_tokens:450};
beforeEach(() => post.mockReset());

it('previews an exact scope and sends a one-time token only for the explicit action',async () => {
  post.mockResolvedValueOnce({...view,offer,receipt:null,passages:[]}).mockResolvedValueOnce(view);
  const data = await readReview(period,grant,{intent:'prepare'},signal);
  expect(data.offer).toEqual(offer);
  expect(post).toHaveBeenCalledWith('/timeline/album/review',
    {month:period.month,timezone:period.timezone,...grant,intent:'prepare'},expect.objectContaining({signal}));
  expect((await readReview(period,grant,action,signal)).passages).toEqual([[row]]);
  expect(post.mock.calls[1][1]).toEqual({month:period.month,timezone:period.timezone,...grant,...action});
  await cancelReview(token);
  expect(post).toHaveBeenLastCalledWith('/timeline/album/review/cancel',{token},expect.anything());
});

it('checks calendar boundaries, rolling dates, source grants and read intent before dispatch',async () => {
  const recent = recentAlbumWindow();
  const rolling = {start:recent.start, end:recent.end, recent_through:recent.through, timezone:period.timezone};
  for (const scope of [period,{...rolling,end:recent.end+1},{...period,start:0}]) {
    await expect(readReview(scope, grant, {intent:'read'}, signal)).rejects.toThrow();
  }
  await expect(readReview({...rolling,end:rolling.end+1}, grant, action, signal)).rejects.toThrow();
  await expect(readReview({...period,start:period.start+1}, grant, action, signal)).rejects.toThrow();
  await expect(readReview(period,{read:['git'],share:['git']},action,signal)).rejects.toThrow();
  await expect(readReview(period,{read:['chat'],share:['browser']},action,signal)).rejects.toThrow();
  await expect(editionAction(rolling,{intent:'status'},signal)).rejects.toThrow();
  await expect(readReview(rolling,grant,{intent:'open',token},signal)).rejects.toThrow();
  expect(post).not.toHaveBeenCalled();
});

it('discards unknown sources, counts, duplicate or unordered originals and unsolicited fields',async () => {
  for (const change of [
    {end:period.end-5}, {passages:[[row,row]]}, {passages:[[row],[row]]},
    {passages:[[{...row,event_id:'later',timestamp:row.timestamp+1},row]]},
    {passages:[[{...row,timestamp:period.end}]]}, {passages:[[{...row,source:'history'}]]},
    {passages:[[{...row,kind:'title',source:'chrome_history'}]]},
    {passages:[[{...row,detail:'unapproved'}]]}, {passages:[[{...row,url:'private'}]]},
    {passages:[[]]}, {offer}, {coverage:[view.coverage[0],view.coverage[0]]},
    {coverage:[view.coverage[0],{...view.coverage[1],shareable:1}]},
    {passages:[],receipt}, {blocked:'empty'}, {caption:'invented'},
  ]) {
    post.mockResolvedValueOnce({...view,...change});
    await expect(readReview(period,grant,action,signal)).rejects.toThrow();
  }
  post.mockResolvedValueOnce({...view,offer:{...offer,count:3},receipt:null,passages:[]});
  await expect(readReview(period,grant,{intent:'prepare'},signal)).rejects.toThrow();
});

it('accepts grouped headings only for browser titles and preserves them on reopen',async () => {
  const heading: ReviewOriginal = {...row,event_id:'page',source:'chrome_history',kind:'title',origin:'grouped'};
  const scope: ReviewGrant = {...grant,share:['chat','browser']};
  const coverage = [view.coverage[0],{...view.coverage[1],shareable:1}];
  const result = {...view,coverage,passages:[[heading,row]]};
  post.mockResolvedValueOnce(result).mockResolvedValueOnce({...result,receipt:null});
  expect((await readReview(period,scope,action,signal)).passages).toEqual(result.passages);
  expect((await readReview(period,scope,{intent:'open',token},signal)).passages).toEqual(result.passages);
  for (const invalid of [{...row,origin:'grouped'}, {...heading,kind:'directions'},
    {...heading,origin:'unrecognized'}, {...heading,detail:'private path'}]) {
    post.mockResolvedValueOnce({...result,passages:[[invalid]]});
    await expect(readReview(period,scope,action,signal)).rejects.toThrow();
  }
});

it('binds navigation to an unchanged receipt without allowing a rolling save',async () => {
  const recent = recentAlbumWindow();
  const rolling = {start:recent.start, end:recent.end, recent_through:recent.through, timezone:period.timezone};
  const result = {...view,start:recent.start,end:recent.end,passages:[[{...row,timestamp:recent.start+60}]]};
  const back = {intent:'resume' as const,token:receipt};
  post.mockResolvedValueOnce(result).mockResolvedValueOnce({...result,receipt:token});
  expect((await readReview(rolling,grant,back,signal)).passages).toEqual(result.passages);
  await expect(readReview(rolling,grant,back,signal)).rejects.toThrow();
  await expect(editionAction(rolling,{intent:'save',receipt,previous:null},signal)).rejects.toThrow();
  expect(post).toHaveBeenCalledTimes(2);
});

it('uses separate receipts and versioned control operations for closed months',async () => {
  const edition = {version:token,...grant};
  post.mockResolvedValueOnce({edition}).mockResolvedValueOnce({...view,receipt:null})
    .mockResolvedValueOnce({edition}).mockResolvedValueOnce({edition:null});
  expect(await editionAction(period,{intent:'save',receipt,previous:null},signal)).toEqual(edition);
  expect(post.mock.calls[0][1]).toEqual({month:period.month,timezone:period.timezone,intent:'save',receipt,previous:null});
  expect((await readReview(period,grant,{intent:'open',token},signal)).passages).toEqual([[row]]);
  await expect(editionAction(period,{intent:'save',receipt,previous:token},signal)).rejects.toThrow();
  expect(await editionAction(period,{intent:'remove',previous:token},signal)).toBeNull();
});
